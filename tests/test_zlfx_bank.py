# -*- coding: utf-8 -*-
"""四海《资料分析600题》新题库 + 资料分析「同一材料 5 题一组」回归测试。

约束：不 import server.py（import 触发建库副作用）；kaogong.db 只读打开。
"""
import ast
import json
import pathlib
import re
import sqlite3
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SERVER_PY = ROOT / "server.py"
APP_JS = ROOT / "static" / "app.js"
DB_PATH = ROOT / "kaogong.db"
QBANKS = ROOT / "qbank-data" / "qbanks.json"
IMG_ROOT = ROOT / "90-图片"

BANK_ID = "sihai-zlfx-600-2026"
BANK_NAME = "四海公考 · 资料分析600题（2026）"
QID_LO, QID_HI = 91000001, 91000600


def _readonly_db():
    con = sqlite3.connect("file:%s?mode=ro" % DB_PATH, uri=True)
    con.row_factory = sqlite3.Row
    return con


@unittest.skipUnless(DB_PATH.exists(), "kaogong.db 不存在，跳过新题库校验")
class ZlfxBankTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.con = _readonly_db()
        cls.rows = [dict(r) for r in cls.con.execute(
            "SELECT * FROM questions WHERE CAST(qid AS INT) BETWEEN ? AND ? ORDER BY CAST(qid AS INT)",
            (QID_LO, QID_HI))]

    @classmethod
    def tearDownClass(cls):
        cls.con.close()

    def test_600_questions_and_fields(self):
        rows = self.rows
        self.assertEqual(len(rows), 600)
        self.assertEqual([int(r["qid"]) for r in rows], list(range(QID_LO, QID_HI + 1)))
        for q in rows:
            self.assertEqual(q["module"], "资料分析")
            self.assertEqual(q["source"], "导入试卷")
            self.assertEqual(q["qtype"], "single")
            self.assertEqual(q["has_image"], 1)
            self.assertTrue(q["material"] and "<img" in q["material"], q["qid"])
            self.assertTrue(q["stem"].startswith("<p>"), q["qid"])
            self.assertTrue(q["analysis"].strip(), q["qid"])
            self.assertIn(q["answer"], "ABCD", q["qid"])
            self.assertRegex(q["material_ref"], r"^zlfx-\d{2}-[1-4]$")
            opts = json.loads(q["options"])
            self.assertEqual([o["key"] for o in opts], list("ABCD"), q["qid"])
            hits = [o["key"] for o in opts if o.get("is_answer")]
            self.assertEqual(hits, [q["answer"]], q["qid"])
            for o in opts:
                self.assertTrue((o.get("label") or "").strip() or "<img" in (o.get("html") or ""), q["qid"])

    def test_120_groups_of_5_consecutive(self):
        groups = {}
        for i, q in enumerate(self.rows):
            groups.setdefault(q["material_ref"], []).append(q)
        self.assertEqual(len(groups), 120)
        for ref, arr in groups.items():
            self.assertEqual(len(arr), 5, ref)
            # 同组 5 题的 qid 连续；组所属套/资料序号与 ref 一致
            nums = [int(x["qid"]) for x in arr]
            self.assertEqual(nums, list(range(nums[0], nums[0] + 5)), ref)
            m = re.fullmatch(r"zlfx-(\d{2})-([1-4])", ref)
            setno, matidx = int(m.group(1)), int(m.group(2))
            self.assertTrue(all((n - QID_LO) // 20 + 1 == setno for n in nums), ref)
            self.assertTrue(all((n - QID_LO) % 20 // 5 + 1 == matidx for n in nums), ref)
            # 同组 5 题共用同一份材料
            self.assertEqual(len({x["material"] for x in arr}), 1, ref)

    def test_images_exist(self):
        missing = []
        for q in self.rows:
            for u in (q["img_refs"] or "").split(","):
                u = u.strip()
                if not u:
                    continue
                self.assertTrue(u.startswith("/90-图片/"), u)
                if not (ROOT / u.lstrip("/")).exists():
                    missing.append(u)
        self.assertEqual(missing, [])

    def test_qbanks_metadata(self):
        with open(QBANKS, encoding="utf-8") as f:
            d = json.load(f)
        bank = next((b for b in d["banks"] if b["id"] == BANK_ID), None)
        self.assertIsNotNone(bank)
        self.assertEqual(bank["name"], BANK_NAME)
        self.assertEqual(bank["total"], 600)
        self.assertEqual(len(bank["groups"]), 30)
        qids = []
        for g in bank["groups"]:
            self.assertEqual(len(g["items"]), 20, g["key"])
            self.assertEqual([x["no"] for x in g["items"]], list(range(1, 21)))
            qids += [x["qid"] for x in g["items"]]
        self.assertEqual(len(set(qids)), 600)
        self.assertEqual(sorted(int(x) for x in qids), list(range(QID_LO, QID_HI + 1)))
        # 既有逻辑填空题库不受影响
        self.assertIn("sihai-ljtc-600-2026", [b["id"] for b in d["banks"]])


class ZlfxCodeShapeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.src = SERVER_PY.read_text(encoding="utf-8")
        cls.js = APP_JS.read_text(encoding="utf-8")

    def test_group_title_helper(self):
        tree = ast.parse(self.src)
        nodes = [n for n in tree.body
                 if (isinstance(n, ast.Assign) and any(getattr(t, "id", "") in
                     ("_ZLFX_REF_RE", "ZLFX_GROUP_SIZE", "ZLFX_BANK_ID", "ZLFX_MODULE") for t in n.targets))
                 or (isinstance(n, ast.FunctionDef) and n.name in ("_zlfx_group_title", "_is_zlfx_scope"))]
        ns = {"re": re}
        exec(compile(ast.Module(body=nodes, type_ignores=[]), str(SERVER_PY), "exec"), ns)
        self.assertEqual(ns["_zlfx_group_title"]("zlfx-01-1"), "练习题01套 · 资料一")
        self.assertEqual(ns["_zlfx_group_title"]("zlfx-30-4"), "练习题30套 · 资料四")
        self.assertEqual(ns["_zlfx_group_title"]("180724 2014年"), "")
        self.assertTrue(ns["_is_zlfx_scope"]("资料分析", ""))
        self.assertTrue(ns["_is_zlfx_scope"]("", "sihai-zlfx-600-2026"))
        self.assertFalse(ns["_is_zlfx_scope"]("言语理解与表达", "sihai-ljtc-600-2026"))

    def test_material_pool_only_five_groups(self):
        # 材料练习列表与材料模式抽题都必须限定 5 题组
        mats = self.src[self.src.index('if path == "/api/materials":'):]
        mats = mats[:mats.index('if path == "/api/doubts":')]
        self.assertIn("HAVING COUNT(*)=?) g", mats)
        self.assertIn('"title": _zlfx_group_title(r["ref"])', mats)
        nxt = self.src[self.src.index('elif mode == "material":'):]
        nxt = nxt[:nxt.index('elif mode == "fav":')]
        self.assertIn("GROUP BY material_ref HAVING COUNT(*)=?)", nxt)

    def test_practice_and_exam_use_group_picker(self):
        self.assertIn("def zlfx_pick_group_rows(", self.src)
        self.assertIn("rows = zlfx_pick_group_rows(", self.src)
        idx = self.src.index("def exam_compose(")
        body = self.src[idx:self.src.index("def paper_learned_counts(", idx)]
        self.assertIn("zlfx_pick_group_rows(", body)
        self.assertIn("cond=\" AND q.module='%s'\" % mod.replace", body)

    def test_frontend_material_filters_and_group_size(self):
        self.assertIn("MATROWS", self.js)
        self.assertIn("data-mfilter", self.js)
        self.assertIn("mat-more", self.js)
        self.assertIn("startMat(i) { startSession({ mode: 'material', ref: MATREFS[i], size: 5 }); }", self.js)
        self.assertIn("if (zlfxScope) size = Math.max(5, Math.ceil(size / 5) * 5);", self.js)
        self.assertIn("/api/materials?size=2000", self.js)


if __name__ == "__main__":
    unittest.main()
