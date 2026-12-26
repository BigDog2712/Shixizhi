# -*- coding: utf-8 -*-
"""题库修复回归测试（材料错配治理 / 不确定题保护 / 选项正文去重 / 考点精确匹配）。

约束：
  - 绝不 import server.py（import 会触发建库/迁移副作用）：材料判定函数按 AST 单独
    compile + exec 进干净命名空间；
  - kaogong.db 只以 mode=ro 打开，不写库、不写 users.db；
  - 依赖题库的用例在 kaogong.db 不存在时自动 skip，纯逻辑用例始终运行。
"""
import ast
import json
import os
import pathlib
import re
import sqlite3
import subprocess
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SERVER_PY = ROOT / "server.py"
APP_JS = ROOT / "static" / "app.js"
INDEX_HTML = ROOT / "static" / "index.html"
DB_PATH = ROOT / "kaogong.db"

ASSIGN_NAMES = {
    "MAT_SHOW_MODULES", "MAT_SHORT_STEM", "YUYAN_INDEPENDENT_STEM",
    "_MAT_CHANGSHI_PTR", "MAT_CHANGSHI_PTR_PREFIX", "MAT_SMALL_GROUP_MAX", "_SMALL_MAT_REFS",
    "_MAT_HEADER", "_MAT_POINTER", "_PARA_NUM", "_PARA_STEM", "_PARA_STEM_EXCL",
    "_MAT_EXPLICIT", "_EXPLICIT_MAT_REFS",
    "_MAT_REVIEW_PTR", "_MAT_REVIEW_SHULIAO", "_MAT_REVIEW_ZHENGZHI",
    "MAT_REVIEW_STEM_SHORT", "MAT_REVIEW_STEM_LOGIC", "MAT_REVIEW_MAT_MIN",
    "_MATERIAL_REVIEW_HIDDEN", "_MATERIAL_EXTRA_VISIBLE",
    "_LEAK_CALLOUT", "_LEAK_BLOCKQUOTE", "_LEAK_LINE", "_ANS_LEAK_PATTERNS",
    "_DOUBT_HEAD",
}
FUNC_NAMES = {
    "_plain_for_mat", "_explicit_mat_refs", "_small_mat_refs", "material_visible",
    "_material_review_reason", "_material_needs_review",
    "strip_leak_blocks", "mask_answer_leak", "safe_material", "clean_card",
    "clean_doubt",
}


def _user_schema(con):
    """空的内存用户库：让 clean_card 的 reveal 分支能查到（空）用户表。"""
    con.executescript(
        "CREATE TABLE notes(qid TEXT, user_id INT, text TEXT, updated TEXT);"
        "CREATE TABLE favorites(qid TEXT, user_id INT);"
        "CREATE TABLE doubt_status(qid TEXT, user_id INT, status TEXT, note TEXT);"
        "CREATE TABLE srs(qid TEXT, user_id INT, wrong INT);"
        "CREATE TABLE review_verified(qid TEXT, status TEXT, verified_answer TEXT, "
        "supplement TEXT, source_name TEXT, source_url TEXT, reasoning TEXT);")


def material_namespace(qcon=None):
    """把材料判定相关顶层赋值/函数从 server.py 抽出来，exec 到干净命名空间。

    qcon —— 只读题库连接（sqlite3，row_factory=Row）；为 None 时用空内存库占位
    （纯逻辑用例不查库：_explicit_mat_refs 返回空集合）。
    """
    src = SERVER_PY.read_text(encoding="utf-8")
    tree = ast.parse(src)
    nodes = []
    for item in tree.body:
        if isinstance(item, ast.Assign):
            names = {t.id for t in item.targets if isinstance(t, ast.Name)}
            if names & ASSIGN_NAMES:
                nodes.append(item)
        elif isinstance(item, ast.FunctionDef) and item.name in FUNC_NAMES:
            nodes.append(item)
    module = ast.Module(body=nodes, type_ignores=[])
    ast.fix_missing_locations(module)

    ucon = sqlite3.connect(":memory:")
    ucon.row_factory = sqlite3.Row
    _user_schema(ucon)
    if qcon is None:
        qcon = ucon

    def _exec(sql, args):
        if "qdb." in sql:
            return qcon.execute(sql.replace("qdb.", ""), args)
        return ucon.execute(sql, args)

    def q_all(sql, args=()):
        return [dict(r) for r in _exec(sql, args).fetchall()]

    def q_one(sql, args=()):
        r = _exec(sql, args).fetchone()
        return dict(r) if r else None

    ns = {
        "re": re, "json": json, "q_all": q_all, "q_one": q_one,
        "DEFAULT_UID": 1,
        "bank_of": lambda qid: None, "qbank_display": lambda qid: "",
        "clean_doubt": lambda s: (s or "").strip(),
    }
    exec(compile(module, str(SERVER_PY), "exec"), ns)
    return ns


def _row(**kw):
    """构造一条足够让 clean_card 跑起来的题库行。"""
    base = {
        "id": 1, "qid": "t1", "module": "言语理解与表达", "category": "片段阅读",
        "kadian": "", "region": "国考", "year": "2026", "paper": "测试卷",
        "ask_model": "", "reasoning": "", "fastest": "", "pitfalls": "", "mother": "",
        "stem": "题干", "options": "[]", "answer": "A", "analysis": "",
        "material": "", "material_ref": "", "doubt": "", "related": "",
    }
    base.update(kw)
    return base


class MaterialVisibleRuleTest(unittest.TestCase):
    """material_visible 的五条规则 + 不确定题保护（纯逻辑，不查库）。"""

    @classmethod
    def setUpClass(cls):
        cls.ns = material_namespace(None)

    def vis(self, module, stem="", material="", ref=""):
        return self.ns["material_visible"](module, stem, material, ref)

    def test_ziliao_always_visible(self):
        self.assertTrue(self.vis("资料分析", "从表中可以看出", "某表"))
        self.assertTrue(self.vis("资料分析", "", ""))

    def test_empty_module_defaults_to_visible(self):
        self.assertTrue(self.vis("", "题干", "材料"))

    def test_explicit_pointer_any_module(self):
        self.assertTrue(self.vis("数量关系", "结合材料，可推出：", "无关材料"))
        self.assertTrue(self.vis("常识判断", "根据所给数据，下列说法正确的是", "无关材料"))

    def test_yuyan_short_piece_is_hidden(self):
        # 片段阅读：题干自带文段，材料框只是章节块噪声
        stem = "这段文字意在强调，文化传承需要久久为功。" * 2
        self.assertFalse(self.vis("言语理解与表达", stem, "完全无关的一篇文章"))

    def test_yuyan_long_independent_stem_blocks_group_link(self):
        # 言语长题干独立题不继承组级联动；_MAT_POINTER 也不作为依据
        stem = "文中提到的研究表明，社会发展需要多方协同。" * 8
        self.assertFalse(self.vis("言语理解与表达", stem, "阅读下面的文章，回答下列五题。正文…", "r1"))

    def test_header_with_short_stem_is_visible(self):
        mat = "阅读下面的文章，回答下列五题。\n第一段……"
        self.assertTrue(self.vis("言语理解与表达", "这篇文章意在说明：", mat))

    def test_header_with_pointer_in_jinjian_is_visible(self):
        mat = "阅读下面的材料，回答下列问题。\n材料正文……"
        self.assertTrue(self.vis("判断推理", "以上材料中，文中提到的人是谁？" + "字" * 40, mat))

    def test_para_numbered_chapter_is_visible(self):
        mat = "①城市治理需要精细。②……③……"
        self.assertTrue(self.vis("言语理解与表达", "根据文意，本文主要说明了什么", mat))
        # 独立题固定问法不补
        self.assertFalse(self.vis("言语理解与表达", "依次填入画横线部分最恰当的一项是", mat))

    def test_circled_para_question_is_visible(self):
        """圈号段号 + 观点/是指/主要讲的是/内容是：篇章小题不能再被藏掉。"""
        mat = "①北京故事的讲述……②胡同生活……③……④……"
        for stem in ("第②段主要讲的是：", "在第②段中，“怀旧情怀”的“旧”是指：",
                     "作者在第④段最想表达的观点是：", "第③段内容是针对哪项工作提出来的？",
                     "根据第③段，下图所示形制与原文相符的是："):
            self.assertTrue(self.vis("言语理解与表达", stem, mat), stem)
        # 独立题固定问法仍不补
        self.assertFalse(self.vis("言语理解与表达", "依次填入画横线部分最恰当的一项是", mat))

    def test_para_number_after_250_chars_is_visible(self):
        """段落编号落在材料 250 字之后（如《流浪地球》篇末①②③④）也必须识别。"""
        mat = "正" * 300 + "……①第一处②第二处③第三处④第四处"
        self.assertTrue(self.vis("言语理解与表达", "以下说法符合作者观点的是：", mat))
        self.assertTrue(self.vis("言语理解与表达", "“这句话”应放到最后一段中的：", mat))
        # 组头声明仍只在正文前 250 字内认，避免正文中途偶然出现“阅读下列”误判
        self.assertFalse(self.vis("言语理解与表达", "下列说法正确的是：" + "字" * 80,
                                  "正" * 300 + "阅读下面的文章，回答下列问题" + "①" * 1))

    def test_manual_material_whitelist(self):
        """无组头无段落编号的篇章组：逐题白名单放行，同组其它题不受影响。"""
        mat = "科学向来和正确画等号……关于“祝融星”的风波……"
        vis = self.ns["material_visible"]
        self.assertTrue(vis("言语理解与表达", "“祝融星”的例子最适合作为下列哪项科学家精神的例证？",
                            mat, "Me6316bc8c684ae", "4652263"))
        self.assertTrue(vis("言语理解与表达", "勒维耶之所以提出了新行星假设，是因为：",
                            mat, "Me6316bc8c684ae", "4652248"))
        self.assertFalse(vis("言语理解与表达", "“祝融星”的例子最适合作为下列哪项科学家精神的例证？",
                             mat, "Me6316bc8c684ae", "4652264"))

    def test_headerless_noise_is_hidden(self):
        mat = "某市汽车产业产销情况统计。"
        self.assertFalse(self.vis("数量关系", "某车间原计划生产多少件？" + "字" * 80, mat))

    def test_changshi_material_pointer_prefix(self):
        mat = "某材料正文……"
        # 常识判断：题干前缀明确指代材料 → 显示（2295494 / 5703811 / 12118344 同型）
        self.assertTrue(self.vis("常识判断", "材料中提到的“双随机、一公开”体现了监管方式改革。" + "字" * 80, mat))
        self.assertTrue(self.vis("常识判断", "上面公文的版头部分必须标识的格式内容有：", mat))
        self.assertTrue(self.vis("常识判断", "根据案例，该市规划局行为违法之处有：", mat))
        # 仅认前 20 字：题干自带完整案例、句中偶然出现「本案中」的独立题不放行
        self.assertFalse(self.vis("常识判断", "王某是某纺织公司员工……" + "字" * 300 + "本案中应当如何认定？", mat))
        # 「有机材料」不是材料指代（人工判误配的 2453097 同型）
        self.assertFalse(self.vis("常识判断", "它是一种有机材料，其分子间结构相对松弛。下列关于镜片的表述错误的是：", mat))


class MaterialNeedsReviewTest(unittest.TestCase):
    """不确定题保护：判据与 reason 标签。"""

    @classmethod
    def setUpClass(cls):
        cls.ns = material_namespace(None)

    def reason(self, module, stem, material):
        return self.ns["_material_review_reason"](module, stem, material)

    def test_ziliao_never_review(self):
        self.assertEqual(self.reason("资料分析", "文中数据表明", "x" * 200), "")

    def test_short_stem_with_pointer(self):
        self.assertEqual(self.reason("言语理解与表达", "文中画横线部分的意思是：".ljust(10), "x" * 200),
                         "stem_ptr")
        self.assertEqual(self.reason("常识判断", "根据文章，下列说法正确的是：" + "字" * 20, "x" * 200),
                         "stem_ptr")

    def test_logic_group(self):
        self.assertEqual(self.reason("判断推理", "以下哪位老师教数学？" + "字" * 10, "王莉、李明、丁勇三人分工……" + "字" * 60),
                         "logic_group")
        # 材料太短（空材料）不算不确定题
        self.assertEqual(self.reason("判断推理", "以下哪位老师教数学？" + "字" * 10, "短"), "")

    def test_shuliao_like(self):
        self.assertEqual(self.reason("数量关系", "表中数据表明，2026 年增长率为多少？" + "字" * 80, "x" * 100),
                         "shuliao_like")

    def test_zhengzhi(self):
        self.assertEqual(self.reason("政治理论", "上述材料体现了什么？" + "字" * 60, "x" * 100), "zhengzhi")

    def test_bool_wrapper(self):
        self.assertTrue(self.ns["_material_needs_review"]("判断推理", "短文：" , "字" * 100))
        self.assertFalse(self.ns["_material_needs_review"]("资料分析", "短文", "字" * 100))


class CleanCardMaterialTest(unittest.TestCase):
    """clean_card：material / material_hidden / 解析阶段也剥离 callout。"""

    @classmethod
    def setUpClass(cls):
        cls.ns = material_namespace(None)

    def card(self, reveal, **kw):
        return self.ns["clean_card"](_row(**kw), reveal=reveal)

    def test_hidden_material_sends_empty_string_and_flag(self):
        # 数量关系 + 长题干 + 无组头材料 → 规则隐藏
        c = self.card(False, module="数量关系", stem="某班有多少人？" + "字" * 100,
                      material="某市产销情况统计。", material_ref="r1")
        self.assertEqual(c["material"], "")
        self.assertEqual(c["material_hidden"], 1)

    def test_visible_ziliao_flag_zero(self):
        c = self.card(False, module="资料分析", stem="从表中可知", material="<p>表 1</p>", material_ref="r1")
        self.assertEqual(c["material_hidden"], 0)
        self.assertTrue(c["material"])

    def test_review_saved_question_keeps_material(self):
        # 判断推理短题干 + 有实质材料：规则隐藏，但不确定保护保留显示
        c = self.card(False, module="判断推理", stem="王莉和李明谁教数学？", material="三人分工如下……" + "字" * 80,
                      material_ref="r1")
        self.assertEqual(c["material_hidden"], 0)
        self.assertTrue(c["material"])

    def test_callout_stripped_in_both_modes(self):
        mat = "第一段正文。\n> [!warning] 疑点（官方解析可能有误）\n> 答案选 B，故本题不选 A\n第二段正文。"
        for reveal in (False, True):
            c = self.card(reveal, module="资料分析", stem="从文中可知", material=mat, material_ref="r1")
            self.assertNotIn("[!warning]", c["material"])
            self.assertNotIn("答案选 B", c["material"])
            self.assertIn("第一段正文", c["material"])
            self.assertIn("第二段正文", c["material"])

    def test_answer_reveal_normalizes_is_answer_flags(self):
        """部分新卷 options 的 is_answer 缺失/错位：揭示答案时按标准答案重新点亮正确项。"""
        opts = '[{"key":"A","text":"甲"},{"key":"B","text":"乙"},{"key":"C","text":"丙"},{"key":"D","text":"丁"}]'
        c = self.card(True, answer="A", options=opts)
        self.assertEqual([o["key"] for o in c["options"] if o.get("is_answer")], ["A"])
        # 标记错位（库里标了 B，标准答案是 A）也以答案列为准
        bad = '[{"key":"A","text":"甲"},{"key":"B","text":"乙","is_answer":true}]'
        c2 = self.card(True, answer="A", options=bad)
        self.assertEqual([o["key"] for o in c2["options"] if o.get("is_answer")], ["A"])
        # 非单个字母答案（多选 / 组合）不覆盖原有标记
        c3 = self.card(True, answer="AB", options=bad)
        self.assertEqual([o["key"] for o in c3["options"] if o.get("is_answer")], ["B"])
        # 做题阶段仍未揭示：全部强制 False
        c4 = self.card(False, answer="A", options=bad)
        self.assertEqual([o["key"] for o in c4["options"] if o.get("is_answer")], [])

    def test_plain_blockquote_without_callout_is_kept(self):
        mat = "> 这是一句普通引用，不是备注块。\n正文"
        c = self.card(True, module="资料分析", stem="从文中可知", material=mat, material_ref="r1")
        self.assertIn("这是一句普通引用", c["material"])

    def test_no_material_rows_never_flagged(self):
        """material_hidden=1 只表示「本来有材料、被规则隐藏」；本来没材料一律 0。"""
        # 本来没材料的非资料分析题：长题干、无指代 → 规则「不放行」但没有材料可藏
        c = self.card(False, module="数量关系", stem="某班有多少人？" + "字" * 100,
                      material="", material_ref="r1")
        self.assertEqual(c["material"], "")
        self.assertEqual(c["material_hidden"], 0)
        # 本来没材料但题干命中明确指代（规则放行）→ 0
        c2 = self.card(False, module="数量关系", stem="结合材料，可推出：", material="")
        self.assertEqual(c2["material_hidden"], 0)
        # 资料分析本来没材料的 13 题 → 0
        c3 = self.card(False, module="资料分析", stem="从表中可知", material="")
        self.assertEqual(c3["material_hidden"], 0)
        # 本来没材料、题干短且带指代（会进不确定保护）→ 0，不能伪装成「有材料被隐藏」
        c4 = self.card(False, module="言语理解与表达", stem="文中画横线部分的意思是：", material="")
        self.assertEqual(c4["material"], "")
        self.assertEqual(c4["material_hidden"], 0)
        # reveal=True 同样口径
        c5 = self.card(True, module="数量关系", stem="某班有多少人？" + "字" * 100, material="")
        self.assertEqual(c5["material_hidden"], 0)

    def test_flag_one_only_when_material_actually_hidden(self):
        """有材料才可能是 1：被隐藏 → 1；资料分析/组级联动/不确定保护 → 0。"""
        # 有材料 + 规则隐藏 → 1
        c = self.card(False, module="常识判断", stem="下列说法正确的是：" + "字" * 100,
                      material="某段与题干无关的章节块材料。", material_ref="r9")
        self.assertEqual(c["material_hidden"], 1)
        # 有材料 + 规则显示（资料分析）→ 0
        c2 = self.card(False, module="资料分析", stem="从表中可知", material="<p>表</p>")
        self.assertEqual(c2["material_hidden"], 0)
        # 有材料 + 不确定保护 → 0
        c3 = self.card(False, module="判断推理", stem="王莉和李明谁教数学？", material="三人分工如下……" + "字" * 80)
        self.assertEqual(c3["material_hidden"], 0)


def _readonly_db():
    con = sqlite3.connect("file:" + str(DB_PATH) + "?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    return con


@unittest.skipUnless(DB_PATH.exists(), "kaogong.db 不在，跳过题库全量口径复核")
class MaterialCountsOnRealBankTest(unittest.TestCase):
    """在本库 28287 题上复核规则口径（与交付汇总一致；2026-12-15 晚新增第二季模考卷 130 题、2026-12-16 新增第一季模考卷 130 题、2026-12-16 下午新增 2026 下半年省考第三十五/三十六/三十七季模考卷 380 题，各卷均含 20 道带材料资料分析）。"""

    @classmethod
    def setUpClass(cls):
        cls.con = _readonly_db()
        cls.ns = material_namespace(cls.con)
        cls.rows = [dict(r) for r in cls.con.execute(
            "SELECT id,qid,module,category,paper,stem,material,material_ref FROM questions")]
        cls.counts = cls._tally()

    @classmethod
    def tearDownClass(cls):
        cls.con.close()

    @classmethod
    def _tally(cls):
        ns = cls.ns
        out = {"with_material": 0, "shown_rule": 0, "hidden_rule": 0, "review": 0,
               "hidden_final": 0, "shown_final": 0, "ziliao_no_material": 0, "by_module": {}}
        for r in cls.rows:
            if not r["material"]:
                if "资料分析" in (r["module"] or ""):
                    out["ziliao_no_material"] += 1
                continue
            out["with_material"] += 1
            vis = ns["material_visible"](r["module"], r["stem"], r["material"], r["material_ref"], r["qid"])
            review = ns["_material_needs_review"](r["module"], r["stem"], r["material"], r["qid"])
            if vis:
                out["shown_rule"] += 1
            else:
                out["hidden_rule"] += 1
                if review:
                    out["review"] += 1
                    out["by_module"][r["module"]] = out["by_module"].get(r["module"], 0) + 1
            if vis or review:
                out["shown_final"] += 1
            else:
                out["hidden_final"] += 1
        return out

    def test_rule_totals(self):
        # 2026-12-15 复核补丁后真值：清空 5 题错配 material（19452367/2261989/2343426/
        # 4652148/2261637），并因 5658328 归类改判为资料分析（材料仍空）使 ziliao_no_material +1；
        # v20261215.2 收口把同组 5658329/5658331/5658332 也改判为资料分析（材料仍空）→ 再 +3。
        # v20261215.4：再按同卷同材料组 5658330 的统计表题图回填 5658328/5658329/5658331/5658332
        # 的 material（资料分析恒显示）→ with_material +4、shown +4、ziliao_no_material -4。
        # 旧值：上轮 7347/4226/3121/342/2779/4568；v1–v4 7346/4227/3119/342/2777/4569。
        # 常识材料型题显示规则修复：题干前缀指代材料 + 「一拖N」小材料组（≤6 题）放行 128 题，
        # 其中 11 题原本靠不确定题保护显示 → review 342→331、hidden_final 2777→2660、shown_final 4569→4686。
        # 2026-12-15 晚新增模考卷 130 题：资料分析 111–130 共 20 题带材料且恒显示 →
        # with_material 7346→7366、shown_rule 4355→4375、shown_final 4686→4706，其余不变。
        # 2026-12-16 新增第一季模考卷 130 题：同样 20 题带材料资料分析（恒显示）→
        # with_material 7366→7386、shown_rule 4375→4395、shown_final 4706→4726，其余不变。
        # 2026-12-16 下午新增 35/36/37 三季模考卷 380 题：各 20 题带材料资料分析（恒显示，共 +60）→
        # with_material 7386→7446、shown_rule 4395→4455、shown_final 4726→4786，其余不变。
        # 2026-12-16 篇章原文漏放修复：圈号段号/观点问法补 6 题（其中 5509664 原靠不确定题保护显示，
        # 规则计数 +1、review -1），祝融星组逐题白名单 3 题 → 规则显示 4455→4464、review 331→330、
        # hidden_final 2660→2652、shown_final 4786→4794。
        # 2026-12-20 段落编号改用材料全文匹配（不再只看前 250 字）+ 篇章问法补原文/选文/最后一段/
        # 汉字与阿拉伯数字段号：新放行 18 题（含用户截图 2020 北京乡镇《流浪地球》组 2453232/2453234），
        # 其中 20 题原靠不确定题保护显示转为规则直放（review 330→310）→
        # shown_rule 4464→4502、hidden_rule 2982→2944、hidden_final 2652→2634、shown_final 4794→4812。
        # 2026-12-20 导入《四海公考 · 资料分析600题（2026）》600 题：全部带材料图且模块为资料分析
        # （恒显示）→ with_material 7446→8046、shown_rule 4502→5102、shown_final 4812→5412，
        # hidden_rule 2944 / review 310 / hidden_final 2634 / ziliao_no_material 13 不变。
        # 2026-12-20 二次清理（删资料分析非五题组 740 题 + 无材料散题 181 题，共 921 题）：
        # 其中带材料 908 题全部为资料分析恒显示 → with_material 8046→7138、shown_rule 5102→4194、
        # shown_final 5412→4504；hidden_rule 2944 / review 310 / hidden_final 2634 不变；
        # 无材料的资料分析散题清零 → ziliao_no_material 13→0（原 13 道疑似材料题被删）。
        # 2026-12-21 恢复五套模考的资料分析题：100 题全部带材料且资料分析恒显示 →
        # with_material 7138→7238、shown_rule 4194→4294、shown_final 4504→4604，其余不变。
        # 2026-12-26 录入 2024 黑龙江省考卷：新题 106–115 共 10 题全部带材料且资料分析恒显示 →
        # with_material 7238→7248、shown_rule 4294→4304、shown_final 4604→4614，其余不变。
        c = self.counts
        self.assertEqual(c["with_material"], 7248)
        self.assertEqual(c["shown_rule"], 4304)
        self.assertEqual(c["hidden_rule"], 2944)
        self.assertEqual(c["review"], 310)
        self.assertEqual(c["hidden_final"], 2634)
        self.assertEqual(c["shown_final"], 4614)
        self.assertEqual(c["ziliao_no_material"], 0)

    def test_review_by_module(self):
        self.assertEqual(self.counts["by_module"], {
            "言语理解与表达": 197, "判断推理": 96, "数量关系": 15,
            "常识判断": 1, "政治理论": 1,
        })

    def test_mismatch_samples_are_hidden(self):
        for qid in ("2367873", "5445830", "5911222", "2028406"):
            r = dict(self.con.execute("SELECT * FROM questions WHERE qid=?", (qid,)).fetchone())
            card = self.ns["clean_card"](r, reveal=False)
            self.assertEqual(card["material"], "", qid)
            self.assertEqual(card["material_hidden"], 1, qid)

    def test_screenshot_questions_keep_material(self):
        """2026-12-16 用户截图反馈的漏放题：做题页必须拿得到原文。"""
        for qid in ("4652263", "5509668", "4652248", "4652250",
                    "5509665", "5509666", "1752838", "2448582",
                    "2453232", "2453234"):
            r = dict(self.con.execute("SELECT * FROM questions WHERE qid=?", (qid,)).fetchone())
            self.assertTrue(r["material"], qid)
            card = self.ns["clean_card"](r, reveal=False)
            self.assertEqual(card["material"], r["material"], qid)
            self.assertEqual(card["material_hidden"], 0, qid)

    def test_judged_mismatch_35_are_hidden(self):
        """人工复核判定为误配的 35 题：material 必须为空串、material_hidden=1。"""
        hidden = self.ns["_MATERIAL_REVIEW_HIDDEN"]
        self.assertEqual(len(hidden), 35)
        for qid in hidden:
            row = self.con.execute("SELECT * FROM questions WHERE qid=?", (qid,)).fetchone()
            self.assertIsNotNone(row, qid)
            card = self.ns["clean_card"](dict(row), reveal=False)
            self.assertEqual(card["material"], "", qid)
            self.assertEqual(card["material_hidden"], 1, qid)

    def test_changshi_material_group_cards_are_visible(self):
        """常识「一拖N」小材料组（≤6 题）整组放行：5703788 组与 2295494 均要能做题。"""
        for qid in ("2295494", "5703788", "5703845", "5703799"):
            r = dict(self.con.execute("SELECT * FROM questions WHERE qid=?", (qid,)).fetchone())
            card = self.ns["clean_card"](r, reveal=False)
            self.assertTrue(card["material"], qid)
            self.assertEqual(card["material_hidden"], 0, qid)

    def test_judged_changshi_mismatch_still_hidden(self):
        """人工判为材料误配的 3 道常识题：规则放宽后仍不得放行。"""
        for qid in ("2453097", "2742105", "5703717"):
            r = dict(self.con.execute("SELECT * FROM questions WHERE qid=?", (qid,)).fetchone())
            card = self.ns["clean_card"](r, reveal=False)
            self.assertEqual(card["material"], "", qid)
            self.assertEqual(card["material_hidden"], 1, qid)

    def test_ziliao_cards_never_hidden(self):
        rows = self.con.execute("SELECT * FROM questions WHERE module LIKE '%资料分析%' LIMIT 300").fetchall()
        hidden = [r["qid"] for r in rows
                  if self.ns["clean_card"](dict(r), reveal=False)["material_hidden"]]
        self.assertEqual(hidden, [])

    def test_material_callout_materials_count(self):
        pat = self.ns["_LEAK_CALLOUT"]
        hits = sum(1 for r in self.con.execute("SELECT material FROM questions WHERE IFNULL(material,'')<>''")
                   if pat.search(r["material"]))
        # 2026-12-20 资料分析清理（删 921 题，其中 39 道材料的疑点块命中）→ 151
        self.assertEqual(hits, 151)

    def test_material_hidden_flag_distribution(self):
        """全库 28287 题：material_hidden=1 只落在「本来有材料、被规则隐藏」的 2634 题上。

        本来就没材料的题（含 67 道题干带指代但无材料的题）与规则/保护放行的题都必须是 0。
        2026-12-15 复核补丁清空 5 题错配 material：旧值 2779 / 4568 → 2777 / 4565；
        v20261215.4 回填 4 题材料（资料分析恒显示）→ 2777 / 4569；
        常识材料型题显示规则修复放行 117 题 → 现 2660 / 4686。
        2026-12-15 晚新增第二季模考卷 20 道带材料资料分析题（恒显示）→ 2660 / 4706。
        2026-12-16 新增第一季模考卷 20 道带材料资料分析题（恒显示）→ 2660 / 4726。
        2026-12-16 下午新增 35/36/37 三季模考卷 60 道带材料资料分析题（恒显示）→ 2660 / 4786。
        2026-12-16 篇章原文漏放修复（圈号段落 + 祝融星组白名单）放行 8 题 → 2652 / 4794。
        2026-12-20 段落编号全文匹配 + 篇章问法补全放行 18 题（含 2020 北京乡镇 2453232/2453234）→ 2634 / 4812。
        2026-12-20 导入四海资料分析 600 题（全部带材料、资料分析恒显示）→ 2634 / 5412。
        2026-12-21 恢复五套模考资料分析 100 题（全部带材料、资料分析恒显示）→ 2634 / 4604。
        2026-12-26 录入 2024 黑龙江省考卷新题 106–115（10 题全部带材料、资料分析恒显示）→ 2634 / 4614。
        """
        flag1 = flag0_with_material = flag0_without_material = 0
        bad = []
        for r in self.con.execute("SELECT * FROM questions"):
            row = dict(r)
            d = self.ns["clean_card"](row, reveal=False)
            if d["material_hidden"]:
                flag1 += 1
                # 只有本来有材料才会是 1，且此时 material 必须是空串
                if not row["material"] or d["material"] != "":
                    bad.append(row["qid"])
            elif row["material"]:
                flag0_with_material += 1
            else:
                flag0_without_material += 1
        self.assertEqual(bad, [])
        # 2026-12-20 资料分析清理：删掉 908 道带材料恒显示题 + 13 道无材料题 → 4504 / 20828
        # 2026-12-21 恢复五套模考资料分析 100 题（带材料恒显示）→ 4604 / 20828
        # 2026-12-26 录入 2024 黑龙江省考卷新题 106–115（10 题带材料恒显示）→ 4614 / 20828
        self.assertEqual(flag1, 2634)
        self.assertEqual(flag0_with_material, 4614)
        self.assertEqual(flag0_without_material, 28076 - 2634 - 4614)


class OptionBodyDedupTest(unittest.TestCase):
    """前端选项正文去重 optBody：所有选项正文渲染处都已改用它。"""

    @classmethod
    def setUpClass(cls):
        cls.js = APP_JS.read_text(encoding="utf-8")

    def test_all_option_bodies_use_optbody(self):
        # 渲染处全部改成 optBody(o)，源码里只剩 optBody 内部这一处 `o.html || esc(o.label`
        self.assertEqual(self.js.count("o.html || esc(o.label || '')"), 1)
        self.assertNotIn("o.html || esc(o.label)", self.js)
        self.assertGreaterEqual(self.js.count("optBody(o)"), 8)
        # 上报陪读的 payload 结构保持原样（label 仍传正文）
        self.assertIn("label: o.html || o.label || ''", self.js)

    def test_optbody_runtime_behavior(self):
        src = self.js
        m = re.search(r"function optBody\(o\)\s*\{", src)
        self.assertIsNotNone(m, "optBody 未定义")
        # 找到配对的右花括号
        i = src.index("{", m.start())
        depth, j = 0, i
        while j < len(src):
            if src[j] == "{":
                depth += 1
            elif src[j] == "}":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        fn_src = src[m.start():j + 1]
        script = (
            "const esc = (s) => (s || '').replace(/[&<>\"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','\"':'&quot;'}[c]));\n"
            + fn_src + "\n"
            "const cases = [\n"
            "  {key:'A',label:'A',html:'A'},\n"
            "  {key:'B',label:'B'},\n"
            "  {key:'C',label:'C',html:'C '},\n"
            "  {key:'D',label:'增长速度',html:'增长速度'},\n"
            "  {key:'A',html:'<p>12%</p>'},\n"
            "  {key:'D',label:'D',html:'5'},\n"
            "  {key:'',label:'正文'},\n"
            "];\n"
            "console.log(JSON.stringify(cases.map(o => optBody(o))));\n"
        )
        res = subprocess.run(["node", "-e", script], capture_output=True, text=True,
                             encoding="utf-8", check=False)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(json.loads(res.stdout), ["", "", "", "增长速度", "<p>12%</p>", "5", "正文"])


class FrontendVersionSyncTest(unittest.TestCase):
    """版本号：meta 为唯一来源，index.html 的 ?v= 与 app.js 的 APP_VER 必须一致。"""

    def test_versions_aligned(self):
        html = INDEX_HTML.read_text(encoding="utf-8")
        js = APP_JS.read_text(encoding="utf-8")
        meta = re.search(r'<meta name="kg-app-ver" content="([^"]+)">', html).group(1)
        self.assertEqual(meta, "shixizhi-1.0.0-preview.20261226a")
        self.assertEqual(set(re.findall(r"\?v=([0-9A-Za-z._-]+)", html)), {meta})
        self.assertIn("const APP_VER = '%s';" % meta, js)


class KadianExactMatchTest(unittest.TestCase):
    """考点混合口径：只有 /api/browse 传 exact_kadian=True；传完整考点值走精确匹配，
    手输片段退回 LIKE；其余入口始终 LIKE。"""

    def test_hybrid_source_contract(self):
        src = SERVER_PY.read_text(encoding="utf-8")
        self.assertIn("def build_where(module, category, kadian, exact_kadian=False):", src)
        self.assertIn("def _kadian_is_exact(kadian):", src)
        self.assertIn('WHERE kadian=? LIMIT 1', src)
        self.assertIn('if exact_kadian and _kadian_is_exact(kadian):\n'
                      '            cond.append("q.kadian=?")', src)
        self.assertIn('cond.append("q.kadian LIKE ?"); args.append("%" + kadian + "%")', src)
        self.assertIn('cond, args = build_where(g("module"), g("category"), g("kadian"), exact_kadian=True)', src)
        # 其余调用点都不带 exact_kadian
        calls = re.findall(r"build_where\([^\n]*\)", src)
        with_exact = [c for c in calls if "exact_kadian=True" in c]
        self.assertEqual(len(with_exact), 1)
        # 且该调用在 /api/browse 分支内
        browse_at = src.index('if path == "/api/browse":')
        nxt = src.index('if path == "/api/kadian":')
        self.assertIn("exact_kadian=True", src[browse_at:nxt])

    def _build_where_with_stub(self, full_values):
        """AST 抽出 build_where + _kadian_is_exact，q_one 用「库里有哪些完整考点」的假实现替身。"""
        tree = ast.parse(SERVER_PY.read_text(encoding="utf-8"))
        nodes = [n for n in tree.body
                 if isinstance(n, ast.FunctionDef) and n.name in ("build_where", "_kadian_is_exact")]
        module = ast.Module(body=nodes, type_ignores=[])
        ast.fix_missing_locations(module)
        calls = []

        def q_one(sql, args=()):
            calls.append((sql, args))
            if "WHERE kadian=?" in sql:
                return {"x": 1} if args and args[0] in full_values else None
            return None

        ns = {"q_one": q_one, "_calls": calls}
        exec(compile(module, str(SERVER_PY), "exec"), ns)
        return ns["build_where"], ns["_kadian_is_exact"], calls

    def test_full_kadian_value_uses_exact_match(self):
        full = "言语理解与表达/片段阅读/主旨概括"
        build, _is_exact, calls = self._build_where_with_stub({full})
        cond, args = build("", "", full, exact_kadian=True)
        self.assertEqual(cond, " AND q.kadian=?")
        self.assertEqual(args, [full])
        # 存在性查询带 LIMIT 1，只问「是不是完整考点」，不做全表扫描
        self.assertEqual(len(calls), 1)
        self.assertIn("WHERE kadian=? LIMIT 1", calls[0][0])
        self.assertEqual(calls[0][1], (full,))

    def test_partial_kadian_value_falls_back_to_like(self):
        full = "言语理解与表达/片段阅读/主旨概括"
        build, is_exact, _ = self._build_where_with_stub({full})
        self.assertFalse(is_exact("主旨概括"))
        cond, args = build("", "", "主旨概括", exact_kadian=True)
        self.assertEqual(cond, " AND q.kadian LIKE ?")
        self.assertEqual(args, ["%主旨概括%"])

    def test_exact_flag_off_always_like(self):
        full = "判断推理/逻辑判断/翻译推理"
        build, _, _ = self._build_where_with_stub({full})
        cond, args = build("", "", full)
        self.assertEqual(cond, " AND q.kadian LIKE ?")
        self.assertEqual(args, ["%" + full + "%"])

    def test_mixed_module_category_unchanged(self):
        full = "资料分析/综合/增长率"
        build, _, _ = self._build_where_with_stub({full})
        cond, args = build("资料分析", "综合", full, exact_kadian=True)
        self.assertEqual(cond, " AND q.module=? AND q.category=? AND q.kadian=?")
        self.assertEqual(args, ["资料分析", "综合", full])
        # kadian 缺失时不查库、不加条件
        cond2, args2 = build("资料分析", "", "", exact_kadian=True)
        self.assertEqual(cond2, " AND q.module=?")
        self.assertEqual(args2, ["资料分析"])

    def test_browse_kadian_input_kept(self):
        """真题浏览的「考点名」输入框必须保留（手输片段仍可模糊过滤），go() 仍读它。"""
        js = APP_JS.read_text(encoding="utf-8")
        self.assertIn('<input id="b-kd" size="16"', js)
        self.assertIn("kadian: bankView ? '' : val('b-kd')", js)
        # 考点导航/薄弱考点点进来时 f.kadian 要回填进输入框
        self.assertIn('value="${esc(f.kadian)}"', js)


if __name__ == "__main__":
    unittest.main()
