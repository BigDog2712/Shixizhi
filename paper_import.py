#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按「完整试卷」导入习题（服务端 /api/admin/paper/import 与命令行共用）。

背景：模拟考试要能「直接做某一年的整卷」，而题库原来的导入只写题目本身，
不记录这份卷子有哪些题、按什么顺序排。这里补上两层信息：

    papers(id, name, exam_type, year, region, minutes, total, created)
    paper_items(paper_id, qid, pos, module, category)

- paper_id 直接用卷名（唯一），questions.paper 也写同一个名字，两个口径天然对得上；
- paper_items.pos 是答题顺序，模拟考试整卷模式严格按它出题；
- 重复导入同一份卷子是幂等的：按「去标签后的题干」认领已有题目，
  认到就更新字段并复用 qid，认不到才新建，不会把题库灌成两份。

命令行用法（直接写题库文件，不经过服务）：
    python paper_import.py --file 试卷.json [--db kaogong.db] [--dry]

JSON 格式：
{
  "paper": {"name": "2026年国家公务员录用考试《行测》题（副省级）",
            "exam_type": "guokao",          # 可省略，按卷名自动判断
            "year": "2026", "region": "国考", "minutes": 120},
  "items": [
    {"pos": 1, "module": "政治理论", "category": "时政", "kadian": "",
     "stem": "<p>题干</p>",
     "options": [{"key": "A", "label": "…"}, {"key": "B", "label": "…"}],
     "answer": "B", "analysis": "<p>解析</p>", "material": "", "material_ref": ""}
  ]
}
"""
import argparse
import json
import os
import re
import sqlite3
import sys
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))

EXAM_MODULE_ORDER = ["政治理论", "常识判断", "言语理解与表达", "数量关系", "判断推理", "资料分析"]

# 允许导入的题目字段（其余字段忽略，避免把外部脏字段写进题库）
Q_FIELDS = ("module", "category", "kadian", "region", "year", "paper", "ask_model",
            "reasoning", "fastest", "pitfalls", "mother", "stem", "options", "answer",
            "analysis", "material", "material_ref", "doubt", "related", "img_refs",
            "has_image", "path", "freq", "qtype", "source", "n_paper")

PAPER_DDL = """
CREATE TABLE IF NOT EXISTS {p}papers(
    id TEXT PRIMARY KEY, name TEXT, exam_type TEXT, year TEXT, region TEXT,
    minutes INTEGER DEFAULT 120, total INTEGER DEFAULT 0, source TEXT DEFAULT 'import',
    created TEXT);
CREATE TABLE IF NOT EXISTS {p}paper_items(
    paper_id TEXT NOT NULL, qid TEXT NOT NULL, pos INTEGER DEFAULT 0,
    module TEXT, category TEXT, PRIMARY KEY(paper_id, qid));
"""
PAPER_IDX = "CREATE INDEX IF NOT EXISTS {p}idx_paper_items ON paper_items(paper_id, pos)"


def _norm_stem(s):
    """题干归一化：去标签、统一全/半角、去空白与标点，只留可比较的文字。

    PDF 拆出来的题干和题库原题常差在空格、全角逗号、句号上；只去空白不够，
    会把同一道题认成两道，整卷导入就出现重复。数字与字母原样保留。
    """
    s = re.sub(r"<[^>]+>", "", s or "")
    s = unicodedata.normalize("NFKC", s)
    s = s.replace("　", " ").replace("______", "").replace("____", "")
    return re.sub(r"[^\w]+", "", s)


def exam_type_of(name, region=""):
    if (region or "").strip() == "国考" or "国家公务员" in (name or "") or "国考" in (name or ""):
        return "guokao"
    return "shengkao"


def _norm_options(options):
    """选项统一成 [{key,label,html,is_answer}]，兼容 {"A": "…"} 与 [{key,label}]。"""
    out = []
    if isinstance(options, dict):
        items = [{"key": k, "label": v} for k, v in options.items()]
    elif isinstance(options, list):
        items = options
    else:
        items = []
    for i, o in enumerate(items):
        if isinstance(o, str):
            key = chr(65 + i)
            label = o
        elif isinstance(o, dict):
            key = str(o.get("key") or o.get("k") or chr(65 + i)).strip().upper()[:2]
            label = o.get("label") if o.get("label") is not None else (o.get("html") or o.get("text") or "")
            # 纯图片选项（数量关系的分数、资料分析的百分数、图推的图形）label 是空的，只留 html；
            # 直接 continue 会把这些题判成「选项少于 2 个」，所以退回用 html 兜底。
            if not str(label or "").strip():
                label = o.get("html") or o.get("text") or ""
        else:
            continue
        label = str(label or "").strip()
        if not label:
            continue
        # 选项本身是图（label 只有「[图]」这种占位）时，必须把 <img> 的 html 留下来，
        # 否则前端只剩两个字的「[图]」，图片选项就丢了。
        html = str(o.get("html") or o.get("text") or "") if isinstance(o, dict) else ""
        if "<img" not in html:
            html = label
        out.append({"key": key, "label": label, "html": html, "is_answer": False})
    out.sort(key=lambda x: x["key"])
    return out


def normalize_payload(payload):
    """校验并规整导入内容 → (paper_meta, items)。有问题直接 ValueError，不做半截导入。"""
    if not isinstance(payload, dict):
        raise ValueError("导入内容必须是一个 JSON 对象")
    paper = payload.get("paper") or {}
    items = payload.get("items") or payload.get("questions") or []
    name = str(paper.get("name") or payload.get("name") or "").strip()
    if not name:
        raise ValueError("缺少 paper.name（试卷名称）")
    if not isinstance(items, list) or not items:
        raise ValueError("items 不能为空：一份试卷至少要有 1 道题")

    region = str(paper.get("region") or "").strip()
    exam_type = str(paper.get("exam_type") or "").strip() or exam_type_of(name, region)
    if exam_type not in ("guokao", "shengkao"):
        raise ValueError("exam_type 只能是 guokao（国考）或 shengkao（省考）")
    year = str(paper.get("year") or "").strip()
    if not year:
        m = re.search(r"(20\d{2})", name)
        year = m.group(1) if m else ""
    minutes = int(paper.get("minutes") or 120)

    clean = []
    for i, raw in enumerate(items, 1):
        if not isinstance(raw, dict):
            raise ValueError("第 %d 条不是对象" % i)
        stem = str(raw.get("stem") or "").strip()
        if not stem:
            raise ValueError("第 %d 题缺少 stem（题干）" % i)
        opts = _norm_options(raw.get("options"))
        if len(opts) < 2:
            raise ValueError("第 %d 题选项少于 2 个" % i)
        answer = str(raw.get("answer") or "").strip().upper()
        keys = [o["key"] for o in opts]
        # 允许空答案：仅拆分题干入题库、暂未作答时 answer 留空，选项 is_answer 全为 False；
        # 写了答案就必须落在选项键里，避免脏数据。
        if answer and answer not in keys:
            raise ValueError("第 %d 题答案 %r 不在选项 %s 里" % (i, answer, keys))
        for o in opts:
            o["is_answer"] = (o["key"] == answer)
        mod = str(raw.get("module") or "").strip()
        if not mod:
            raise ValueError("第 %d 题缺少 module（模块）" % i)
        row = {k: raw.get(k) for k in Q_FIELDS if k in raw}
        row.update({
            "qid": str(raw.get("qid") or "").strip(),
            "module": mod,
            "category": str(raw.get("category") or "").strip(),
            "kadian": str(raw.get("kadian") or "").strip(),
            "stem": stem,
            "options": json.dumps(opts, ensure_ascii=False),
            "answer": answer,
            "analysis": str(raw.get("analysis") or ""),
            "material": str(raw.get("material") or ""),
            "material_ref": str(raw.get("material_ref") or ""),
            "region": str(raw.get("region") or region),
            "year": str(raw.get("year") or year),
            "paper": name,
            "qtype": str(raw.get("qtype") or "single"),
            "source": str(raw.get("source") or "导入试卷"),
            "has_image": 1 if raw.get("has_image") else 0,
            "freq": int(raw.get("freq") or 1),
            "n_paper": int(raw.get("n_paper") or 0),
            "pos": int(raw.get("pos") or i),
        })
        clean.append(row)
    clean.sort(key=lambda r: r["pos"])
    meta = {"id": name, "name": name, "exam_type": exam_type, "year": year,
            "region": region or ("国考" if exam_type == "guokao" else "省考"),
            "minutes": minutes, "total": len(clean)}
    return meta, clean


def _ensure_tables(con, prefix=""):
    p = (prefix + ".") if prefix else ""
    con.executescript(PAPER_DDL.format(p=p))
    con.execute(PAPER_IDX.format(p=p))


def _next_qid(con, taken, prefix=""):
    t = (prefix + ".") if prefix else ""
    row = con.execute("SELECT IFNULL(MAX(CAST(qid AS INTEGER)),0) m FROM %squestions" % t).fetchone()
    n = int(row[0] or 0)
    while True:
        n += 1
        q = str(n)
        if q in taken:
            continue
        if con.execute("SELECT 1 FROM %squestions WHERE qid=?" % t, (q,)).fetchone():
            taken.add(q)
            continue
        return q


def import_paper(con, payload, dry=False, prefix="", link_only=False):
    """把一份试卷写进题库（幂等）。

    con 已经能访问 questions / papers 表；服务端走 ATTACH 时 prefix='qdb'。
    link_only=True 只写 papers/paper_items（整卷清单），完全不碰 questions ——
    题库里已经有这些题（往往是挂了别的卷名、带人工配图）时必须用这个模式，
    否则会把 img_refs/path/材料图 这些没在导入 JSON 里的列刷成空值。
    返回 {paper, exam_type, inserted, updated, total, qids}。
    """
    meta, items = normalize_payload(payload)
    _ensure_tables(con, prefix)
    t = (prefix + ".") if prefix else ""

    if link_only:
        qids, missing = [], []
        by_stem = None
        for it in items:
            qid = str(it.pop("qid", "") or "").strip()
            exists = bool(qid) and bool(con.execute(
                "SELECT 1 FROM %squestions WHERE qid=?" % t, (qid,)).fetchone())
            if not exists and it.get("stem"):
                # 关联引入要认「同一道题」而不是「同一个 qid」：PDF 拆出来的题干常带
                # 空格/标点差异，按归一化题干匹配才能复用原题、不产生重复。
                if by_stem is None:
                    by_stem = {}
                    for row_qid, row_stem in con.execute("SELECT qid, stem FROM %squestions" % t):
                        key = _norm_stem(row_stem)
                        if key and key not in by_stem:
                            by_stem[key] = str(row_qid)
                qid = by_stem.get(_norm_stem(it["stem"]), "")
            if not qid:
                missing.append(it["pos"])
            qids.append(qid)
        if missing:
            raise ValueError("link-only 模式下这些题在题库里找不到，无法只建清单：%r" % missing[:20])
        if not dry:
            now = __import__("datetime").datetime.now().isoformat(timespec="seconds")
            con.execute("""INSERT INTO %spapers(id,name,exam_type,year,region,minutes,total,source,created)
                           VALUES(?,?,?,?,?,?,?,?,?)
                           ON CONFLICT(id) DO UPDATE SET
                             exam_type=excluded.exam_type, year=excluded.year, region=excluded.region,
                             minutes=excluded.minutes, total=excluded.total""" % t,
                        (meta["id"], meta["name"], meta["exam_type"], meta["year"],
                         meta["region"], meta["minutes"], len(items), "import", now))
            con.execute("DELETE FROM %spaper_items WHERE paper_id=?" % t, (meta["id"],))
            for it, qid in zip(items, qids):
                con.execute("""INSERT OR REPLACE INTO %spaper_items(paper_id,qid,pos,module,category)
                               VALUES(?,?,?,?,?)""" % t,
                            (meta["id"], qid, it["pos"], it["module"], it["category"]))
            con.commit()
        return {"paper": meta["name"], "exam_type": meta["exam_type"], "inserted": 0,
                "updated": 0, "total": len(items), "qids": qids, "link_only": True}

    # 认领已有题目：同题干（归一化）优先，其次 payload 里显式给的 qid
    have = {}
    for qid, stem in con.execute("SELECT qid, stem FROM %squestions" % t):
        k = _norm_stem(stem)
        if k and k not in have:
            have[k] = str(qid)
    taken = set(have.values())

    now = __import__("datetime").datetime.now().isoformat(timespec="seconds")
    ins, upd, qids = 0, 0, []
    for it in items:
        qid = str(it.pop("qid", "") or "").strip()
        # 显式给的 qid：库里没有就插入（整卷新题必须走这条，不能按题干认领——
        # 「把下面六个图形分为两类」这类图推题干是同一句话，认领会把整组并成一条）；
        # 库里已有才算更新。
        exists = bool(qid) and bool(con.execute(
            "SELECT 1 FROM %squestions WHERE qid=?" % t, (qid,)).fetchone())
        if not qid:
            qid = have.get(_norm_stem(it["stem"])) or ""
            exists = bool(qid)
        if not qid:
            qid = _next_qid(con, taken, prefix)
            taken.add(qid)
            ins += 1
            cols = ["qid"] + list(Q_FIELDS)
            vals = [qid] + [it.get(k) for k in Q_FIELDS]
            if not dry:
                con.execute("INSERT INTO %squestions(%s) VALUES(%s)"
                            % (t, ",".join(cols), ",".join("?" * len(cols))), vals)
        elif not exists:
            taken.add(qid)
            ins += 1
            cols = ["qid"] + list(Q_FIELDS)
            vals = [qid] + [it.get(k) for k in Q_FIELDS]
            if not dry:
                con.execute("INSERT INTO %squestions(%s) VALUES(%s)"
                            % (t, ",".join(cols), ",".join("?" * len(cols))), vals)
        else:
            upd += 1
            sets = ", ".join("%s=?" % k for k in Q_FIELDS)
            if not dry:
                con.execute("UPDATE %squestions SET %s WHERE qid=?" % (t, sets),
                            [it.get(k) for k in Q_FIELDS] + [qid])
        qids.append(qid)

    if not dry:
        con.execute("""INSERT INTO %spapers(id,name,exam_type,year,region,minutes,total,source,created)
                       VALUES(?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(id) DO UPDATE SET
                         exam_type=excluded.exam_type, year=excluded.year, region=excluded.region,
                         minutes=excluded.minutes, total=excluded.total""" % t,
                    (meta["id"], meta["name"], meta["exam_type"], meta["year"], meta["region"],
                     meta["minutes"], len(items), "import", now))
        con.execute("DELETE FROM %spaper_items WHERE paper_id=?" % t, (meta["id"],))
        for it, qid in zip(items, qids):
            con.execute("""INSERT OR REPLACE INTO %spaper_items(paper_id,qid,pos,module,category)
                           VALUES(?,?,?,?,?)""" % t,
                        (meta["id"], qid, it["pos"], it["module"], it["category"]))
        con.commit()
    return {"paper": meta["name"], "exam_type": meta["exam_type"], "inserted": ins,
            "updated": upd, "total": len(items), "qids": qids}


def main():
    ap = argparse.ArgumentParser(description="按完整试卷导入习题")
    ap.add_argument("--file", required=True, help="试卷 JSON 文件（UTF-8）")
    ap.add_argument("--db", default=os.path.join(HERE, "kaogong.db"), help="题库 sqlite 文件")
    ap.add_argument("--dry", action="store_true", help="只校验，不写库")
    ap.add_argument("--link-only", action="store_true",
                    help="只建整卷清单（papers/paper_items），不改动题目本身")
    a = ap.parse_args()
    with open(a.file, encoding="utf-8") as f:
        payload = json.load(f)
    con = sqlite3.connect(a.db)
    try:
        r = import_paper(con, payload, dry=a.dry, link_only=a.link_only)
    finally:
        con.close()
    print("试卷：%s（%s，%d 题）" % (r["paper"], r["exam_type"], r["total"]))
    if r.get("link_only"):
        print("整卷清单：%d 题已挂到本卷%s" % (r["total"], "（dry-run，未写库）" if a.dry else ""))
    else:
        print("新增 %d 题 · 更新 %d 题%s" % (r["inserted"], r["updated"],
              "（dry-run，未写库）" if a.dry else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
