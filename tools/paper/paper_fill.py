#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把整卷清单补满到题库该卷的完整题数（papers.total / paper_items）。

背景：PDF 拆题会漏（2026 卷只摘录 57-73 题），但题库 appearances 里该卷题目齐全。
用户要求：真题补满总题数，模考/统计按完整卷面作答。

顺序原则（血泪教训，别改）：
  - PDF 对齐出的 pos 是唯一准确的卷面位置，**必须全部原样保留**。
  - appearances.seq 在模块内并不等于卷面序（判断推理 seq 按子类排：图形1-5/定义6-15/…，
    而卷面是混合的），**不能用来重排**。qid 升序同样是录入序不是卷面序。
  - 缺失题：按 qid 数值找「同模块里 qid 最邻近的已对齐题」，插入到它紧前/紧后的
    模块内空位；保证不跨模块、不越界、pos 1..total 连续。

只写 papers / paper_items，绝不碰 questions/materials/appearances。
"""
import argparse, collections, os, sqlite3, hashlib

DB = os.path.join(os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")), "kaogong.db")
ORDER = ["政治理论", "常识判断", "言语理解与表达", "数量关系", "判断推理", "资料分析"]


def s3sig(con):
    h = {}
    for t in ("questions", "materials", "appearances"):
        rows = [tuple(r) for r in con.execute("select * from %s" % t)]
        h[t] = (len(rows), hashlib.sha256(repr(rows).encode()).hexdigest()[:16])
    return h


def fill_one(con, paper, dry=True, force_rebuild=False):
    have = con.execute("SELECT pos, qid FROM paper_items WHERE paper_id=?", (paper,)).fetchall()
    before = len(have)
    pos2qid = {int(r["pos"]): str(r["qid"]) for r in have}
    used = set(pos2qid.values())

    pool = con.execute("""
        SELECT q.qid, a.module, a.category FROM questions q
        JOIN appearances a ON a.qid = q.qid WHERE a.paper = ?""", (paper,)).fetchall()
    pool_qids = {str(r["qid"]) for r in pool}
    total = len(pool_qids)
    info = {str(r["qid"]): (r["module"], r["category"]) for r in pool}
    qnum = lambda q: int(q)
    # 清洗：清单里若有不属于本卷池的 qid（对齐阶段跨卷混入），剔除其占位
    alien = {q for q in used if q not in pool_qids}
    if alien:
        for p, q in list(pos2qid.items()):
            if q in alien:
                del pos2qid[p]
        used -= alien

    # 每个模块现有 pos 列表（已对齐题的准确锚点）
    mod_pos = collections.defaultdict(list)
    for qid, (mod, cat) in info.items():
        if qid in used:
            p = next(pp for pp, qq in pos2qid.items() if qq == qid)
            mod_pos[mod].append((qnum(qid), p))
    for m in mod_pos:
        mod_pos[m].sort()

    # 若 PDF 锚点稀疏（< 池的 80%，如 2026 三套只摘录 57-73 题），稀疏锚点跨模块
    # 交错会把补进去的题挤乱。此时改为「按模块分组、组内 qid 升序」连续重建，
    # 牺牲个别题的精确个位题号，换取模块顺序正确、卷面连续。
    sparse = force_rebuild or before < total * 0.8
    added = []
    if sparse:
        # 稀疏锚点卷：完全按模块连续重建，保证模块不交错
        mods = [m for m in ORDER if any(mod == m for mod, _ in info.values())]
        mods += sorted({mod for mod, _ in info.values()} - set(mods))
        newmap, pos = {}, 1
        for m in mods:
            qs = sorted((qnum(q), q) for q, (mod, cat) in info.items() if mod == m)
            for _, q in qs:
                newmap[pos] = q
                pos += 1
        added = [{"pos": p, "qid": q, "module": info[q][0],
                  "category": info[q][1], "anchor_pos": p} for p, q in sorted(newmap.items())]
    else:
        newmap = dict(pos2qid)

        def nearest_anchor(mod, q):
            a = mod_pos.get(mod, [])
            if not a:
                return None
            return min(a, key=lambda t: abs(t[0] - q))

        for m in sorted(mod_pos, key=lambda x: ORDER.index(x) if x in ORDER else 99):
            anchors = mod_pos[m]
            missing = sorted((qnum(q), q) for q, (mod, cat) in info.items()
                             if mod == m and q not in used)
            for n, q in missing:
                near = nearest_anchor(m, n)
                want = near[1] if near else (min(p for _, p in anchors) if anchors else 1)
                lo = min(p for _, p in anchors) if anchors else 1
                hi = max(p for _, p in anchors) if anchors else total
                cands = [p for p in range(lo, hi + 2) if p not in newmap and 1 <= p <= total]
                if not cands:
                    cands = [p for p in range(1, total + 1) if p not in newmap]
                if not cands:
                    continue
                pos = min(cands, key=lambda p: (abs(p - want), p))
                newmap[pos] = q
                added.append({"pos": pos, "qid": q, "module": m,
                              "category": info[q][1], "anchor_pos": want})

        # 兜底：还有空位就用池里未进来的题按 qid 升序填
        remain = [p for p in range(1, total + 1) if p not in newmap]
        spare = sorted((qnum(q), q) for q in pool_qids if q not in set(newmap.values()))
        for p, (_, q) in zip(remain, spare):
            newmap[p] = q
            added.append({"pos": p, "qid": q, "module": info[q][0],
                          "category": info[q][1], "anchor_pos": p})

    ok = (sorted(newmap) == list(range(1, total + 1))
          and len(set(newmap.values())) == total)
    result = {"paper": paper, "before": before, "after": len(newmap),
              "total": total, "added": added, "ok": ok, "dry": dry}
    if not dry and ok:
        con.execute("UPDATE papers SET total=? WHERE id=?", (total, paper))
        con.execute("DELETE FROM paper_items WHERE paper_id=?", (paper,))
        for p in sorted(newmap):
            q = newmap[p]
            mod, cat = info.get(q, ("", ""))
            con.execute("INSERT INTO paper_items(paper_id,qid,pos,module,category) VALUES(?,?,?,?,?)",
                        (paper, q, p, mod, cat))
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--only", default="")
    ap.add_argument("--force-rebuild", default="", help="卷名子串：强制按模块连续重建（池本身不全的卷）")
    a = ap.parse_args()
    con = sqlite3.connect(DB); con.row_factory = sqlite3.Row
    before = s3sig(con)
    papers = [r[0] for r in con.execute("SELECT id FROM papers ORDER BY name")]
    for paper in papers:
        if a.only and a.only not in paper:
            continue
        r = fill_one(con, paper, dry=not a.write,
                     force_rebuild=bool(a.force_rebuild and a.force_rebuild in paper))
        print("%-52s %3d → %3d / 卷面%3d 补%3d ok=%s%s"
              % (paper[:52], r["before"], r["after"], r["total"],
                 len(r["added"]), r["ok"], "  " + r["error"] if r.get("error") else ""),
              flush=True)
        for x in r["added"][:3]:
            print("      +pos%-4d qid%s %-8s %-8s 锚点pos%d"
                  % (x["pos"], x["qid"], x["module"], x["category"], x["anchor_pos"]), flush=True)
    after = s3sig(con)
    print("\n三表哈希一致:", before == after)
    if a.write:
        con.commit()
    con.close()


if __name__ == "__main__":
    main()
