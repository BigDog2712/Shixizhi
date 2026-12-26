# -*- coding: utf-8 -*-
"""2026-12-15 题库复核补丁（疑点题 1577 复核 + 用户丢弃 18 题修复；v20261215.4 收口版）回归测试。

约束：
  - 绝不 import server.py（import 会触发建库/迁移副作用）：启动自愈钩子
    ensure_qbank_fixes 按 AST 单独 compile + exec 进干净命名空间再调用；
  - kaogong.db 只以 mode=ro 打开；写库幂等性只在内存库/临时库上验；
  - 交付物（题库复核-20261215/ 下的 CSV）不存在时自动 skip。
"""
import ast
import contextlib
import csv
import hashlib
import io
import json
import os
import pathlib
import sqlite3
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SERVER_PY = ROOT / "server.py"
DB_PATH = ROOT / "kaogong.db"
FIX_JSON = ROOT / "qbank-data" / "qbank-fixes-20261215.json"
APPLY_PY = ROOT / "tools" / "qbank" / "apply_qbank_fixes.py"
DELIVERY = ROOT.parent / "题库复核-20261215"
CSV_1577 = DELIVERY / "疑点复核结果_1577.csv"
CSV_FIXED = DELIVERY / "已修复题目明细.csv"
CSV_DROPPED = DELIVERY / "丢弃题修复清单.csv"

# 修复前基线（2026-12-15 11:59 拉取的副本 / 本轮改动前实测）
# 2026-12-15 晚：题库新增《2027上半年省考第二季行测模考大赛（通用卷）》130 题（qid 19889679–19889808）
# 并写入 ai_json（130 条，ai_model=ai-20261215-bot），基线随之刷新：27647→27777、ai 非空 15450→15580。
# 2026-12-16：新增《2027上半年省考第一季行测模考大赛（通用卷）》130 题（qid 19889809–19889938）
# 并写入 ai_json（130 条，ai_model=ai-20261216-bot），基线随之刷新：27777→27907、ai 非空 15580→15710。
# 2026-12-16 下午：新增《2026下半年省考第三十五/三十六/三十七季行测模考大赛（通用卷）》共 380 题
# （qid 19889939–19890318，按要求只拆结构、不做答案与解析，不写 ai_json），基线刷新：
# 27907→28287、ai 非空保持 15710、导入试卷 260→640。
# 2026-12-20：导入《四海公考 · 资料分析600题（2026）》600 题（qid 91000001–91000600，source=导入试卷，
# 不写 ai_json），基线刷新：28287→28887、ai 非空保持 15710、导入试卷 640→1240。
# 2026-12-20 二次清理：资料分析删除非五题组 740 题 + 无材料散题 181 题，共 921 题
# （蒸馏库 -719、导入试卷 -100、原始库 -82、真题录入 -20），基线刷新：
# 28887→27966、ai 非空 15710→15642（删掉 68 条带 ai_json 的题）、本地新题 141→121。
# 2026-12-21：恢复五套模考误删的资料分析题（导入试卷 +100、其中 40 条带 ai_json），
# 基线刷新：27966→28066、ai 非空 15642→15682、导入试卷 1140→1240。
# 2026-12-26：录入《2024年黑龙江省公务员录用考试《行测》题（网友回忆版）》：新增资料分析 106–115 共 10 题
# （qid 19890319–19890328，source=导入试卷，不写 ai_json），已有 110 题只回填 fb_* 列；基线刷新：
# 28066→28076、ai 非空保持 15682、导入试卷 1240→1250。
AI_ROWS = 28076
AI_NONEMPTY = 15682
AI_COLS_SHA256 = "08f6d49a4f5ccd86004eecfaba4e0fd84d1191faef78611530b434a085dc574b"
SOURCES = {"原始库": 16142, "真题录入": 120, "蒸馏库": 10563, "补录": 1, "导入试卷": 1250}
LOCAL_NEW_ID_RANGE = (92406, 92546)
LOCAL_NEW_COUNT = 121
# 2026-12-20 资料分析清理中被删除的题号（旧修复/复核记录里只剩留档）
PURGED_QIDS = ("12882058", "52117", "5658328", "5658329", "5658331", "5658332", "827355")
PURGED_CLEARED_QIDS = ("12882058", "52117", "827355")

PROTECTED = ("ai_json", "ai_model", "ai_at", "source")
# 已修正并摘除疑点标注的 18 题（doubt 清空；CSV 仍按 1577 行留档，库里 doubt<>'' = 1559）
# = 9 解析笔误 + F4 护栏内实修 8 题 + 2033334（笔记数据修正）
CLEARED_DOUBT_QIDS = ("827355", "12536434", "12882058", "5510391", "5445845",
                      "2742275", "19526389", "2256357", "2423324", "2033334",
                      "52117", "4651813", "2633391", "2052028", "2188220",
                      "18643854", "5832483", "2047660")
# QA 收口 F4：有护栏修掉的 8 道「解析文字瑕疵」（仍是 1577 行内的疑点题）
F4_FIXED_QIDS = ("52117", "4651813", "2633391", "2052028", "2188220", "18643854",
                 "5832483", "2047660")
# QA 收口 F1：按「先判争议」规则从无误桶改判为 命题争议·保留官方答案 的 12 行
RECLASSIFIED_CONTRO = ("2261654", "5697866", "2423345", "2247343", "2676668", "2133630",
                       "2456407", "2676496", "2062834", "2045768", "2051066", "4651821")


def _readonly():
    con = sqlite3.connect("file:%s?mode=ro" % DB_PATH, uri=True)
    con.row_factory = sqlite3.Row
    return con


def _load_apply_module():
    """把 apply_qbank_fixes.py 当普通模块加载（它不 import server，无副作用）。"""
    import importlib.util
    spec = importlib.util.spec_from_file_location("apply_qbank_fixes_t", str(APPLY_PY))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _ai_hash(con):
    h = hashlib.sha256()
    n = 0
    for row in con.execute(
            "SELECT qid,IFNULL(ai_json,''),IFNULL(ai_model,''),IFNULL(ai_at,'') "
            "FROM questions ORDER BY qid"):
        h.update(("\x1f".join(row) + "\x1e").encode("utf-8"))
        n += 1
    return n, h.hexdigest()


class FixesJsonTest(unittest.TestCase):
    """qbank-fixes-20261215.json 结构：只含白名单字段，绝不涉及 ai_*。"""

    @classmethod
    def setUpClass(cls):
        cls.data = json.loads(FIX_JSON.read_text(encoding="utf-8"))
        cls.fixes = cls.data["fixes"]

    def test_schema(self):
        self.assertEqual(self.data["version"], "20261215.4")
        self.assertEqual(len(self.fixes), 29)
        self.assertEqual(sum(len(f["fields"]) for f in self.fixes), 75)
        qids = [f["qid"] for f in self.fixes]
        self.assertEqual(len(qids), len(set(qids)))
        for f in self.fixes:
            self.assertIn(f["category"], ("doubt", "same_type", "dropped"))
            for field, new in f["fields"].items():
                self.assertNotIn(field, PROTECTED, f["qid"])
                self.assertIn(field, ("stem", "options", "answer", "analysis", "material",
                                      "material_ref", "module", "category", "kadian",
                                      "ask_model", "reasoning", "fastest", "pitfalls",
                                      "mother", "doubt"))
                self.assertIsInstance(new, str)
                self.assertIn(field, f["old"])
                self.assertNotEqual(f["old"][field], new, "%s.%s 前后相同" % (f["qid"], field))
            self.assertTrue(f["reason"].strip())
            self.assertIsInstance(f["source"], list)
        # 固定断言（v20261215.4）：18 条疑点题修正（9 解析笔误 + 8 护栏解析笔误 + 1 笔记数据）
        # + 10 条 dropped（7 题用户丢弃 + 5658329/5658331/5658332 同组错标）+ 1 条 same_type（2033342）
        # v20261215.4 只在 4 条 dropped（5658328/5658329/5658331/5658332）上增加 material 回填，条数不变、字段 71→75
        self.assertEqual(sum(1 for f in self.fixes if f["category"] == "doubt"), 18)
        self.assertEqual(sum(1 for f in self.fixes if f["category"] == "dropped"), 10)
        self.assertEqual(sorted(f["qid"] for f in self.fixes if f["category"] == "same_type"),
                         ["2033342"])
        self.assertEqual(sorted(f["qid"] for f in self.fixes if f["category"] == "dropped"),
                         sorted(["19452367", "2261989", "2343426", "4652148", "2261637",
                                 "5658328", "2136892", "5658329", "5658331", "5658332"]))
        self.assertEqual(sorted(f["qid"] for f in self.fixes if f["class"] == "已修正·解析"),
                         sorted(["827355", "12536434", "12882058", "5510391", "5445845",
                                 "2742275", "19526389", "2256357", "2423324",
                                 "52117", "4651813", "2633391", "2052028", "2188220",
                                 "18643854", "5832483", "2047660"]))
        self.assertEqual(sorted(f["qid"] for f in self.fixes if f["class"] == "已修正·数据"),
                         sorted(["2033334", "2033342", "19452367", "2261989", "2343426",
                                 "4652148", "2261637", "5658328", "5658329", "5658331",
                                 "5658332", "2136892"]))
        # "doubt" 只做「原文 → 空串」清空，且恰好是那 18 道已修正疑点题
        cleared = [f for f in self.fixes if "doubt" in f["fields"]]
        self.assertEqual(sorted(f["qid"] for f in cleared), sorted(CLEARED_DOUBT_QIDS))
        for f in cleared:
            self.assertEqual(f["fields"]["doubt"], "")
            self.assertTrue((f["old"].get("doubt") or "").strip())

    def test_no_ai_columns_anywhere_in_patch(self):
        blob = json.dumps(self.data, ensure_ascii=False)
        for col in ("ai_json", "ai_model", "ai_at"):
            self.assertNotIn(col, blob)

    def test_only_whitelisted_columns_touched(self):
        blob = json.dumps(self.fixes, ensure_ascii=False)
        for col in ("ai_json", "ai_model", "ai_at"):
            self.assertNotIn(col, blob)


@unittest.skipUnless(DB_PATH.exists(), "kaogong.db 不存在，跳过题库全量校验")
class BankAfterFixTest(unittest.TestCase):
    """补丁已落库 + 红线不变。"""

    @classmethod
    def setUpClass(cls):
        cls.con = _readonly()
        cls.fixes = json.loads(FIX_JSON.read_text(encoding="utf-8"))["fixes"]
        cls.m = _load_apply_module()

    @classmethod
    def tearDownClass(cls):
        cls.con.close()

    def test_all_fixes_applied(self):
        missing = []
        for f in self.fixes:
            row = self.con.execute(
                "SELECT %s FROM questions WHERE qid=?" % ",".join(f["fields"]),
                (f["qid"],)).fetchone()
            if row is None:
                missing.append(f["qid"])
                continue
            for i, field in enumerate(f["fields"]):
                self.assertEqual(row[i], f["fields"][field], "%s.%s 未落库" % (f["qid"], field))
        # 2026-12-20 资料分析清理删掉的旧修复题（不在库内属预期）
        self.assertEqual(sorted(set(missing)), sorted(PURGED_QIDS))

    def test_plan_all_done_no_conflict(self):
        rows = self.m.plan(self.con, self.m.load_fixes(str(FIX_JSON))["fixes"])
        self.assertEqual(len(rows), 75)
        # 清理后库内已不存在的 7 题（共 26 个字段行）显示 missing_row，其余全部 done
        miss = sum(len(f["fields"]) for f in self.fixes if f["qid"] in PURGED_QIDS)
        bad = [r for r in rows if r["status"] != "done"]
        self.assertEqual(len(bad), miss)
        self.assertTrue(all(r["status"] == "missing_row" for r in bad))
        self.assertEqual({r["qid"] for r in bad}, set(PURGED_QIDS))

    def test_totals_and_ai_columns_untouched(self):
        q = lambda sql: self.con.execute(sql).fetchone()[0]
        self.assertEqual(q("SELECT COUNT(*) FROM questions"), AI_ROWS)
        self.assertEqual(q("SELECT COUNT(*) FROM questions WHERE IFNULL(doubt,'')<>''"), 1380)
        self.assertEqual(q("SELECT COUNT(*) FROM questions WHERE IFNULL(ai_json,'')<>''"), AI_NONEMPTY)
        n, sha = _ai_hash(self.con)
        self.assertEqual(n, AI_ROWS)
        self.assertEqual(sha, AI_COLS_SHA256)
        self.assertEqual(q("PRAGMA integrity_check"), "ok")

    def test_source_distribution_unchanged(self):
        got = {r[0]: r[1] for r in self.con.execute(
            "SELECT source,COUNT(*) FROM questions GROUP BY 1")}
        self.assertEqual(got, SOURCES)

    def test_local_new_141_untouched(self):
        lo, hi = LOCAL_NEW_ID_RANGE
        self.assertEqual(self.con.execute(
            "SELECT COUNT(*) FROM questions WHERE id BETWEEN ? AND ?", (lo, hi)).fetchone()[0],
            LOCAL_NEW_COUNT)
        for f in self.fixes:
            row = self.con.execute("SELECT id FROM questions WHERE qid=?", (f["qid"],)).fetchone()
            if row is None:
                self.assertIn(f["qid"], PURGED_QIDS)
                continue
            self.assertFalse(lo <= row[0] <= hi, f["qid"])

    def test_dropped_question_field_targets(self):
        # v20261215.4：同卷同材料组 5658330 的统计表题图，回填给同组缺材料的 4 题
        TABLE_IMG = '<p><img width="648px" height="605px" src="/90-图片/题目图/188b8e7f3aa9a32.webp" /></p>'
        exp = {
            "19452367": {"material": "", "material_ref": ""},
            "2261989": {"module": "判断推理", "category": "逻辑判断", "material": ""},
            "2343426": {"module": "常识判断", "category": "政治常识", "material": ""},
            "4652148": {"material": "", "material_ref": ""},
            "2261637": {"material": "", "material_ref": ""},
            "5658328": {"module": "资料分析", "category": "其他", "material_ref": "", "material": TABLE_IMG},
            "5658329": {"module": "资料分析", "category": "其他", "material_ref": "", "answer": "B", "material": TABLE_IMG},
            "5658331": {"module": "资料分析", "category": "其他", "material_ref": "", "answer": "C", "material": TABLE_IMG},
            "5658332": {"module": "资料分析", "category": "其他", "material_ref": "", "answer": "A", "material": TABLE_IMG},
            "2136892": {"category": "科技常识", "kadian": "科技常识"},
        }
        gone = []
        for qid, fields in exp.items():
            got = self.con.execute("SELECT * FROM questions WHERE qid=?", (qid,)).fetchone()
            if got is None:
                gone.append(qid)
                continue
            row = dict(got)
            for k, v in fields.items():
                self.assertEqual(row[k], v, "%s.%s" % (qid, k))
            self.assertEqual(row["doubt"], "", qid)   # 丢弃题未被打上疑点标记
        # 5658328/5658329/5658331/5658332 是无材料的资料分析散题，2026-12-20 已随清理删除
        self.assertEqual(sorted(gone), ["5658328", "5658329", "5658331", "5658332"])
        # 2261989 归类后考点与同型题（2262059/2262061）一致
        self.assertEqual(
            self.con.execute("SELECT kadian FROM questions WHERE qid='2261989'").fetchone()[0],
            self.con.execute("SELECT kadian FROM questions WHERE qid='2262059'").fetchone()[0])
        # F7 同组（5658328/5658329/5658331/5658332）已随资料分析清理删除，不再留库
        # 共用同一悬空 material_ref 的 10 道无关数量题未被波及
        self.assertEqual(self.con.execute(
            "SELECT COUNT(*) FROM questions WHERE material_ref='Mba5909f510f6ed'").fetchone()[0], 10)
        self.assertEqual(self.con.execute(
            "SELECT module FROM questions WHERE qid='5657670'").fetchone()[0], "数量关系")

    def test_analysis_typos_fixed_text(self):
        checks = {
            "827355": ["1-82.6%=17.4%"],
            "12536434": ["=431.2万辆"],
            "12882058": ["利润总额（3.01%）"],
            "5510391": ["D项：物业公司"],
            "5445845": ["D项：商务部发布"],
            "2742275": ["A项：小赵买了一辆国产新能源汽车"],
            "19526389": ["微生物检测"],
            "2256357": ["并非介绍贿赂罪"],
            "2423324": ["C项：火成岩被含盐溶液瓦解"],
        }
        for qid, needles in checks.items():
            row = self.con.execute("SELECT analysis FROM questions WHERE qid=?", (qid,)).fetchone()
            if row is None:
                self.assertIn(qid, PURGED_QIDS)
                continue
            ana = row[0]
            for s in needles:
                self.assertIn(s, ana, qid)
        # 2033334 笔记里的 58500 已订正为 55500
        r = self.con.execute(
            "SELECT ask_model,reasoning,fastest,pitfalls FROM questions WHERE qid='2033334'").fetchone()
        self.assertIn("55500", r["reasoning"])
        self.assertNotIn("−2316", r["reasoning"])
        self.assertIn("55500", r["pitfalls"])
        # 公式图引用未被破坏：9 题解析仍保留全部 flag="tex" 引用
        for qid in ("827355", "12536434", "12882058", "2187853"):
            row = self.con.execute("SELECT analysis FROM questions WHERE qid=?", (qid,)).fetchone()
            if row is None:
                self.assertIn(qid, PURGED_QIDS)
                continue
            ana = row[0]
            self.assertEqual(ana.count('flag="tex"'), ana.count("<img"), qid)

    def test_doubt_cleared_only_for_fixed_18(self):
        """18 道已修正题（9 解析笔误 + F4 8 题 + 2033334）doubt 已清空，其余题未波及。"""
        self.assertEqual(len(CLEARED_DOUBT_QIDS), 18)
        self.assertEqual(len(set(CLEARED_DOUBT_QIDS)), 18)
        for qid in CLEARED_DOUBT_QIDS:
            if qid in PURGED_CLEARED_QIDS:
                self.assertIsNone(self.con.execute(
                    "SELECT doubt FROM questions WHERE qid=?", (qid,)).fetchone(), qid)
                continue
            self.assertEqual(self.con.execute(
                "SELECT doubt FROM questions WHERE qid=?", (qid,)).fetchone()[0], "", qid)
        # F4 实修的 8 题也在清空集合内（doubt 描述的笔误已被修掉）
        for qid in F4_FIXED_QIDS:
            self.assertIn(qid, CLEARED_DOUBT_QIDS)
        # 除这 18 题外无其它题被清 doubt；2026-12-20 清理又删掉 179 道带疑点的资料分析题
        self.assertEqual(self.con.execute(
            "SELECT COUNT(*) FROM questions WHERE IFNULL(doubt,'')<>''").fetchone()[0], 1380)

    def test_f4_guarded_text_fixes(self):
        checks = {
            "52117": (["45.4184亿元、58.9189亿元"], ["亿吨"]),
            "4651813": (["526亿美元"], ["526亿元"]),
            "2633391": (["下反对关系，必有一真"], []),
            "2052028": (["足球队队员到运动员是对足球队队员这个概念外延的扩大"], []),
            "2188220": (["投资人依然对债权人（债务）负有清偿责任"], ["债权人依然对债务负有责任"]),
            "18643854": (["2022年第一季度的全国保险赔付金额"], ["2024年"]),
            "5832483": (["3月217.4亿千瓦时"], ["217.7"]),
            "2047660": (["现期量为2012年农作物的产量", "增长率11.5%"],
                        ["现期量为2013年农作物的产量", "增长量11.5%"]),
        }
        for qid, (need, forbid) in checks.items():
            row = self.con.execute("SELECT analysis FROM questions WHERE qid=?", (qid,)).fetchone()
            if row is None:
                self.assertIn(qid, PURGED_QIDS)
                continue
            ana = row[0]
            for x in need:
                self.assertIn(x, ana, qid)
            for x in forbid:
                self.assertNotIn(x, ana, "%s 仍残留 %r" % (qid, x))
        # 护栏：公式图引用/标签完整（<img> 数 == flag="tex" 数，尖括号配对没被改坏）
        for qid in F4_FIXED_QIDS:
            row = self.con.execute("SELECT analysis FROM questions WHERE qid=?", (qid,)).fetchone()
            if row is None:
                self.assertIn(qid, PURGED_QIDS)
                continue
            ana = row[0]
            self.assertEqual(ana.count("<img"), ana.count('flag="tex"'), qid)
            self.assertEqual(ana.count("<"), ana.count(">"), qid)

    def test_same_type_2033342_55500(self):
        r = self.con.execute(
            "SELECT reasoning,fastest,pitfalls,doubt FROM questions WHERE qid='2033342'").fetchone()
        for v in (r["reasoning"], r["fastest"]):
            self.assertNotIn("58500", v)
            self.assertIn("55500＞55233", v)
        self.assertNotIn("55500", r["pitfalls"])   # pitfalls 本就没有这个数字，未动
        self.assertEqual(r["doubt"], "")


class ApplyIdempotentTest(unittest.TestCase):
    """apply_qbank_fixes.apply_fixes 的幂等/冲突分支（内存库）。"""

    def setUp(self):
        self.m = _load_apply_module()
        self.con = sqlite3.connect(":memory:")
        self.con.execute("CREATE TABLE questions(qid TEXT PRIMARY KEY, analysis TEXT, material TEXT, doubt TEXT)")
        self.con.execute("INSERT INTO questions VALUES('q1','旧解析','旧材料','旧疑点')")
        self.con.commit()
        self.fixes = [{"qid": "q1", "fields": {"analysis": "新解析", "material": ""},
                       "old": {"analysis": "旧解析", "material": "旧材料"},
                       "category": "doubt", "class": "已修正·解析", "reason": "r", "source": []}]

    def tearDown(self):
        self.con.close()

    def test_dry_writes_nothing(self):
        st = self.m.apply_fixes(self.con, self.fixes, dry=True)
        self.assertEqual(st["apply"], 2)
        self.assertEqual(st["written"], 0)
        self.assertEqual(self.con.execute("SELECT analysis FROM questions").fetchone()[0], "旧解析")

    def test_apply_twice(self):
        st1 = self.m.apply_fixes(self.con, self.fixes, dry=False)
        self.assertEqual((st1["apply"], st1["written"], st1["done"]), (2, 2, 0))
        self.assertEqual(self.con.execute("SELECT analysis,material FROM questions").fetchone(),
                         ("新解析", ""))
        st2 = self.m.apply_fixes(self.con, self.fixes, dry=False)
        self.assertEqual((st2["apply"], st2["written"], st2["done"]), (0, 0, 2))

    def test_conflict_is_not_overwritten(self):
        self.con.execute("UPDATE questions SET analysis='别人改过' WHERE qid='q1'")
        self.con.commit()
        st = self.m.apply_fixes(self.con, self.fixes, dry=False)
        self.assertEqual(st["conflict"], 1)
        self.assertEqual(st["conflicts"], [("q1", "analysis")])
        self.assertEqual(self.con.execute("SELECT analysis FROM questions").fetchone()[0], "别人改过")

    def test_missing_row_and_missing_json(self):
        fixes = [{"qid": "nope", "fields": {"analysis": "x"}, "old": {"analysis": "y"},
                  "category": "", "class": "", "reason": "", "source": []}]
        self.assertEqual(self.m.apply_fixes(self.con, fixes, dry=True)["missing_row"], 1)
        self.assertEqual(self.m.load_fixes(str(ROOT / "不存在的补丁.json"))["fixes"], [])

    def test_protected_field_rejected(self):
        payloads = [
            {"fixes": [{"qid": "q1", "fields": {"ai_json": "{}"}, "old": {"ai_json": ""}}]},
            {"fixes": [{"qid": "q1", "fields": {"ai_model": "x"}, "old": {"ai_model": ""}}]},
            {"fixes": [{"qid": "q1", "fields": {"source": "原始库"}, "old": {"source": ""}}]},
            # doubt 只允许「原文 → 空串」清空：改成别的文案 / old 为空 都非法
            {"fixes": [{"qid": "q1", "fields": {"doubt": "新疑点"}, "old": {"doubt": "旧疑点"}}]},
            {"fixes": [{"qid": "q1", "fields": {"doubt": ""}, "old": {"doubt": ""}}]},
        ]
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "bad.json")
            for payload in payloads:
                with open(p, "w", encoding="utf-8") as f:
                    json.dump(payload, f, ensure_ascii=False)
                with self.assertRaises(ValueError):
                    self.m.load_fixes(p)

    def test_doubt_clearing_is_allowed_and_idempotent(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "doubt.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"fixes": [{"qid": "q1", "fields": {"doubt": ""},
                                      "old": {"doubt": "旧疑点"}}]}, f, ensure_ascii=False)
            fixes = self.m.load_fixes(p)["fixes"]
        st = self.m.apply_fixes(self.con, fixes, dry=False)
        self.assertEqual((st["apply"], st["written"]), (1, 1))
        self.assertEqual(self.con.execute("SELECT doubt FROM questions WHERE qid='q1'").fetchone()[0], "")
        st2 = self.m.apply_fixes(self.con, fixes, dry=False)
        self.assertEqual((st2["apply"], st2["written"], st2["done"]), (0, 0, 1))


class ServerHookTest(unittest.TestCase):
    """server.py 的 ensure_qbank_fixes 启动自愈钩子：存在、被调用、缺文件不报错、只回写 old→new。"""

    @classmethod
    def setUpClass(cls):
        src = SERVER_PY.read_text(encoding="utf-8")
        tree = ast.parse(src)
        cls.src = src
        cls.fn = None
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name == "ensure_qbank_fixes":
                cls.fn = node
        cls.main = None
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name == "main":
                cls.main = node

    def test_defined_and_called_in_main(self):
        self.assertIsNotNone(self.fn, "server.py 缺 ensure_qbank_fixes")
        self.assertIsNotNone(self.main)
        calls = [n for n in ast.walk(self.main)
                 if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                 and n.func.id == "ensure_qbank_fixes"]
        self.assertEqual(len(calls), 1)
        # 在 ensure_ai_analysis 之后调用（同一处启动自愈段）
        ai_lines = [n.lineno for n in ast.walk(self.main)
                    if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                    and n.func.id == "ensure_ai_analysis"]
        self.assertTrue(ai_lines and ai_lines[0] < calls[0].lineno)
        self.assertIn("FIX_PATCH = os.path.join(HERE, \"qbank-data\", \"qbank-fixes-20261215.json\")", self.src)

    def _namespace(self, db_path, patch_path):
        """只抽出 FIX_FIELDS/FIX_PATCH/ensure_qbank_fixes，不执行 server 其它代码。"""
        nodes = []
        for node in ast.parse(self.src).body:
            if isinstance(node, ast.Assign):
                names = {t.id for t in node.targets if isinstance(t, ast.Name)}
                if names & {"FIX_PATCH", "FIX_FIELDS"}:
                    nodes.append(node)
            elif isinstance(node, ast.FunctionDef) and node.name == "ensure_qbank_fixes":
                nodes.append(node)
        mod = ast.Module(body=nodes, type_ignores=[])
        ast.fix_missing_locations(mod)
        ns = {"os": os, "json": json, "sqlite3": sqlite3,
              "DB_PATH": str(db_path), "HERE": str(pathlib.Path(patch_path).parent.parent)}
        exec(compile(mod, str(SERVER_PY), "exec"), ns)
        return ns["ensure_qbank_fixes"]

    def test_hook_missing_files_is_noop(self):
        with tempfile.TemporaryDirectory() as td:
            fn = self._namespace(os.path.join(td, "nope.db"), os.path.join(td, "nope.json"))
            self.assertIsNone(fn())

    def test_hook_applies_once_and_respects_old(self):
        with tempfile.TemporaryDirectory() as td:
            dbp = os.path.join(td, "q.db")
            con = sqlite3.connect(dbp)
            con.execute("CREATE TABLE questions(qid TEXT PRIMARY KEY, material TEXT, ai_json TEXT)")
            con.execute("INSERT INTO questions VALUES('q1','旧材料','{}')")
            con.execute("INSERT INTO questions VALUES('q2','别人改过','{}')")
            con.commit()
            con.close()
            data_dir = os.path.join(td, "qbank-data")
            os.makedirs(data_dir)
            patch = os.path.join(data_dir, "qbank-fixes-20261215.json")
            with open(patch, "w", encoding="utf-8") as f:
                json.dump({"fixes": [
                    {"qid": "q1", "fields": {"material": ""}, "old": {"material": "旧材料"}},
                    {"qid": "q2", "fields": {"material": ""}, "old": {"material": "旧材料"}},
                    {"qid": "q3", "fields": {"ai_json": "should-skip"}, "old": {"ai_json": "{}"}},
                ]}, f, ensure_ascii=False)
            fn = self._namespace(dbp, patch)
            with contextlib.redirect_stdout(io.StringIO()):   # 屏蔽钩子的自愈日志
                fn()
            con = sqlite3.connect(dbp)
            got = dict(con.execute("SELECT qid,material FROM questions"))
            self.assertEqual(got, {"q1": "", "q2": "别人改过"})
            self.assertEqual(con.execute("SELECT ai_json FROM questions WHERE qid='q1'").fetchone()[0], "{}")
            con.close()
            with contextlib.redirect_stdout(io.StringIO()):
                fn()   # 第二次：q1 已是目标值，不再写入（幂等）
            con = sqlite3.connect(dbp)
            self.assertEqual(dict(con.execute("SELECT qid,material FROM questions")),
                             {"q1": "", "q2": "别人改过"})
            con.close()

    def test_hook_clears_doubt_with_old_guard(self):
        """启动自愈钩子：doubt 只在现值 == old 原文时清空；已清/别人改过都不动。"""
        self.assertIn("\"doubt\"", self.src.split("FIX_FIELDS = (")[1].split(")")[0])
        with tempfile.TemporaryDirectory() as td:
            dbp = os.path.join(td, "q.db")
            con = sqlite3.connect(dbp)
            con.execute("CREATE TABLE questions(qid TEXT PRIMARY KEY, doubt TEXT, ai_json TEXT)")
            con.execute("INSERT INTO questions VALUES('q1','旧疑点','{}')")
            con.execute("INSERT INTO questions VALUES('q2','别人改过的疑点','{}')")
            con.execute("INSERT INTO questions VALUES('q3','','{}')")
            con.commit()
            con.close()
            data_dir = os.path.join(td, "qbank-data")
            os.makedirs(data_dir)
            patch = os.path.join(data_dir, "qbank-fixes-20261215.json")
            with open(patch, "w", encoding="utf-8") as f:
                json.dump({"fixes": [
                    {"qid": "q1", "fields": {"doubt": ""}, "old": {"doubt": "旧疑点"}},
                    {"qid": "q2", "fields": {"doubt": ""}, "old": {"doubt": "旧疑点"}},
                    {"qid": "q3", "fields": {"doubt": ""}, "old": {"doubt": "旧疑点"}},
                ]}, f, ensure_ascii=False)
            fn = self._namespace(dbp, patch)
            with contextlib.redirect_stdout(io.StringIO()):
                fn()
            con = sqlite3.connect(dbp)
            got = dict(con.execute("SELECT qid,doubt FROM questions"))
            con.close()
            self.assertEqual(got, {"q1": "", "q2": "别人改过的疑点", "q3": ""})


def _read_csv(path):
    with io.open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


@unittest.skipUnless(DB_PATH.exists() and CSV_1577.exists(), "交付 CSV 不存在，跳过 CSV 校验")
class CsvDeliverableTest(unittest.TestCase):
    """复核 CSV：仍按复核时的 1577 行留档（= 库内 doubt<>'' 的 1559 + 已摘除疑点的 18 题）。"""

    @classmethod
    def setUpClass(cls):
        cls.con = _readonly()
        cls.rows = _read_csv(CSV_1577)
        cls.fixes = json.loads(FIX_JSON.read_text(encoding="utf-8"))["fixes"]

    @classmethod
    def tearDownClass(cls):
        cls.con.close()

    def test_cols_and_count(self):
        self.assertEqual(len(self.rows), 1577)
        self.assertEqual(list(self.rows[0].keys()),
                         ["qid", "id", "module", "category", "paper", "answer", "doubt_class",
                          "verdict", "data_changed", "evidence", "source_url"])

    def test_qid_set_matches_db(self):
        csv_qids = [r["qid"] for r in self.rows]
        self.assertEqual(len(csv_qids), len(set(csv_qids)))
        db_qids = {str(r[0]) for r in self.con.execute(
            "SELECT qid FROM questions WHERE IFNULL(doubt,'')<>''")}
        # CSV 仍按复核时 1577 行留档；2026-12-20 资料分析清理删掉其中 182 题
        # （179 道 doubt<>'' + 3 道已清空 doubt 的旧修复题），库内 doubt<>'' 剩 1380。
        self.assertEqual(len(db_qids), 1380)
        # 从 CSV 中消失但仍可能在库外的：179 道被删的带疑点题 + 18 道旧已清空题
        gone = set(csv_qids) - set(db_qids)
        self.assertEqual(len(gone - set(CLEARED_DOUBT_QIDS)), 179)
        self.assertEqual(set(csv_qids) - (gone - set(CLEARED_DOUBT_QIDS)),
                         db_qids | set(CLEARED_DOUBT_QIDS))
        self.assertFalse(db_qids & set(CLEARED_DOUBT_QIDS))
        # 3 道已清空 doubt 的旧修复题已随清理从库中删除
        all_qids = {str(r[0]) for r in self.con.execute("SELECT qid FROM questions")}
        for qid in PURGED_CLEARED_QIDS:
            self.assertNotIn(qid, all_qids, qid)

    def test_verdict_tally(self):
        got = {}
        for r in self.rows:
            got[r["verdict"]] = got.get(r["verdict"], 0) + 1
        self.assertEqual(got, {
            "无误·公式图承载": 789,
            "无误·解析微瑕（舍入/表述）": 333,
            "无误·文字瑕疵": 242,
            "命题争议·保留官方答案": 190,
            "已修正·解析": 17,
            "已修正·数据": 1,
            "待补录/无法在线核实": 5,
        })

    def test_reclassified_controversy_rows(self):
        """F1 收口：先判争议再判微瑕 → 12 行从无误桶改判为 命题争议·保留官方答案（数据不动）。"""
        by_qid = {r["qid"]: r for r in self.rows}
        for qid in RECLASSIFIED_CONTRO:
            r = by_qid[qid]
            self.assertEqual(r["verdict"], "命题争议·保留官方答案", qid)
            self.assertEqual(r["data_changed"], "0", qid)
            self.assertIn("命题争议", r["evidence"], qid)

    def test_verdict_vocabulary_and_changed_flag(self):
        allowed = {"无误·公式图承载", "无误·解析微瑕（舍入/表述）", "无误·文字瑕疵",
                   "命题争议·保留官方答案", "已修正·数据", "已修正·解析",
                   "待补录/无法在线核实"}
        changed = set()
        for r in self.rows:
            self.assertIn(r["verdict"], allowed, r["qid"])
            self.assertIn(r["data_changed"], ("0", "1"), r["qid"])
            self.assertTrue(r["evidence"].strip(), r["qid"])
            if r["data_changed"] == "1":
                changed.add(r["qid"])
        doubt_fixed = {f["qid"] for f in self.fixes if f["category"] == "doubt"}
        self.assertEqual(changed, doubt_fixed)

    def test_every_row_carries_id_module(self):
        for r in self.rows:
            self.assertTrue(r["id"].isdigit(), r["qid"])
            self.assertTrue(r["module"], r["qid"])

    def test_fixed_detail_csv(self):
        rows = _read_csv(CSV_FIXED)
        self.assertEqual(list(rows[0].keys()),
                         ["qid", "source", "field", "before", "after", "reason", "source_url"])
        self.assertEqual(len(rows), 75)
        self.assertEqual(sum(1 for r in rows if r["field"] == "doubt"), 18)
        self.assertEqual({r["qid"] for r in rows},
                         {f["qid"] for f in self.fixes})
        self.assertEqual({r["source"] for r in rows}, {"疑点", "丢弃", "疑点同型"})
        self.assertEqual(sum(1 for r in rows if r["source"] == "疑点同型"), 2)
        for r in rows:
            self.assertLessEqual(len(r["before"]), 300)
            self.assertLessEqual(len(r["after"]), 300)
            self.assertTrue(r["reason"].strip())

    def test_dropped_csv(self):
        rows = _read_csv(CSV_DROPPED)
        self.assertEqual(len(rows), 18)
        self.assertEqual(list(rows[0].keys()),
                         ["qid", "module", "category", "paper", "问题诊断", "处理动作",
                          "修复后字段摘要", "online_source", "结论"])
        exp = ["19452367", "2188770", "4674891", "2261989", "2343426", "19181445", "5658328",
               "5483966", "17900893", "2295494", "4652299", "4652148", "3018785", "2136892",
               "2263051", "5703788", "2261637", "4651564"]
        self.assertEqual([r["qid"] for r in rows], exp)
        allowed = {"已修复可恢复", "已修复仍建议丢弃", "无问题可恢复", "待补录"}
        for r in rows:
            self.assertIn(r["结论"], allowed, r["qid"])
            self.assertTrue(r["问题诊断"].strip())


if __name__ == "__main__":
    unittest.main()
