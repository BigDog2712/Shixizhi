#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把一整份《行测》PDF 拆成结构化题目（坐标级还原，供 paper_import.py 使用）。

为什么按坐标拆：同类 PDF（粉笔/华图/网友回忆版导出）版面稳定——题号在左侧页边距，
题干首行与题号顶对齐，选项以 A. B. C. D. 打头，材料表/图形/公式都是位图。
按文本行顺序切题会把「跨页续排的选项」和「材料表」切错，按 bbox 切才稳。

关键判定（改之前先读）：
1. 题号行：x0 < 43pt 且文本匹配 ^\\d{1,3}\\.$，其 y0 就是本题起始行；
2. 一题的纵向区间 = [本题号 y0, 下一题号 y0)，下一页页首到第一个题号之间的内容
   属于上一题的续排（跨页选项/续排题干都靠这条归位）；
3. 选项：以 ^[A-D][.．] 打头的行开新选项，其余行是上一个选项的折行；
4. 图片按宽度分两类：w>=250 且 h>=55 是「材料表」（属于后面一组题），
   其余是题干图/公式图；h<10 的细条是版面装饰线，丢弃；
5. 行内公式图（分数）按 x 坐标插回文字中间，还原成行内 <img>。

用法：
    python paper_split.py --pdf 试卷.pdf --out split.json --imgdir 90-图片 \
        --tag 2025guokao-dishi
"""
import argparse
import hashlib
import html
import json
import os
import re
import sys

try:
    import pymupdf
except ImportError:  # 老版本包名
    import fitz as pymupdf

NUM_RE = re.compile(r"^\s*(\d{1,3})\s*[.．]\s*$")
OPT_RE = re.compile(r"^\s*([A-D])\s*[.．]\s*(.*)$", re.S)
IMG_DIMS = {}
FOOTER_Y = 790.0
BODY_TOP = 80.0
LEFT_MARGIN_X = 43.0   # 正文左边界；题号在它左边

# 各模块题号区间（国考地市级/副省级通用：政治理论20 + 常识15 + 言语30 + 数量10 + 判断35 + 资料20）
MODULE_RANGES = [
    ("政治理论", 1, 20),
    ("常识判断", 21, 35),
    ("言语理解与表达", 36, 65),
    ("数量关系", 66, 75),
    ("判断推理", 76, 110),
    ("资料分析", 111, 130),
]


def module_of(no):
    for name, a, b in MODULE_RANGES:
        if a <= no <= b:
            return name
    return ""


# 画横线标注标记：page_rows 给「线正上方有字」的字符包上这对不可见字符，
# assemble / _fb_assemble 再还原成 <u>…</u>（纯文本字段里会被清掉）。
UL_OPEN = "\ue000"
UL_CLOSE = "\ue001"


def strip_ul(s):
    return s.replace(UL_OPEN, "").replace(UL_CLOSE, "")


def _ul_html(s):
    return html.escape(s).replace(UL_OPEN, "<u>").replace(UL_CLOSE, "</u>")


def _is_cjk(ch):
    if not ch:
        return False
    o = ord(ch)
    return (0x4E00 <= o <= 0x9FFF) or (0x3000 <= o <= 0x303F) or (0xFF00 <= o <= 0xFF65) \
        or (0xE000 <= o <= 0xE001)


def join_text(parts):
    """拼接同一段落的多行：中文直接连，两侧都是 ASCII（数字/字母）时补一个空格。"""
    out = ""
    for p in parts:
        if not p:
            continue
        if out and not _is_cjk(out[-1]) and not _is_cjk(p[0]):
            out += " "
        out += p
    return out


def clean_text(s):
    s = s.replace("\xa0", " ").replace("\u3000", " ")
    s = re.sub(r"[ \t]+", " ", s).strip()
    return s


def page_blanks(page):
    """填空横线：高<=2.5pt、宽 8~90pt 的实心细条。它画在文字行的底线下方，
    返回 [(x0,x1,y0)]，匹配时用「行的 y1」而非 y0。"""
    out = []
    for dr in page.get_drawings():
        r = dr["rect"]
        if r.height > 2.5 or not (8 <= r.width <= 90):
            continue
        if r.y0 < BODY_TOP or r.y0 > FOOTER_Y:
            continue
        out.append((r.x0, r.x1, r.y0))
    return out


def page_rows(page, anchor_bottom=False):
    """把一页拆成「行」：每行 = 按 x 排序的若干片段（文字片段 / 图片片段）。
    填空线要等本页文字行全部收集完再回填，才能选到正确的行（同一个 y 上可能有两段文字）。
    anchor_bottom：行内公式图的 y0 比文字行高出一截（分数图 25pt 高，文字行 12pt），
    用 y0 分组会把公式甩到行首；改以底边 y1 对齐，公式就落回它所在的文字行。"""
    rows, lines = [], []
    d = page.get_text("rawdict")

    def push(y, item, ty=None):
        # ty：贴行比较用的纵坐标（anchor_bottom 时传底边），排序键仍用 y
        for r in rows:
            if abs(r["ty"] - ty) <= 6:
                r["items"].append(item)
                return
        rows.append({"y": y, "ty": ty, "items": [item]})

    for b in d["blocks"]:
        if b.get("type") == 1:          # 图片块
            x0, y0, x1, y1 = b["bbox"]
            w, h = x1 - x0, y1 - y0
            if h < 10 or w < 8:         # 装饰线/细条
                continue
            if y0 < BODY_TOP or y0 > FOOTER_Y:
                continue
            if w > 500 and h < 40:      # 页眉 logo
                continue
            if h > 700 or w > 594:      # 铺满页的背景瓦片
                continue
            push(y1 if anchor_bottom else y0,
                 {"kind": "img", "x": x0, "y0": y0, "x1": x1, "y1": y1,
                  "w": w, "h": h},
                 ty=y1 if anchor_bottom else y0)
            continue
        for l in b.get("lines", []):
            x0, y0, x1, y1 = l["bbox"]
            if y0 < BODY_TOP or y0 > FOOTER_Y:
                continue
            chars = []
            for s in l.get("spans", []):
                for c in s.get("chars", []):
                    ch = c["c"]
                    if ch.strip() == "":
                        ch = " "
                    chars.append({"x0": c["bbox"][0], "x1": c["bbox"][2],
                                  "ch": ch, "ul": False})
            if not chars:
                continue
            chars.sort(key=lambda t: t["x0"])
            lines.append({"x0": x0, "x1": x1, "y0": y0, "y1": y1, "chars": chars})

    # 回填细线：同一种线有两种身份——
    #   1) 线正上方有文字（字符中心落在横线段内）→ 卷面「画横线」标注：
    #      把这些字符标成 ul，输出 <u>…</u>，绝不插占位符（插了会把线画到字后面去）；
    #   2) 线上方没有文字 → 真·填空横线：按原逻辑插入 "______"。
    for bx0, bx1, by in page_blanks(page):
        cand = [ln for ln in lines if abs(by - ln["y1"]) <= 5
                and bx0 >= ln["x0"] - 45 and bx0 <= ln["x1"] + 12]
        if not cand:
            continue
        ln = max(cand, key=lambda x: x["x0"])          # 取最靠右的那段（线在它前面）
        hit = [c for c in ln["chars"]
               if bx0 - 1 <= (c["x0"] + c["x1"]) / 2.0 <= bx1 + 1 and c["ch"].strip()]
        if hit:
            for c in hit:
                c["ul"] = True
            continue
        idx = next((i for i, c in enumerate(ln["chars"]) if c["x0"] >= bx1 - 1),
                   len(ln["chars"]))
        ln["chars"].insert(idx, {"x0": bx0, "x1": bx1, "ch": "______", "ul": False})

    for ln in lines:
        chars = ln["chars"]
        parts = []
        for i, c in enumerate(chars):
            if c["ul"] and (i == 0 or not chars[i - 1]["ul"]):
                parts.append(UL_OPEN)
            parts.append(c["ch"])
            if c["ul"] and (i + 1 >= len(chars) or not chars[i + 1]["ul"]):
                parts.append(UL_CLOSE)
        txt = "".join(parts)
        if not txt.strip():
            continue
        push(ln["y1"] if anchor_bottom else ln["y0"],
             {"kind": "text", "x": ln["x0"], "y0": ln["y0"], "y1": ln["y1"],
              "x1": ln["x1"], "text": txt},
             ty=ln["y1"] if anchor_bottom else ln["y0"])
    rows.sort(key=lambda r: r["y"])
    for r in rows:
        r["items"].sort(key=lambda it: it["x"])
    return rows


def new_q(no, page, y):
    return {"no": no, "page": page, "page_end": page, "y": y,
            "stem_lines": [], "opts": [], "opt_open": False,
            "imgs_stem": [], "imgs_material": [], "material_pages": [],
            "raw_rows": []}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pdf", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--imgdir", default="90-图片")
    ap.add_argument("--imgurl", default="/90-图片/题目图/",
                    help="图片 URL 前缀；批量试拆时可指到临时目录，避免污染正式图片库")
    ap.add_argument("--tag", default="paper", help="图片文件名前缀")
    ap.add_argument("--no-images", action="store_true", help="只拆文字，不导出图片")
    ap.add_argument("--modules", default="",
                    help='覆盖模块题号区间，如 "政治理论:1-15,常识判断:16-25,..."（省考卷题量不同于国考）')
    ap.add_argument("--fb", action="store_true",
                    help="粉笔导出版式：底边对齐行内公式图；按居中「（一）」标题收集资料分析材料；"
                         "跳过「一. 模块：…」小节标题行")
    a = ap.parse_args()

    if a.modules:
        global MODULE_RANGES
        MODULE_RANGES = []
        for seg in a.modules.split(","):
            name, rng = seg.split(":")
            lo, hi = rng.split("-")
            MODULE_RANGES.append((name.strip(), int(lo), int(hi)))

    doc = pymupdf.open(a.pdf)
    if a.fb:
        return main_fb(a, doc)
    img_root = os.path.join(a.imgdir, "题目图")
    if not a.no_images:
        os.makedirs(img_root, exist_ok=True)

    qs = []
    cur = None
    material_sets = []         # [{"items": [...], "after_q": 上一个题号, "kind": ziliao/group}]
    collecting_kind = "ziliao"
    appended = []              # 本题已落盘的文字片段 [(容器list, 下标)]，用于材料回捞

    def _add_material(m, kind="ziliao"):
        """材料按「中间有没有夹新题」成组：同一组题的多张表/多段文字算一个材料组。"""
        last_no = qs[-1]["no"] if qs else None
        if material_sets and material_sets[-1]["after_q"] == last_no \
                and material_sets[-1]["kind"] == kind:
            material_sets[-1]["items"].append(m)
        else:
            material_sets.append({"items": [m], "after_q": last_no, "kind": kind})

    def save_img(clip, prefix="q"):
        page_no = clip[0]
        rect = pymupdf.Rect(clip[1], clip[2], clip[3], clip[4])
        pix = doc[page_no].get_pixmap(clip=rect, matrix=pymupdf.Matrix(2.2, 2.2))
        raw = pix.tobytes("png")
        name = "%s-%s.png" % (prefix, hashlib.md5(raw).hexdigest()[:16])
        path = os.path.join(img_root, name)
        if not os.path.exists(path):
            with open(path, "wb") as f:
                f.write(raw)
        url = a.imgurl + name
        IMG_DIMS[url] = (int(round(rect.width)), int(round(rect.height)))
        return url

    for pno in range(doc.page_count):
        rows = page_rows(doc[pno])
        if len(rows) < 3 and pno not in (0, doc.page_count - 1):
            # 扫描件没有文本层，这里会明显为空；不要静默出空卷，直接提示走 OCR
            print("⚠ 第 %d 页几乎没有可提取文字（%d 行），可能是扫描页——"
                  "本工具要求 PDF 带文本层，扫描件需先 OCR 再用" % (pno + 1, len(rows)))
        marks = mark_material_rows(rows)
        collecting_material = False
        retracted = False
        for ri, row in enumerate(rows):
            line_parts = []      # 同一行内可能既有文字又有行内公式图
            for ii, it in enumerate(row["items"]):
                if (ri, ii) in marks:
                    collecting_material = True
                    collecting_kind = marks[(ri, ii)]

                if it["kind"] == "img":
                    # 大图且「上一题已经选完」→ 材料表；否则是本题的题干图/公式图
                    # （图形推理的题干图也有 333×151，只靠尺寸会误判，必须看上下文）
                    if it["w"] >= 250 and it["h"] >= 55 and cur is not None and cur["opt_open"]:
                        # 材料表：归到后面一组题
                        if not a.no_images:
                            url = save_img((pno, it["x"], it["y0"], it["x1"], it["y1"]), "mat")
                        else:
                            url = ""
                        _add_material({"type": "img", "url": url, "page": pno + 1})
                        collecting_material = False
                        if line_parts:
                            _flush_line(cur, line_parts)
                            line_parts = []
                        continue
                    url = ""
                    if not a.no_images:
                        url = save_img((pno, it["x"], it["y0"], it["x1"], it["y1"]))
                    line_parts.append(("img", url))
                    continue
                txt = it["text"]
                m = NUM_RE.match(txt)
                if m and it["x"] < LEFT_MARGIN_X:
                    if line_parts:
                        _flush_line(cur, line_parts)
                        line_parts = []
                    cur = new_q(int(m.group(1)), pno + 1, it["y0"])
                    qs.append(cur)
                    collecting_material = False
                    appended = []
                    retracted = False
                    cur["raw_rows"].append(clean_text(strip_ul(txt)))
                    continue
                if collecting_material and not OPT_RE.match(txt):
                    _add_material({"type": "text", "text": clean_text(strip_ul(txt)), "page": pno + 1},
                                  collecting_kind)
                    cur["raw_rows"].append(clean_text(strip_ul(txt)))
                    continue
                collecting_material = False
                line_parts.append(("text", txt))
                cur and cur["raw_rows"].append(clean_text(strip_ul(txt)))
            if line_parts:
                n0 = _sizes(cur)
                _flush_line(cur, line_parts)
                appended.extend(_new_parts(cur, n0))

    out = []
    for q in qs:
        if q["opt_open"]:
            q["page_end"] = max(q["page_end"], q["opts"][-1].get("page", q["page"]))
        stem, stem_html = assemble(q["stem_lines"])
        opts = []
        for o in q["opts"]:
            t, h = assemble(o["parts"])
            opts.append({"key": o["key"], "text": clean_text(t), "html": h})
        out.append({
            "no": q["no"], "page": q["page"], "page_end": q["page_end"],
            "module": module_of(q["no"]),
            "stem": clean_text(stem),
            "stem_html": stem_html,
            "options": opts,
            "stem_imgs": [v for k, v in q["stem_lines"] if k == "img"],
            "material": [],
            "raw_rows": q["raw_rows"],
        })

    # ---- 材料归属：资料分析按「材料组 × 每组 N 题」顺序切；不整除就把余数摊平并告警 ----
    data_qs = [o for o in out if o["module"] == "资料分析"]
    zl_sets = [m for m in material_sets if m["kind"] == "ziliao"]
    gp_sets = [m for m in material_sets if m["kind"] == "group"]
    warn = []
    if data_qs and zl_sets:
        n_set, n_q = len(zl_sets), len(data_qs)
        size = n_q // n_set
        if size * n_set == n_q:
            for i, ms in enumerate(zl_sets):
                for o in data_qs[i * size:(i + 1) * size]:
                    o["material"] = ms["items"]
        else:
            warn.append("材料组 %d 个、资料分析题 %d 道不能整除，材料归属需人工核对"
                        % (n_set, n_q))
            step = max(1, round(n_q / n_set))
            for i, ms in enumerate(zl_sets):
                for o in data_qs[min(i * step, n_q):(i + 1) * step]:
                    o["material"] = ms["items"]
    elif data_qs:
        warn.append("未识别到资料分析材料，请检查 PDF 是否为纯文字版")

    # 一拖五材料题：材料与题的对应关系拿不准（材料常印在无关题目之前），
    # 只抽出来等人工映射，不在这一步猜。
    for ms in gp_sets:
        warn.append("第 %s 题之后有一段材料题材料（%d 段），需在 material_map 里指定归属题号"
                    % (ms["after_q"], len(ms["items"])))

    meta = {"pdf": os.path.basename(a.pdf), "pages": doc.page_count, "count": len(out),
            "warn": warn,
            "group_materials": [{"after_q": ms["after_q"], "items": ms["items"]}
                                for ms in gp_sets]}
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump({"meta": meta, "items": out}, f, ensure_ascii=False, indent=1)
    print("页数 %d · 题目 %d 道 · 材料组 %d（资料分析）+ %d（材料题）"
          % (doc.page_count, len(out), len(zl_sets), len(gp_sets)))
    for w in warn:
        print("⚠ " + w)
    miss = [i for i in range(1, max([o["no"] for o in out] or [0]) + 1)
            if i not in {o["no"] for o in out}]
    if miss:
        print("缺号：%r" % miss)
    noopt = [o["no"] for o in out if len(o["options"]) < 2]
    if noopt:
        print("选项不足 2 个的题：%r" % noopt[:30])
    return 0


def _flush_line(cur, parts):
    """把一行逐片段塞进当前题：遇到「A.」开新选项，其余折行并入上一个选项；
    还没开选项时都算题干。一行里可能并联两个选项（A.… B.…），所以必须逐片段判。"""
    if cur is None:
        return
    for k, v in parts:
        if not v:
            continue
        if k == "text":
            m = OPT_RE.match(v)
            if m:
                head = m.group(2).strip()
                cur["opts"].append({"key": m.group(1),
                                    "parts": ([("text", head)] if head else []),
                                    "page": cur["page"]})
                cur["opt_open"] = True
                continue
        if cur["opt_open"] and cur["opts"]:
            cur["opts"][-1]["parts"].append((k, v))
        else:
            if k == "text" and circled_head(v) and cur["stem_lines"]:
                cur["stem_lines"].append(("text", "\n"))
            cur["stem_lines"].append((k, v))


def circled_head(s):
    """行首是 ①②③… 这类序号时，说明是新的一项，输出要换行（否则四句话会粘成一坨）。"""
    s = s.lstrip()
    return bool(s) and 0x2460 <= ord(s[0]) <= 0x2473


MAT_HEAD = re.compile(r"^(\d{4}年|某|下表|上表|图\d|表\d)")


def _stem_closed(q):
    """题干已经收尾（问句/冒号），说明下一段不可能是它的续排。"""
    for k, v in reversed(q["stem_lines"]):
        if k == "text" and v.strip():
            return v.strip()[-1] in "？：?："
    return False


def _material_like(s):
    """资料分析材料段：必须带强统计口径词（同比、亿元、%…），且不是选项、不是①②③、
    不是提问句、不是「（1）（2）」条件罗列。"""
    s = s.strip()
    if len(s) < 30 or circled_head(s) or OPT_RE.match(s):
        return False
    if re.match(r"^(填入|依次填入|下列|根据|以下|这段|文段|问|如|若|请|（\d）|\(\d\))", s):
        return False
    return bool(re.search(r"(同比|亿元|万亿元|%|％|个百分点|万人次)", s))


GROUP_MAT_RE = re.compile(r"(要求如下|如下[:：]|规则如下|条件如下|安排如下)")
COND_RE = re.compile(r"^（[1-9１-９]）")


def mark_material_rows(rows):
    """预扫描：标出本页「材料段起始片段」→ {(行号,列号): 'ziliao'|'group'}。

    判定用「缩进 + 内容」双条件，缩进单独用会误伤（言语的文段、语句排序也缩进）：
      · 资料分析：缩进 + 带同比/亿元/%
      · 材料题：缩进 + 「要求如下」，或缩进 + 下一两行就是「要求如下 / （1）」
        （总述句本身没有标志词，只能往后看一行）
    一旦标成材料起点，状态机就一直收材料，直到遇到选项或题号。
    """
    seq = []
    for i, row in enumerate(rows):
        for j, it in enumerate(row["items"]):
            if it["kind"] != "text":
                continue
            txt = it["text"]
            if it["x"] < 55 or OPT_RE.match(txt) or NUM_RE.match(txt):
                continue
            if len(txt.strip()) < 12:
                continue
            seq.append(((i, j), txt.strip()))

    marks = {}
    for n, (pos, txt) in enumerate(seq):
        if _material_like(txt):
            marks[pos] = "ziliao"
            continue
        if _group_material_like(txt) or COND_RE.match(txt):
            marks[pos] = "group"
            continue
        for nxt in seq[n + 1:n + 3]:
            if GROUP_MAT_RE.search(nxt[1]) or COND_RE.match(nxt[1]):
                marks[pos] = "group"
                break
    return marks


def _group_material_like(s):
    """「一拖五」材料题的材料段：判断推理里带条件罗列的总述段（如 8 次会议怎么排）。
    它同样首行缩进、长、不像提问句，但没有统计数据，所以单独一条规则。"""
    s = s.strip()
    if len(s) < 30 or circled_head(s) or OPT_RE.match(s):
        return False
    if re.match(r"^(填入|依次填入|下列|根据|以下|这段|文段|问|如|若|请)", s):
        return False
    return bool(GROUP_MAT_RE.search(s))


def _sizes(q):
    """记下当前题的片段长度快照，用来算「这一行新加了哪些片段」。"""
    if not q:
        return (0, 0)
    last = len(q["opts"][-1]["parts"]) if q["opts"] else 0
    return (len(q["stem_lines"]), last)


def _new_parts(q, n0):
    """对比快照，返回本行新落盘的片段 [(容器, 下标)]。"""
    out = []
    if not q:
        return out
    for idx in range(n0[0], len(q["stem_lines"])):
        out.append((q["stem_lines"], idx))
    if q["opts"]:
        parts = q["opts"][-1]["parts"]
        for idx in range(n0[1], len(parts)):
            out.append((parts, idx))
    return out


def _retract(q, appended, add_material, limit=3):
    """材料题的「总述句」常被当成上一题的题干/末尾选项折行先落盘了，这里把它收回来。
    只在「本题题干」和「最后一项选项」里回收（材料总述必然紧接在整题末尾），
    遇到以问号/冒号收尾的句子就停（那是真正的提问句），避免把上一题拆坏。"""
    if not q:
        return
    ok_lists = [q["stem_lines"]]
    if q["opts"]:
        ok_lists.append(q["opts"][-1]["parts"])
    pulled = []
    for lst, idx in reversed(list(appended)):
        if len(pulled) >= limit or idx >= len(lst) or idx != len(lst) - 1:
            break
        if not any(lst is x for x in ok_lists):
            break
        k, v = lst[idx]
        if k != "text" or len(v.strip()) < 12:
            break
        if v.strip()[-1] in "？：?:":
            break
        lst.pop()
        pulled.append(v)
    for v in reversed(pulled):
        add_material({"type": "text", "text": clean_text(v)}, "group")


def assemble(parts):
    """把片段列表拼成 (纯文本, HTML)：\\n 为分段符，图片单独成段或行内。"""
    blocks, buf = [], []
    for k, v in parts:
        if k == "text" and v == "\n":
            blocks.append(buf)
            buf = []
        else:
            buf.append((k, v))
    blocks.append(buf)

    plain_parts, html_parts = [], []
    for blk in blocks:
        texts = [v for k, v in blk if k == "text"]
        imgs = [v for k, v in blk if k == "img"]
        if not any(t.strip() for t in texts) and not imgs:
            continue
        t = strip_ul(join_text(texts)).strip()
        plain_parts.append((t or "") + ("[图]" * len(imgs)))
        if not texts or not t:
            for u in imgs:
                w, h = IMG_DIMS.get(u, (0, 0))
                html_parts.append('<p><img src="%s"%s /></p>'
                                  % (u, (' width="%d" height="%d"' % (w, h)) if w else ""))
            continue
        # 文字段按「中文直连、ASCII 之间补空格」的规则拼，图片按原位置内联
        seg, run = [], []
        for k, v in blk:
            if k == "text":
                run.append(v.strip())
                continue
            if run:
                seg.append(_ul_html(join_text(run)))
                run = []
            w, h = IMG_DIMS.get(v, (0, 0))
            seg.append('<img flag="tex" src="%s"%s />'
                       % (v, (' width="%d" height="%d"' % (w, h)) if w else ""))
        if run:
            seg.append(_ul_html(join_text(run)))
        html_parts.append("<p>%s</p>" % "".join(seg).replace("</u><u>", ""))
    return "\n".join(plain_parts), "".join(html_parts)


FB_HEAD_RE = re.compile(r"^[一二三四五六七八九十]+\s*[.．]\s*\S+[:：]")
FB_MAT_HEAD_RE = re.compile(r"^[（(][一二三四五六七八九十]+[）)]$")
# 粉笔版式里「小节标题」常折成两行：首行以冒号开头、末尾没句号；续行短且以「。」收尾
FB_HEAD_TAIL_RE = re.compile(r"^(的答案|个最恰当的答案|答案)[。.]?$")
FORMULA_MAX_W, FORMULA_MAX_H = 60, 40


def _is_formula(w, h):
    """行内公式 / 分数 / 百分数 / m² 小图：矮（<=40pt）且不宽（<=120pt）。
    图推合图 334×150、岩石照片 122×114、饼图 91×91 都不会命中。"""
    return bool(w) and h <= 40 and w <= 120


def _fb_assemble(parts):
    """与 assemble() 同口径，但只给「行内小公式图」（宽<=60 且高<=40）打 flag="tex"。
    图推合图 / 岩石照片 / 饼图都大于这个尺寸，不能当公式反色。"""
    blocks, buf = [], []
    for k, v, w, h in parts:
        if k == "text" and v == "\n":
            blocks.append(buf); buf = []
        else:
            buf.append((k, v, w, h))
    blocks.append(buf)
    plain_parts, html_parts = [], []
    for blk in blocks:
        texts = [v for k, v, w, h in blk if k == "text"]
        imgs = [(v, w, h) for k, v, w, h in blk if k == "img"]
        if not any(t.strip() for t in texts) and not imgs:
            continue
        t = strip_ul(join_text(texts)).strip()
        plain_parts.append((t or "") + ("[图]" * len(imgs)))
        if not texts or not t:
            for u, w, h in imgs:
                flag = ' flag="tex"' if _is_formula(w, h) else ""
                html_parts.append('<p><img%s src="%s"%s /></p>'
                                  % (flag, u, (' width="%d" height="%d"' % (w, h)) if w else ""))
            continue
        seg, run = [], []
        for k, v, w, h in blk:
            if k == "text":
                run.append(v.strip()); continue
            if run:
                seg.append(_ul_html(join_text(run))); run = []
            flag = ' flag="tex"' if _is_formula(w, h) else ""
            seg.append('<img%s src="%s"%s />'
                       % (flag, v, (' width="%d" height="%d"' % (w, h)) if w else ""))
        if run:
            seg.append(_ul_html(join_text(run)))
        html_parts.append("<p>%s</p>" % "".join(seg).replace("</u><u>", ""))
    return "\n".join(plain_parts), "".join(html_parts)


def main_fb(a, doc):
    """粉笔导出 PDF 的拆卷：题号/选项规则同通用版，材料按「（一）…」分块收集。"""
    img_root = os.path.join(a.imgdir, "题目图")
    if not a.no_images:
        os.makedirs(img_root, exist_ok=True)

    def save_img(clip, prefix="q"):
        page_no = clip[0]
        rect = pymupdf.Rect(clip[1], clip[2], clip[3], clip[4])
        pix = doc[page_no].get_pixmap(clip=rect, matrix=pymupdf.Matrix(2.2, 2.2))
        raw = pix.tobytes("png")
        name = "%s-%s.png" % (prefix, hashlib.md5(raw).hexdigest()[:16])
        path = os.path.join(img_root, name)
        if not os.path.exists(path):
            with open(path, "wb") as f:
                f.write(raw)
        return a.imgurl + name, int(round(rect.width)), int(round(rect.height))

    qs = []
    cur = None
    mat_groups = []
    grp = None            # 当前材料组
    in_mat = False
    mat_paras = []        # 当前材料段的富文本片段 [(kind, val, w, h)]
    skip_cont = 0

    def add_part(kind, val, w=0, h=0):
        mat_paras.append((kind, val, w, h))

    def flush_para():
        nonlocal mat_paras
        if not mat_paras or grp is None:
            mat_paras = []; return
        plain, html_s = _fb_assemble(mat_paras)
        if plain.strip() or html_s.strip():
            grp["items"].append({"type": "text", "text": clean_text(plain), "html": html_s,
                                 "page": grp["page"]})
        mat_paras = []

    def flush_line(parts):
        """parts: [(kind, val, w, h)]；行内按 x 已排序。"""
        nonlocal cur
        if cur is None:
            return
        for kind, val, w, h in parts:
            if not val:
                continue
            if kind == "text":
                m = OPT_RE.match(val)
                if m:
                    head = m.group(2).strip()
                    cur["opts"].append({"key": m.group(1),
                                        "parts": ([("text", head, 0, 0)] if head else []),
                                        "page": cur["page"]})
                    cur["opt_open"] = True
                    continue
            if cur["opt_open"] and cur["opts"]:
                cur["opts"][-1]["parts"].append((kind, val, w, h))
            else:
                if kind == "text" and circled_head(val) and cur["stem_lines"]:
                    cur["stem_lines"].append(("text", "\n", 0, 0))
                cur["stem_lines"].append((kind, val, w, h))

    for pno in range(doc.page_count):
        rows = page_rows(doc[pno], anchor_bottom=True)
        if pno == doc.page_count - 1 and not any(
                it["kind"] == "text" and NUM_RE.match(it["text"]) for r in rows for it in r["items"]):
            continue  # 末页（二维码/宣传图）没有题目，整页跳过
        for row in rows:
            items = row["items"]
            # 封面页等首题之前的行不参与拆题（避免把封面大图当材料）
            if cur is None and not any(it["kind"] == "text" and NUM_RE.match(it["text"])
                                       and it["x"] < LEFT_MARGIN_X for it in items):
                continue
            # 1) 小节标题行：整行跳过；标题没写完时续行也跳过
            first_txt = next((it for it in items if it["kind"] == "text"), None)
            if skip_cont > 0 and first_txt is not None:
                t = first_txt["text"].strip()
                if FB_HEAD_TAIL_RE.match(t) or (not NUM_RE.match(t) and len(t) <= 20 and t.endswith("。")):
                    skip_cont -= 1
                    continue
                skip_cont = 0
            if first_txt is not None and items[0] is first_txt and FB_HEAD_RE.match(first_txt["text"]):
                skip_cont = 0 if first_txt["text"].rstrip().endswith("。") else 1
                # 标题在资料分析处出现后，后续「（一）」才按材料处理；模块区间由 --modules 给
                continue
            # 2) 居中「（一）」：开始新的一组资料分析材料
            if len(items) == 1 and items[0]["kind"] == "text" and FB_MAT_HEAD_RE.match(items[0]["text"].strip()) \
                    and items[0]["x"] > 150:
                flush_para()
                grp = {"after_q": qs[-1]["no"] if qs else None, "items": [], "page": pno + 1}
                mat_groups.append(grp)
                in_mat = True
                mat_paras = []
                continue
            # 2b) 无「（一）」标志词的资料分析文字材料：排在某题选项之后、段首缩进(x>55)的整行。
            #     只认资料分析模块；跨页回到题目时选项行（B./C./D. 且 x<55）结束材料。
            if not in_mat and cur is not None and cur.get("opt_open") and first_txt is not None \
                    and first_txt["x"] > 55 and module_of(cur["no"]) == "资料分析" \
                    and not OPT_RE.match(first_txt["text"]):
                flush_para()
                grp = {"after_q": cur["no"], "items": [], "page": pno + 1}
                mat_groups.append(grp)
                in_mat = True
                mat_paras = []
            elif in_mat and first_txt is not None and first_txt["x"] < 55 \
                    and OPT_RE.match(first_txt["text"]):
                flush_para()
                in_mat = False
            # 3) 逐片段处理
            line_parts = []
            if in_mat:
                # 段首缩进（x0≈64）开新段；续行 x0≈43 并入当前段。整行只判一次，
                # 行内公式后面的「。」「；…」不算新段。
                ft = next((it for it in items if it["kind"] == "text"), None)
                if ft is not None and ft["x"] > 55 and mat_paras:
                    flush_para()
            for it in items:
                if it["kind"] == "img":
                    w, h = int(round(it["w"])), int(round(it["h"]))
                    url, _, _ = (save_img((pno, it["x"], it["y0"], it["x1"], it["y1"]),
                                         "mat" if (in_mat and (it["w"] >= 120 or it["h"] >= 60)) else "q")
                                 if not a.no_images else ("", 0, 0))
                    if in_mat:
                        if it["w"] >= 120 or it["h"] >= 60:
                            flush_para()
                            grp["items"].append({"type": "img", "url": url, "page": pno + 1})
                        else:
                            add_part("img", url, w, h)
                        continue
                    if it["w"] >= 250 and it["h"] >= 55 and cur is not None and cur["opt_open"]:
                        # 非资料分析区的大图仍按通用规则当材料（本卷未出现，保留兜底）
                        flush_para()
                        if grp is None or grp["after_q"] != (qs[-1]["no"] if qs else None):
                            grp = {"after_q": qs[-1]["no"] if qs else None, "items": [], "page": pno + 1}
                            mat_groups.append(grp)
                        grp["items"].append({"type": "img", "url": url, "page": pno + 1})
                        continue
                    line_parts.append(("img", url, w, h))
                    continue
                txt = it["text"]
                m = NUM_RE.match(txt)
                if m and it["x"] < LEFT_MARGIN_X:
                    if in_mat:
                        flush_para()
                        in_mat = False
                    if line_parts:
                        flush_line(line_parts); line_parts = []
                    cur = {"no": int(m.group(1)), "page": pno + 1, "page_end": pno + 1,
                           "stem_lines": [], "opts": [], "opt_open": False, "raw_rows": [clean_text(strip_ul(txt))]}
                    qs.append(cur)
                    continue
                if in_mat:
                    add_part("text", clean_text(txt))
                    if cur is not None:
                        cur["raw_rows"].append(clean_text(strip_ul(txt)))
                    continue
                line_parts.append(("text", txt, 0, 0))
                if cur is not None:
                    cur["raw_rows"].append(clean_text(strip_ul(txt)))
            if line_parts:
                flush_line(line_parts)
        # 页尾若材料段还开着（资料分析材料跨页）保留 mat_paras 继续接下一页
    flush_para()

    out = []
    for q in qs:
        stem, stem_html = _fb_assemble(q["stem_lines"])
        opts = []
        imgs = []
        for o in q["opts"]:
            t, h = _fb_assemble(o["parts"])
            opts.append({"key": o["key"], "text": clean_text(t), "html": h})
        for k, v, w, h in q["stem_lines"]:
            if k == "img":
                imgs.append(v)
        out.append({"no": q["no"], "page": q["page"], "page_end": q["page_end"],
                    "module": module_of(q["no"]), "stem": clean_text(stem), "stem_html": stem_html,
                    "options": opts, "stem_imgs": imgs, "material": [], "raw_rows": q["raw_rows"]})

    # 资料分析材料分配：材料组按顺序对应当前组之后的题；每组 5 题
    data_qs = [o for o in out if o["module"] == "资料分析"]
    zl_sets = [g for g in mat_groups if g["items"]]
    warn = []
    if data_qs and zl_sets:
        size = 5
        if len(zl_sets) * size == len(data_qs):
            for i, g in enumerate(zl_sets):
                for o in data_qs[i * size:(i + 1) * size]:
                    o["material"] = g["items"]
        else:
            warn.append("材料组 %d 个、资料分析题 %d 道不能整除，材料归属需人工核对" % (len(zl_sets), len(data_qs)))
            step = max(1, round(len(data_qs) / len(zl_sets)))
            for i, g in enumerate(zl_sets):
                for o in data_qs[min(i * step, len(data_qs)):(i + 1) * step]:
                    o["material"] = g["items"]
    elif data_qs:
        warn.append("未识别到资料分析材料，请检查 PDF 是否为纯文字版")

    meta = {"pdf": os.path.basename(a.pdf), "pages": doc.page_count, "count": len(out),
            "warn": warn, "group_materials": []}
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump({"meta": meta, "items": out}, f, ensure_ascii=False, indent=1)
    print("页数 %d · 题目 %d 道 · 材料组 %d（资料分析）" % (doc.page_count, len(out), len(zl_sets)))
    for w in warn:
        print("⚠ " + w)
    miss = [i for i in range(1, max([o["no"] for o in out] or [0]) + 1) if i not in {o["no"] for o in out}]
    if miss:
        print("缺号：%r" % miss)
    noopt = [o["no"] for o in out if len(o["options"]) < 2]
    if noopt:
        print("选项不足 2 个的题：%r" % noopt[:30])
    return 0


if __name__ == "__main__":
    sys.exit(main())
