# -*- coding: utf-8 -*-
"""复习策略调整（资料分析按组复习 / 范围勾选多选 / 计时 5–60 分钟）回归测试。

约束（沿用仓库既有测试风格）：
  - 绝不 import server.py（import 会触发建库/迁移副作用）：只按 AST 抽取纯函数/常量，
    在干净命名空间里 compile + exec；
  - 不碰 kaogong.db、不写 users.db、不启动服务；
  - zlfx_expand_review_groups 用假 q_all 夹具验证整组带出、范围外不扩、今日已做跳过、
    同组多到期只展开一次、超出 size 不拆组。
"""
import ast
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SERVER_PY = ROOT / "server.py"
APP_JS = ROOT / "static" / "app.js"
STYLE_CSS = ROOT / "static" / "style.css"


def _tree():
    return ast.parse(SERVER_PY.read_text(encoding="utf-8"))


def _func_source(name):
    tree = _tree()
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return ast.get_source_segment(SERVER_PY.read_text(encoding="utf-8"), node)
    raise AssertionError("function not found: " + name)


def _const(name):
    for item in _tree().body:
        if isinstance(item, ast.Assign):
            for target in item.targets:
                if isinstance(target, ast.Name) and target.id == name:
                    return ast.literal_eval(item.value)
    raise AssertionError("constant not found: " + name)


def _load_build_where():
    src = _func_source("build_where")
    ns = {}
    exec(compile(src, str(SERVER_PY), "exec"), ns)
    return ns["build_where"]


def _load_expand():
    src = _func_source("zlfx_expand_review_groups")
    ns = {"ZLFX_MODULE": _const("ZLFX_MODULE"), "ZLFX_GROUP_SIZE": _const("ZLFX_GROUP_SIZE")}
    exec(compile(src, str(SERVER_PY), "exec"), ns)
    return ns


class BuildWhereScopeTest(unittest.TestCase):
    """module / category 支持逗号分隔多选，单值保持旧 SQL 形态。"""

    def test_single_and_multi(self):
        bw = _load_build_where()
        self.assertEqual(bw(None, None, None), ("", []))
        self.assertEqual(bw("资料分析", None, None), (" AND q.module=?", ["资料分析"]))
        cond, args = bw("资料分析,言语理解与表达", None, None)
        self.assertEqual(cond, " AND q.module IN (?,?)")
        self.assertEqual(args, ["资料分析", "言语理解与表达"])
        cond, args = bw(None, "增长,比重", None)
        self.assertEqual(cond, " AND q.category IN (?,?)")
        self.assertEqual(args, ["增长", "比重"])
        # 空段 / 重复值被清掉
        cond, args = bw("资料分析,,资料分析", None, None)
        self.assertEqual(cond, " AND q.module=?")
        self.assertEqual(args, ["资料分析"])
        cond, args = bw("资料分析", "增长,比重", "增长率")
        self.assertEqual(cond, " AND q.module=? AND q.category IN (?,?) AND q.kadian LIKE ?")
        self.assertEqual(args, ["资料分析", "增长", "比重", "%增长率%"])


class ZlfxExpandReviewTest(unittest.TestCase):
    """zlfx_expand_review_groups：命中任一题 → 整组 5 题按组内顺序带出。"""

    TODAY = "2026-12-30"

    def _run(self, due_rows, members_by_ref, size=500, skip=False, scope_ref=None):
        ns = _load_expand()
        calls = []

        def q_all(sql, args=()):
            calls.append((sql, args))
            ref = args[1]
            if scope_ref is not None and ref not in scope_ref:
                return []
            return [dict(m) for m in members_by_ref.get(ref, [])]

        ns["q_all"] = q_all
        ns["today"] = lambda: self.TODAY
        out = ns["zlfx_expand_review_groups"]("u1", due_rows, size, " AND q.module=?", ["资料分析"], skip_done_today=skip)
        return out, calls

    @staticmethod
    def _group(ref, n=5, last_review="2026-12-20"):
        return [{"qid": "g%s-%d" % (ref, i), "module": "资料分析", "material_ref": ref,
                 "material": "<p>m</p>", "srs_last_review": last_review} for i in range(n)]

    def test_expands_group_contiguously_and_once(self):
        g1 = self._group("r1")
        g2 = self._group("r2")
        due = [g1[0], g1[1], {"qid": "x1", "module": "判断推理", "material_ref": "", "material": ""}, g2[0]]
        out, _ = self._run(due, {"r1": g1, "r2": g2})
        self.assertEqual([x["qid"] for x in out],
                         ["gr1-0", "gr1-1", "gr1-2", "gr1-3", "gr1-4",
                          "x1", "gr2-0", "gr2-1", "gr2-2", "gr2-3", "gr2-4"])

    def test_partial_group_not_expanded(self):
        members = self._group("r1", 4)   # 范围过滤后只剩 4 题 → 不当作 5 题组
        r = {"qid": "r1-0", "module": "资料分析", "material_ref": "r1", "material": "<p>m</p>"}
        out, _ = self._run([r], {"r1": members})
        self.assertEqual(out, [r])

    def test_skip_done_today_keeps_remaining_group(self):
        g1 = self._group("r1")
        g1[0]["srs_last_review"] = "2026-12-30 09:00:00"
        g1[1]["srs_last_review"] = "2026-12-30"
        r = g1[2]
        out, _ = self._run([r], {"r1": g1}, skip=True)
        self.assertEqual([x["qid"] for x in out], ["gr1-2", "gr1-3", "gr1-4"])

    def test_no_skip_keeps_done_members(self):
        g1 = self._group("r1")
        g1[0]["srs_last_review"] = "2026-12-30"
        out, _ = self._run([g1[0]], {"r1": g1}, skip=False)
        self.assertEqual(len(out), 5)

    def test_size_cap_does_not_split_group(self):
        g1, g2 = self._group("r1"), self._group("r2")
        x = {"qid": "x1", "module": "判断推理", "material_ref": "", "material": ""}
        due = [g1[0], x, g2[0]]
        out, _ = self._run(due, {"r1": g1, "r2": g2}, size=4)
        # size=4 小于一组 5 题：空队列时仍整组带出，之后达到上限即停
        self.assertEqual([x["qid"] for x in out], ["gr1-0", "gr1-1", "gr1-2", "gr1-3", "gr1-4"])


class ContractTest(unittest.TestCase):
    def test_review_and_wrongreview_call_group_expand(self):
        src = SERVER_PY.read_text(encoding="utf-8")
        self.assertIn("def zlfx_expand_review_groups(", src)
        self.assertIn("rows = zlfx_expand_review_groups(uid, rows, size, cond, args, skip_done_today=True)", src)
        self.assertIn("rows = zlfx_expand_review_groups(uid, rows, size, cond, args)", src)

    def test_review_plan_today_is_scoped(self):
        src = SERVER_PY.read_text(encoding="utf-8")
        part = src[src.index("def api_review_plan("):src.index("def api_doubt(")]
        # 今日待复习必须 JOIN 题表并拼范围 cond，且在 wrong_pool 之前复用同一份 cond
        self.assertIn("FROM srs s JOIN qdb.questions q ON q.qid=s.qid", part)
        self.assertIn("IFNULL(date(s.last_review),'')<>?{cond}", part)
        self.assertLess(part.index("FROM srs s JOIN qdb.questions q"), part.index("wrong_pool = q_one"))
        self.assertIn("build_where(p.get(\"module\"), p.get(\"category\"), None)", part)

    def test_frontend_review_setup_checkbox_and_duration(self):
        js = APP_JS.read_text(encoding="utf-8")
        css = STYLE_CSS.read_text(encoding="utf-8")
        self.assertIn("const REVIEW_MINUTES = [5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55, 60];", js)
        start = js.index("function viewReviewSetup()")
        end = js.index("/* 复习设置从 /api/review/plan 回填", start)
        fn = js[start:end]
        for needle in ("review-scope-mode", 'data-scope-mode="module"', 'data-scope-mode="category"',
                       "review-scope-modules", "review-scope-categories", 'type="checkbox"',
                       "review-scope-note", "review-duration"):
            self.assertIn(needle, fn)
        self.assertNotIn("review-module-picker", fn)
        self.assertNotIn("review-category-picker", fn)
        self.assertIn("scopeParams()", fn)
        self.assertIn("Math.min(60, Math.max(5, raw))", fn)
        # 时钟时长在 startSession 兜底夹回 5–60 分钟
        self.assertIn("Math.min(60, Math.max(5, Math.round(+cfg.reviewMinutes || 10))) * 60000", js)
        for needle in (".scope-checks", ".scope-check", ".scope-checks[hidden]", ":has(input:checked)"):
            self.assertIn(needle, css)

    def test_version_and_notes(self):
        html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
        meta = re.search(r'<meta name="kg-app-ver" content="([^"]+)">', html).group(1)
        self.assertEqual(meta, "shixizhi-1.0.0-preview.20261230g")
        self.assertEqual(set(re.findall(r"\?v=([0-9A-Za-z._-]+)", html)), {meta})


if __name__ == "__main__":
    unittest.main()
