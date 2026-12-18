# -*- coding: utf-8 -*-
"""把 2026-12-15 题库复核补丁（qbank-fixes-20261215.json）应用到 kaogong.db。

特性：
  - 幂等：每条修正是 (qid, field, old, new) 四元组；
      * 当前值 == new  → 跳过（已应用，不写）
      * 当前值 == old  → 写入 new
      * 其余（既非 old 也非 new）→ 记为冲突，跳过不覆盖（人工确认后再处理）
  - 白名单字段：绝不触碰 ai_json / ai_model / ai_at / source 等列；
    doubt 只允许「原文 → 空串」的清空（10 道已修正题摘除过期疑点标注），改成别的文案会被拒绝
  - --dry：只打印计划，不写库
  - 结束后打印 PRAGMA integrity_check、题目总数、疑点数与各字段写入计数

用法：
    python tools/qbank/apply_qbank_fixes.py            # 应用
    python tools/qbank/apply_qbank_fixes.py --dry      # 只看计划
    python tools/qbank/apply_qbank_fixes.py --db other.db --json other-fixes.json
"""
import argparse
import json
import os
import sqlite3
import sys

HERE = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
DEFAULT_DB = os.path.join(HERE, "kaogong.db")
DEFAULT_JSON = os.path.join(HERE, "qbank-data", "qbank-fixes-20261215.json")

# 允许写的字段白名单（与 build_fixes_20261215.py 一致）
FIELDS = ("stem", "options", "answer", "analysis", "material", "material_ref",
          "module", "category", "kadian", "ask_model", "reasoning", "fastest",
          "pitfalls", "mother", "doubt")

# 任何情况下都不许动的列（红线）
PROTECTED = ("ai_json", "ai_model", "ai_at", "source")

# doubt 只允许清空（old 非空 → new 空串）；其它写法一律非法
CLEAR_ONLY_FIELDS = ("doubt",)


def load_fixes(path=DEFAULT_JSON):
    """读取补丁 JSON；文件不存在返回空结构（保证可重复调用不报错）。"""
    if not path or not os.path.exists(path):
        return {"version": "", "fixes": []}
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    fixes = []
    for fx in data.get("fixes") or []:
        qid = str(fx.get("qid") or "").strip()
        fields = fx.get("fields") or {}
        old = fx.get("old") or {}
        bad = [k for k in fields if k in PROTECTED or k not in FIELDS]
        if not qid or not fields or bad:
            raise ValueError("补丁条目非法：qid=%r 非法字段=%r" % (qid, bad))
        for k in CLEAR_ONLY_FIELDS:
            if k in fields and not (fields[k] == "" and (old.get(k) or "").strip()):
                raise ValueError("补丁条目非法：%s.%s 只允许 原文->空串 清空" % (qid, k))
        fixes.append({
            "qid": qid, "fields": fields, "old": old,
            "category": fx.get("category", ""), "class": fx.get("class", ""),
            "reason": fx.get("reason", ""), "source": fx.get("source", []),
        })
    data["fixes"] = fixes
    return data


def plan(con, fixes):
    """算出每条修正的状态：apply / done / conflict。只读，不写库。"""
    rows = []
    for fx in fixes:
        for field, new in fx["fields"].items():
            cur = con.execute(
                "SELECT %s FROM questions WHERE qid=?" % field, (fx["qid"],)).fetchone()
            if cur is None:
                rows.append({"qid": fx["qid"], "field": field, "status": "missing_row",
                             "new": new, "old": fx["old"].get(field)})
                continue
            cur_val = cur[0]
            if cur_val == new:
                status = "done"
            elif cur_val == fx["old"].get(field):
                status = "apply"
            else:
                status = "conflict"
            rows.append({"qid": fx["qid"], "field": field, "status": status,
                         "new": new, "old": fx["old"].get(field)})
    return rows


def apply_fixes(con, fixes, dry=True):
    """按计划写库。返回统计 dict。dry=True 时不写任何数据。"""
    rows = plan(con, fixes)
    stats = {"apply": 0, "done": 0, "conflict": 0, "missing_row": 0, "written": 0,
             "by_field": {}, "conflicts": []}
    for r in rows:
        st = r["status"]
        stats[st] += 1
        if st == "conflict":
            stats["conflicts"].append((r["qid"], r["field"]))
        if st != "apply":
            continue
        if dry:
            continue
        cur = con.execute(
            "UPDATE questions SET %s=? WHERE qid=? AND IFNULL(%s,'')=IFNULL(?,'')" % (
                r["field"], r["field"]),
            (r["new"], r["qid"], r["old"]))
        stats["written"] += cur.rowcount
        stats["by_field"][r["field"]] = stats["by_field"].get(r["field"], 0) + cur.rowcount
    if not dry and stats["written"]:
        con.commit()
    return stats


def db_summary(con):
    q = lambda sql: con.execute(sql).fetchone()[0]
    return {
        "total_questions": q("SELECT COUNT(*) FROM questions"),
        "doubt_nonempty": q("SELECT COUNT(*) FROM questions WHERE IFNULL(doubt,'')<>''"),
        "ai_json_nonempty": q("SELECT COUNT(*) FROM questions WHERE IFNULL(ai_json,'')<>''"),
        "with_material": q("SELECT COUNT(*) FROM questions WHERE IFNULL(material,'')<>''"),
        "integrity_check": q("PRAGMA integrity_check"),
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="应用题库复核补丁（幂等）")
    ap.add_argument("--db", default=DEFAULT_DB)
    ap.add_argument("--json", default=DEFAULT_JSON)
    ap.add_argument("--dry", action="store_true", help="只打印计划，不写库")
    a = ap.parse_args(argv)

    if not os.path.exists(a.db):
        print("[ERR] 库不存在:", a.db)
        return 2
    data = load_fixes(a.json)
    fixes = data["fixes"]
    if not fixes:
        print("[ok] 没有待应用补丁（缺 %s 时视为无补丁）" % a.json)
        return 0

    con = sqlite3.connect(a.db, timeout=60)
    try:
        before = db_summary(con)
        stats = apply_fixes(con, fixes, dry=a.dry)
        after = db_summary(con)
    finally:
        con.close()

    print("补丁版本: %s  fixes=%d  字段修正=%d"
          % (data.get("version", ""), len(fixes), sum(len(f["fields"]) for f in fixes)))
    print("模式: %s" % ("--dry（未写库）" if a.dry else "apply"))
    print("待写入 apply=%d  已一致 done=%d  冲突 conflict=%d  缺行 missing_row=%d"
          % (stats["apply"], stats["done"], stats["conflict"], stats["missing_row"]))
    if not a.dry:
        print("实际 UPDATE 行数: %d  按字段: %s"
              % (stats["written"], json.dumps(stats["by_field"], ensure_ascii=False)))
    if stats["conflicts"]:
        print("[WARN] 以下字段当前值既非 old 也非 new，已跳过：", stats["conflicts"])
    print("库概要 前: %s" % json.dumps(before, ensure_ascii=False))
    print("库概要 后: %s" % json.dumps(after, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
