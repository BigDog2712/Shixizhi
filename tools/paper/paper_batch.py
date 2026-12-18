#!/usr/bin/env python3
"""批量拆卷 + 对齐题库 + 建整卷清单（只写 papers / paper_items，绝不改 questions）。

用法：
    python tools/paper/paper_batch.py --pdf 试卷.pdf --paper "题库里的卷名" --slug 2026-fusheng
    python tools/paper/paper_batch.py --pdf-dir ../某目录 --pattern "*.pdf" --workdir ../.tmp/batch --import

对齐策略（按可靠性排序）：
    1. 题干归一化后精确相同 → 直接认领（占绝大多数）
    2. 题干相似度 ≥0.85 贪心匹配（一对一）
    3. 通用题干的图形推理：**按 64×64 归一化像素差一一对应**
       —— 图形题题干雷同，靠题序会错位；两题答案相同时又骗得过答案表，
          只能看图。16×16 ahash 对深色点阵会碰撞（曾把 83/85 弄反），
          64×64 像素差同题 MSE≈0、异题显著大，才可靠。
    4. 仍有剩余：同模块按顺序兜底，并打 flag 交人工。

题干/选项/答案/解析/图片一律从题库取原值，PDF 只贡献「题号 → qid」。
"""
import argparse
import glob
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys

HERE = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
SPLIT = os.path.join(HERE, "paper_split.py")
DB = os.path.join(HERE, "kaogong.db")

GENERIC = re.compile(r"(填入问号处|分为两类|呈现一定的规律性|最合适的一个)")


def is_generic(stem, has_img):
    """图形推理的题干是套话：「…填入问号处…」「把下面六个图形分为两类…」。
    这类题**绝不能**用文本相似度对齐（套话之间相似度能到 0.96，会把两题配反）。"""
    n = norm_stem(stem)
    return bool(has_img) and len(n) < 70 and bool(GENERIC.search(n))


# ---------- 基础工具 ----------
def norm_stem(s):
    s = re.sub(r"<[^>]+>", "", s or "")
    s = s.replace("______", "").replace("____", "")
    s = re.sub(r"[\s\u00a0]+", "", s)
    return re.sub(r"[“”\"'‘’（）()、，。；：？！,.;:?!]", "", s)


def find_ffmpeg():
    p = shutil.which("ffmpeg")
    if p:
        return p
    for c in (r"C:\Users\%s\AppData\Local\Programs\ffmpeg\bin\ffmpeg.exe" % os.environ.get("USERNAME", ""),
              r"C:\ffmpeg\bin\ffmpeg.exe"):
        if os.path.exists(c):
            return c
    return ""


FFMPEG = find_ffmpeg()


def pick_python():
    """挑一个装了 pymupdf 的解释器（本机 3.13 没装，3.12 装了）。"""
    cands = [os.environ.get("PAPER_PY") or "", sys.executable,
             r"C:\Users\%s\AppData\Local\Programs\Python\Python312\python.exe" % os.environ.get("USERNAME", "")]
    for c in cands:
        if c and os.path.exists(c):
            r = subprocess.run([c, "-c", "import pymupdf"], capture_output=True)
            if r.returncode == 0:
                return c
    return sys.executable


def ahash(path, w=16, h=16, ff=FFMPEG):
    """16×16 灰度均值哈希：64 以上的位数足够区分图形题，且对缩放/压缩不敏感。"""
    if not ff or not path or not os.path.exists(path):
        return ""
    p = subprocess.run([ff, "-v", "quiet", "-i", path,
                        "-vf", "scale=%d:%d,format=gray" % (w, h),
                        "-f", "rawvideo", "-"], capture_output=True)
    if len(p.stdout) < w * h:
        return ""
    g = list(p.stdout[:w * h])
    m = sum(g) / len(g)
    return "".join("1" if v > m else "0" for v in g)


def ham(a, b):
    return sum(1 for x, y in zip(a, b) if x != y)


def img_vec(path, w=64, h=64, ff=FFMPEG):
    """64×64 归一化灰度向量。比 16×16 ahash 区分度高得多——深色点阵图
    （对称分组 vs 笔画分组）在 ahash 下碰撞，像素差却能给出 MSE≈0 vs 0.17。"""
    if not ff or not path or not os.path.exists(path):
        return []
    p = subprocess.run([ff, "-v", "quiet", "-i", path,
                        "-vf", "scale=%d:%d,format=gray" % (w, h),
                        "-f", "rawvideo", "-"], capture_output=True)
    if len(p.stdout) < w * h:
        return []
    g = list(p.stdout[:w * h])
    lo, hi = min(g), max(g)
    rng = hi - lo or 1
    return [(v - lo) / rng for v in g]


def img_dist(a, b):
    """归一化像素均方误差。同题（PDF 截图 vs 题库配图）≈0，异题显著 >0。"""
    if not a or not b or len(a) != len(b):
        return 999.0
    return sum((x - y) ** 2 for x, y in zip(a, b)) / len(a)


def real_ref(refs):
    """img_refs 里可能混着被截断的旧路径（如 '736.webp,/90-图片/...'），只认完整那段。"""
    for seg in re.split(r"[,，|]", refs or ""):
        seg = seg.strip()
        if seg.startswith("/90-图片"):
            return seg
    return ""


def img_path(url):
    """URL → 本地路径。三种来源：① 题库图 /90-图片/…（相对 HERE）；
    ② 批量拆出的图（split_pdf 传绝对磁盘路径）；③ 旧式 /.tmp/… 兼容。"""
    if not url:
        return ""
    # Windows 上 os.path.isabs('/90-图片/...') 也为 True（根盘符），会误伤题库 URL。
    # 只有带盘符的（split_pdf 传的 D:\... 或 D:/...）才是真绝对路径。
    if re.match(r"^[A-Za-z]:[\\/]", url):
        return url
    rel = url.lstrip("/")
    for base in (HERE, os.path.dirname(HERE)):
        p = os.path.join(base, rel)
        if os.path.exists(p):
            return p
    return os.path.join(HERE, rel)


# ---------- 题库 ----------
def load_pool(con, paper):
    pool = [dict(r) for r in con.execute("""
        SELECT q.qid, q.stem, q.options, q.answer, q.analysis, q.module, q.category,
               q.kadian, q.material, q.img_refs, q.has_image, q.paper
        FROM questions q JOIN appearances a ON a.qid = q.qid
        WHERE a.paper = ?""", (paper,))]
    for p in pool:
        p["_n"] = norm_stem(p["stem"])
        p["_generic"] = is_generic(p["stem"], bool(real_ref(p["img_refs"])))
    # 同题可能因多次出现而重复
    uniq, seen = [], set()
    for p in pool:
        if p["qid"] in seen:
            continue
        seen.add(p["qid"])
        uniq.append(p)
    return uniq


def split_pdf(pdf, out, workdir, slug):
    imgdir = os.path.join(workdir, "imgpool")
    os.makedirs(imgdir, exist_ok=True)
    # --imgurl 用绝对磁盘路径，和落图的 imgpool/题目图/ 严格一致。
    # 旧版写死 /.tmp/batch/… ，换 workdir 后 URL 与图片实际位置脱节 → 图形题全走兜底。
    imgurl = os.path.join(os.path.abspath(imgdir), "题目图") + "/"
    cmd = [pick_python(), SPLIT, "--pdf", pdf, "--out", out,
           "--imgdir", imgdir, "--imgurl", imgurl, "--tag", slug]
    r = subprocess.run(cmd, cwd=HERE, capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit("拆卷失败：%s\n%s" % (pdf, (r.stderr or r.stdout)[-800:]))
    return r.stdout.strip()


def align(items, pool):
    """返回 {题号: (qid, 方式, 相似度)}；未匹配的题号不进结果。"""
    import difflib
    assign, used = {}, set()
    gen_item = [it for it in items if is_generic(it["stem"], it.get("stem_imgs"))]
    plain_item = [it for it in items if it not in gen_item]

    # 1) 题干完全相同（只认非套话题）
    by_text = {}
    for p in pool:
        if not p["_generic"] and p["_n"]:
            by_text.setdefault(p["_n"], []).append(p)
    for it in plain_item:
        k = norm_stem(it["stem"])
        cand = [p for p in by_text.get(k, []) if p["qid"] not in used]
        if cand:
            assign[it["no"]] = (cand[0]["qid"], "题干相同", 1.0)
            used.add(cand[0]["qid"])

    # 2) 题干相似度 ≥0.85（贪心，先高后低）
    rest_item = [it for it in plain_item if it["no"] not in assign]
    rest_pool = [p for p in pool if p["qid"] not in used and not p["_generic"]]
    pairs = []
    for it in rest_item:
        n = norm_stem(it["stem"])
        for p in rest_pool:
            r = difflib.SequenceMatcher(None, n, p["_n"]).ratio()
            if r >= 0.85:
                pairs.append((r, it["no"], p["qid"]))
    pairs.sort(reverse=True)
    for r, no, qid in pairs:
        if no in assign or qid in used:
            continue
        assign[no] = (qid, "题干相似", round(r, 3))
        used.add(qid)

    # 3) 图形推理：图片匹配。用 64×64 归一化像素差（ahash 对深色点阵会碰撞，
    #    曾把对称分组/笔画分组两题对调）。同题 MSE≈0，异题显著大；再走全局
    #    最优一对一（按距离升序贪心，配合阈值），避免近似图互相抢占。
    gen_pool = [p for p in pool if p["qid"] not in used and p["_generic"]]
    pv, iv = {}, {}
    for p in gen_pool:
        v = img_vec(img_path(real_ref(p["img_refs"])))
        if v:
            pv[p["qid"]] = v
    for it in gen_item:
        if it.get("stem_imgs"):
            v = img_vec(img_path(it["stem_imgs"][0]))
            if v:
                iv[it["no"]] = v
    scored = sorted((img_dist(va, vb), no, qid)
                    for no, va in iv.items() for qid, vb in pv.items())
    for d, no, qid in scored:
        if no in assign or qid in used:
            continue
        assign[no] = (qid, "图片匹配", round(d, 4))
        used.add(qid)

    # 4) 兜底：剩余题按顺序配剩余池（先同类别，再任意）
    def _pad(items_left, pool_left):
        for it, p in zip(items_left, pool_left):
            assign[it["no"]] = (p["qid"], "顺序兜底", 0)

    left_items = [it for it in items if it["no"] not in assign]
    left_pool = [p for p in pool if p["qid"] not in used]
    still_gen = [it for it in left_items if it in gen_item]
    still_gen_pool = [p for p in left_pool if p["_generic"]]
    _pad(still_gen, still_gen_pool)
    used |= {v[0] for k, v in assign.items()}
    left_items = [it for it in items if it["no"] not in assign]
    left_pool = [p for p in pool if p["qid"] not in used]
    _pad(left_items, left_pool)
    return assign


# ---------- 体检 ----------
def audit(qid, row):
    a = row["analysis"] or ""
    pa = re.sub(r"[\s\u00a0]+", "", re.sub(r"<[^>]+>", "", a))
    # 结论句有多种写法，别把「与D项最接近」「只有D项符合」这类正确解析误报成"缺结论"。
    concl = re.findall(r"(?:故正确答案为|故本题选|正确答案是|故选|应选|本题选|答案选)\s*([A-D])", pa)
    if not concl:
        concl = re.findall(r"(?:与|只有)\s*([A-D])\s*项(?:最接近|符合|正确)", pa)
    miss = [s for s in re.findall(r'<img[^>]+src="([^"]+)"', a) if not os.path.exists(img_path(s))]
    return {
        "ana_len": len(pa),
        "conclusion": concl[-1] if concl else "",
        "conclusion_ok": bool(concl) and concl[-1] == (row["answer"] or "").strip().upper(),
        "ana_imgs": len(re.findall(r'<img[^>]+src="', a)),
        "imgs_missing": miss,
    }


def run_one(pdf, paper, slug, workdir, con, do_import=True):
    d = os.path.join(workdir, slug)
    os.makedirs(d, exist_ok=True)
    out = os.path.join(d, "split.json")
    log = split_pdf(pdf, out, workdir, slug)
    split = json.load(open(out, encoding="utf-8"))
    items = split["items"]

    pool = load_pool(con, paper)
    if not pool:
        return {"slug": slug, "paper": paper, "error": "题库里没有这套卷（卷名对不上或未收录）"}

    assign = align(items, pool)
    by_qid = {p["qid"]: p for p in pool}

    rows, flags = [], []
    for it in items:
        got = assign.get(it["no"])
        if not got:
            flags.append("Q%d 未能对齐" % it["no"])
            rows.append({"pos": it["no"], "qid": "", "page": it["page"], "page_end": it["page_end"]})
            continue
        qid, how, score = got
        p = by_qid[qid]
        au = audit(qid, p)
        if how == "顺序兜底":
            flags.append("Q%d 按顺序兜底（%s）" % (it["no"], p["category"]))
        if how == "图片匹配" and isinstance(score, (int, float)) and score > 0.02:
            flags.append("Q%d 图片匹配差异偏大 %s（请按图抽检）" % (it["no"], score))
        if not au["conclusion_ok"]:
            flags.append("Q%d 解析结论与答案不符" % it["no"])
        if au["imgs_missing"]:
            flags.append("Q%d 解析缺图 %d 张" % (it["no"], len(au["imgs_missing"])))
        rows.append({"pos": it["no"], "qid": qid, "how": how, "score": score,
                     "page": it["page"], "page_end": it["page_end"],
                     "module": p["module"], "category": p["category"],
                     "answer": p["answer"], "has_material": bool((p["material"] or "").strip()),
                     "stem_similarity": round(score, 3) if how != "图片匹配" else None, **au})

    matched = [r for r in rows if r["qid"]]
    how_cnt = {}
    for r in matched:
        how_cnt[r["how"]] = how_cnt.get(r["how"], 0) + 1
    quality = {
        "slug": slug, "paper": paper, "pdf": os.path.basename(pdf),
        "pages": split["meta"]["pages"], "total": len(items),
        "with_qid": len(matched), "pool": len(pool),
        "by_how": how_cnt,
        "analysis_ok": sum(1 for r in matched if r["conclusion_ok"]),
        "analysis_missing": [r["pos"] for r in matched if not r["ana_len"]],
        "imgs_missing": [r["pos"] for r in matched if r["imgs_missing"]],
        "flags": flags,
        "items": rows,
    }
    json.dump(quality, open(os.path.join(d, "质量报告.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    json.dump({str(k): {"qid": v[0], "how": v[1], "score": v[2]} for k, v in sorted(assign.items())},
              open(os.path.join(d, "题号对齐.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)

    # 试卷.json：内容一律用题库原值，避免挂卷时顺手改写题目
    ym = re.search(r"(20\d{2})", paper)
    meta = {"id": paper, "name": paper,
            "exam_type": "guokao" if ("国家公务员" in paper or "国考" in paper) else "shengkao",
            "year": ym.group(1) if ym else "", "region": "国考", "minutes": 120}
    payload = {"_note": "必须用 --link-only 导入：题库已有这些题，全量导入会刷空 img_refs 等列。",
               "paper": meta, "items": []}
    for r in matched:
        p = by_qid[r["qid"]]
        payload["items"].append({
            "pos": r["pos"], "qid": r["qid"],
            "module": p["module"], "category": p["category"], "kadian": p["kadian"],
            "stem": p["stem"], "options": json.loads(p["options"] or "[]"),
            "answer": p["answer"], "analysis": p["analysis"], "material": p["material"],
            "img_refs": p["img_refs"], "has_image": p["has_image"],
        })
    payload["items"].sort(key=lambda x: x["pos"])
    json.dump(payload, open(os.path.join(d, "试卷.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)

    if do_import and len(matched) == len(items):
        from paper_import import import_paper
        res = import_paper(con, payload, dry=False, link_only=True)
        quality["imported"] = res["total"]

    return quality


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pdf")
    ap.add_argument("--paper")
    ap.add_argument("--slug")
    ap.add_argument("--pdf-dir")
    ap.add_argument("--workdir", default=os.path.join(HERE, "..", ".tmp", "batch"))
    ap.add_argument("--import", dest="do_import", action="store_true")
    ap.add_argument("--only", default="", help="只跑文件名包含该子串的卷")
    a = ap.parse_args()
    workdir = os.path.abspath(a.workdir)
    os.makedirs(workdir, exist_ok=True)
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    sys.path.insert(0, HERE)

    jobs = []
    if a.pdf:
        jobs.append((a.pdf, a.paper, a.slug or os.path.splitext(os.path.basename(a.pdf))[0]))
    elif a.pdf_dir:
        for f in sorted(glob.glob(os.path.join(a.pdf_dir, "*.pdf"))):
            base = os.path.splitext(os.path.basename(f))[0]
            if a.only and a.only not in base:
                continue
            jobs.append((f, base, base))
    else:
        ap.error("需要 --pdf 或 --pdf-dir")

    summary = []
    for pdf, paper, slug in jobs:
        print("=" * 70)
        print("拆：", os.path.basename(pdf))
        try:
            q = run_one(pdf, paper, slug, workdir, con, a.do_import)
        except SystemExit as e:
            print("  失败：", e)
            summary.append({"slug": slug, "paper": paper, "error": str(e)[:200]})
            continue
        if q.get("error"):
            print("  ", q["error"])
            summary.append(q)
            continue
        print("  %d 题 · 对齐 %d · %s · 解析自洽 %d · flag %d%s"
              % (q["total"], q["with_qid"], q["by_how"], q["analysis_ok"],
                 len(q["flags"]), " · 已挂卷" if q.get("imported") else ""))
        summary.append({k: q[k] for k in ("slug", "paper", "total", "with_qid", "by_how",
                                          "analysis_ok", "flags", "imported") if k in q})
    json.dump(summary, open(os.path.join(workdir, "batch_summary.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    print("\n汇总写入", os.path.join(workdir, "batch_summary.json"))


if __name__ == "__main__":
    main()
