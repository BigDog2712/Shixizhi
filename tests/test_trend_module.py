# -*- coding: utf-8 -*-
"""「各模块正确率趋势」（/api/stats/module-trend + 总览折线卡）回归测试。

约束（沿用仓库既有测试风格）：
  - 绝不 import server.py（import 会触发建库/迁移副作用）：常量、路由分支、SQL 一律按 AST 抽取后
    在干净命名空间里 compile + exec；
  - 不碰 kaogong.db、不写 users.db、不启动服务（data/ 目录跑完必须仍然为空）；
  - 统计口径用内存 sqlite 夹具验证（首答去重 / 窗口外首答 / 首答=全局最早有效作答 / 窗口首日边界 /
    exam 不去重且按 answered_at 归日 / exam 空 choice 空 answer / review 组 / dropped / 未判分 /
    模块 TRIM / 未知·空·缺题模块进 excluded / 全 0% 有效 / 无数据 n=0 / 六模块顺序 / 新账号 / days 钳制 /
    坏 token / n=Σcounts、c=Σhits、hits<=counts）；
  - 前端纯函数（唯一舍入 trendPct / 分桶加权 / 校验 / 文案 / 固定 Y 轴几何 / 孤立点）用 node 直接跑
    （没有 node 时 skip 该组）。
"""
import ast
import datetime
import json
import pathlib
import re
import shutil
import sqlite3
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SERVER_PY = ROOT / "server.py"
APP_JS = ROOT / "static" / "app.js"
APP_CSS = ROOT / "static" / "style.css"
INDEX_HTML = ROOT / "static" / "index.html"
CHANGELOG_MD = ROOT / "CHANGELOG.md"

EXPECTED_VER = "shixizhi-1.0.0-preview.20261217c"
TREND_MODULES = ("判断推理", "言语理解与表达", "数量关系", "资料分析", "常识判断", "政治理论")
ROUTE = "/api/stats/module-trend"
TODAY = "2026-12-17"
DATES = [(datetime.date(2026, 12, 17) - datetime.timedelta(days=29 - i)).isoformat() for i in range(30)]


# --------------------------------------------------------------------------- AST 工具
def _tree():
    return ast.parse(SERVER_PY.read_text(encoding="utf-8"))


def _module_constant(name):
    for item in _tree().body:
        if isinstance(item, ast.Assign):
            for target in item.targets:
                if isinstance(target, ast.Name) and target.id == name:
                    return ast.literal_eval(item.value)
    raise AssertionError("%s 未定义" % name)


def _allowlist():
    tree = _tree()
    node = next(item for item in tree.body if isinstance(item, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == "VIEWAS_READ_ALLOW" for t in item.targets))
    return frozenset(ast.literal_eval(node.value.args[0]))


def _api_func():
    tree = _tree()
    handler = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Handler")
    return next(n for n in handler.body if isinstance(n, ast.FunctionDef) and n.name == "api")


def _path_if(api, value):
    """api() 顶层语句里 path == "<value>" 的那个 If（必须是顶层：不能藏在别的大分支里）。"""
    for stmt in api.body:
        if isinstance(stmt, ast.If) and isinstance(stmt.test, ast.Compare) \
                and isinstance(stmt.test.left, ast.Name) and stmt.test.left.id == "path" \
                and any(isinstance(v, ast.Constant) and v.value == value for v in stmt.test.comparators):
            return stmt
    return None


def _str_eval(node):
    """只认字符串常量与字符串 + 拼接（APP_RELEASE_NOTES 是逐行拼接的）。"""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _str_eval(node.left) + _str_eval(node.right)
    raise AssertionError("不支持的字符串表达式：%s" % ast.dump(node))


def _release_notes():
    for item in _tree().body:
        if isinstance(item, ast.Assign):
            for target in item.targets:
                if isinstance(target, ast.Name) and target.id == "APP_RELEASE_NOTES":
                    return _str_eval(item.value)
    raise AssertionError("APP_RELEASE_NOTES 未定义")


# --------------------------------------------------------------------------- a) 静态契约
class TrendStaticContractTest(unittest.TestCase):
    """端点存在且是独立分支、代看白名单、模块常量顺序、版本号三处一致、公告文案、卡片骨架与文案。"""

    def test_route_is_standalone_branch(self):
        api = _api_func()
        route = _path_if(api, ROUTE)
        self.assertIsNotNone(route, "api() 顶层没有 /api/stats/module-trend 分支")
        stats = _path_if(api, "/api/stats")
        self.assertIsNotNone(stats)
        inside = {id(n) for n in ast.walk(stats)}
        self.assertNotIn(id(route), inside, "趋势接口不能塞进 /api/stats 大分支")
        self.assertNotIn(ROUTE, ast.dump(stats), "/api/stats 分支里不该出现趋势接口路径")
        dumped = ast.dump(route)
        self.assertIn("id='need_uid'", dumped)
        self.assertIn("id='today'", dumped)
        self.assertNotIn("date('now')", dumped)
        self.assertNotIn('date("now")', dumped)

    def test_route_uses_shared_module_constant(self):
        api = _api_func()
        route = _path_if(api, ROUTE)
        names = {n.id for n in ast.walk(route) if isinstance(n, ast.Name)}
        self.assertIn("TREND_MODULES", names, "响应必须按 TREND_MODULES 顺序组装六项")

    def test_viewas_allowlist_contains_route(self):
        self.assertIn(ROUTE, _allowlist())

    def test_trend_modules_constant_and_order(self):
        got = _module_constant("TREND_MODULES")
        self.assertEqual(got, TREND_MODULES)
        self.assertEqual(len(got), 6)

    def test_release_notes_describe_accuracy_trend(self):
        notes = _release_notes()
        lines = [ln for ln in notes.split("\n") if ln.strip()]
        self.assertTrue(lines[0].startswith("新增："), "首行应是「新增：…」")
        self.assertIn("正确率趋势", lines[0])
        self.assertIn("30 天", lines[0])
        self.assertIn("一周", lines[0])
        self.assertIn("首答", lines[0])
        self.assertEqual(lines[-1], "刷新页面即可生效。")
        self.assertEqual(len(lines), 2, "本次只有新增，不写优化/修复两行")
        self.assertNotIn("server.py", notes)
        self.assertNotIn("app.js", notes)
        self.assertNotIn("做题量", notes, "公告是用户可感知文案，不能留旧口径")
        # 公告与 CHANGELOG 首段一致
        changelog = CHANGELOG_MD.read_text(encoding="utf-8")
        self.assertIn(notes.strip(), changelog, "CHANGELOG 必须收录与 APP_RELEASE_NOTES 一致的公告原文")

    def test_versions_aligned(self):
        html = INDEX_HTML.read_text(encoding="utf-8")
        js = APP_JS.read_text(encoding="utf-8")
        meta = re.search(r'<meta name="kg-app-ver" content="([^"]+)">', html).group(1)
        self.assertEqual(meta, EXPECTED_VER)
        self.assertEqual(set(re.findall(r"\?v=([0-9A-Za-z._-]+)", html)), {meta})
        self.assertEqual(html.count("?v="), 3)
        self.assertIn("const APP_VER = '%s';" % meta, js)

    def test_dashboard_wires_trend_card(self):
        js = APP_JS.read_text(encoding="utf-8")
        self.assertIn("const TREND_API = '/api/stats/module-trend?days=30';", js)
        self.assertIn("const TREND_GRAN_KEY = 'kg_trend_gran';", js)
        self.assertIn("const trendRequest = API(TREND_API).then(data => ({ data }), error => ({ error }));", js)
        self.assertIn("bindTrendCard(app.querySelector('#folio-trend'), trendRequest);", js)
        totals_at = js.index('id="folio-totals-title"')
        trend_at = js.index('id="folio-trend"')
        workgrid_end = js.index("      </div>\n      ${encHtml(enc.items)}")
        self.assertLess(totals_at, trend_at)
        self.assertLess(trend_at, workgrid_end)
        # 骨架与文案全部换成正确率版
        for part in ('<div class="viz-canvas"></div>',
                     'id="viz-gran"',
                     'id="viz-trend-live"',
                     'id="viz-trend-table"',
                     '<div class="viz-tip" aria-hidden="true" hidden></div>',
                     '>各模块正确率趋势</h2>',
                     '<span class="viz-range">近 30 天 · 单位：%</span>',
                     '<p class="viz-empty is-loading">正在统计各模块正确率…</p>',
                     'aria-label="图例（近 30 天整体正确率）"',
                     '暂时无法加载正确率趋势。',
                     '正在重新加载正确率趋势。',
                     '近 30 天还没有作答记录'):
            self.assertIn(part, js)
        # 旧「做题量」口径在趋势卡范围内必须清干净
        self.assertNotIn("各模块做题量趋势", js)
        self.assertNotIn("单位：题", js)
        self.assertNotIn("做题量", js)
        self.assertNotIn("trendNiceStep", js)
        self.assertNotIn("maxV", js)
        self.assertNotIn("各模块均为 0 题", js)
        self.assertIn("const emptyAll = S.mods.every(x => x.n === 0)", js)

    def test_css_contract(self):
        css = APP_CSS.read_text(encoding="utf-8")
        self.assertIn(".viz-tip{position:absolute;z-index:5;pointer-events:none;min-width:208px;", css)
        self.assertIn("grid-template-columns:6px minmax(0,1fr) 2.9333rem 2.8rem", css)
        self.assertIn(".viz-tip-row em{font-style:normal;color:var(--ink-3);font-weight:500;font-size:.7333rem;"
                      "font-variant-numeric:tabular-nums;text-align:right}", css)
        self.assertNotIn("padding-inline-start:12px", css, "主值列宽已承担间距，必须去掉旧 padding")
        self.assertIn(".viz-tip-row.is-null b{color:var(--ink-3);font-weight:500}", css)
        self.assertIn(".viz-legend li.is-null{opacity:.55}", css)
        self.assertIn(".viz-legend li.is-null strong{color:var(--ink-3);font-weight:500}", css)
        self.assertIn(".folio-trend :is(.viz-empty,.folio-chart-message,.viz-retry){text-shadow:none}", css)
        self.assertIn(".viz-empty.is-loading{color:var(--ink-3)", css)
        self.assertIn(".viz-plot > .viz-empty{position:absolute;inset:0 0 26px", css)
        # 原规则不动：色 token 亮/暗两套、线/点/网格/竖线/分段尺寸
        for keep in ("--viz-cat-1:oklch(65.4% .112 253)", "--viz-cat-6:oklch(46.3% .132 28)",
                     "--viz-cat-1:oklch(76.6% .112 253)", ".viz-line{fill:none;stroke:var(--c);stroke-width:2;",
                     ".viz-dot{fill:var(--c);stroke:var(--surface);stroke-width:1.5}",
                     ".viz-cross{stroke:var(--viz-cross);stroke-width:1;stroke-dasharray:3 3}",
                     ".seg-sm .seg-btn{display:inline-flex"):
            self.assertIn(keep, css)


# --------------------------------------------------------------------------- b) 接口口径
SCHEMA_SQL = """
CREATE TABLE practice_groups(gid TEXT PRIMARY KEY, uid TEXT, mode TEXT, started TEXT);
CREATE TABLE practice_items(gid TEXT, qid TEXT, choice TEXT, answer TEXT,
                            graded_at TEXT, answered_at TEXT, dropped INTEGER DEFAULT 0);
ATTACH DATABASE ':memory:' AS qdb;
CREATE TABLE qdb.questions(qid TEXT PRIMARY KEY, module TEXT);
INSERT INTO qdb.questions VALUES
    ('qA', '判断推理'), ('qA2', '判断推理'), ('qB', '判断推理'), ('qM', ' 判断推理 '),
    ('qK', '判断推理'), ('qL', '判断推理'), ('qT', '判断推理'), ('qMn', '判断推理'),
    ('qC', '言语理解与表达'), ('qD', '言语理解与表达'), ('qE', '言语理解与表达'),
    ('qEc', '言语理解与表达'), ('qEd', '言语理解与表达'), ('qF', '言语理解与表达'),
    ('qN1', '数量关系'), ('qN2', '数量关系'), ('qS1', '常识判断'),
    ('qH', ''), ('qI', '其他模块'), ('qJ', '   '), ('qP1', '政治理论');
-- qG 不入库：题库缺题的行必须仍能被 excluded 数到（LEFT JOIN，不是 INNER JOIN）
INSERT INTO practice_groups VALUES
    ('g1', 'u1', 'practice', '2026-11-09T08:00:00'),
    ('g2', 'u1', 'exam',     '2026-12-01T09:00:00'),
    ('g3', 'u1', 'practice', '2026-12-05T09:00:00'),
    ('g4', 'u1', 'review',   '2026-12-10T09:00:00'),
    ('g6', 'u2', 'practice', '2026-12-01T09:00:00'),
    ('g7', 'u1', NULL,       '2026-12-11T09:00:00');
INSERT INTO practice_items VALUES
    -- ① 窗口外首答 + 窗口内重做：只认窗口外那次，窗口内重做不得算首答（也不计入窗口）
    ('g1', 'qA',  'B', 'B', '2026-11-10T10:00:00', NULL, 0),
    ('g1', 'qA',  'A', 'B', '2026-12-10T10:00:00', NULL, 0),
    -- ② 首答 = 全局最早「有效」作答：11-10 那次没选选项不进候选，12-05 才是首答
    ('g1', 'qA2', '',  'B', '2026-11-10T10:05:00', NULL, 0),
    ('g1', 'qA2', 'B', 'B', '2026-12-05T10:05:00', NULL, 0),
    -- ③ 模块名两端带空格 → TRIM 后归判断推理；11-18 23:59 是窗口首日边界
    ('g1', 'qM',  'A', 'A', '2026-11-18T23:59:00', NULL, 0),
    -- ④ 首答在窗口前 1 天（11-17）→ 整题不计入窗口
    ('g1', 'qB',  'A', 'A', '2026-11-17T23:59:00', NULL, 0),
    -- ⑤ 同题同 graded_at → gid 破平（g1 < g3），只认 g1 那次（对）
    ('g1', 'qT',  'A', 'A', '2026-12-08T10:00:00', NULL, 0),
    ('g3', 'qT',  'B', 'A', '2026-12-08T10:00:00', NULL, 0),
    -- ⑥ mode 为 NULL 的组按非模考处理（IFNULL 包住，否则 NOT IN 的三值逻辑会整行丢）
    ('g7', 'qMn', 'A', 'B', '2026-12-12T09:00:00', NULL, 0),
    -- ⑦ dropped=1 / 未判分 → 都不进候选
    ('g1', 'qK',  'A', 'A', '2026-12-04T09:00:00', NULL, 1),
    ('g1', 'qL',  'A', 'A', NULL,                   NULL, 0),
    -- ⑧ 模考：choice / answer 空白（含纯空格）→ 不计；其余全计
    ('g2', 'qC',  '',    'A', '2026-12-01T10:00:00', '2026-12-01T09:50:00', 0),
    ('g2', 'qEc', '   ', 'A', '2026-12-02T10:00:00', NULL, 0),
    ('g2', 'qEd', 'A', '   ', '2026-12-02T10:05:00', NULL, 0),
    -- ⑨ 模考按 answered_at 归日（跨日）；answered_at 空 → 退回 graded_at；错答也计分母
    ('g2', 'qD',  'A', 'A', '2026-12-02T00:10:00', '2026-12-01T23:30:00', 0),
    ('g2', 'qE',  'B', 'A', '2026-12-02T09:00:00', '', 0),
    -- ⑩ 模考同一题再答一次 → 不去重，两次都计
    ('g2', 'qD',  'B', 'A', '2026-12-03T09:00:00', '2026-12-03T08:50:00', 0),
    -- ⑪ 复习组不计
    ('g4', 'qP1', 'A', 'A', '2026-12-10T09:00:00', NULL, 0),
    -- ⑫ 普通练习错答 → 0% 的有效分母
    ('g1', 'qF',  'A', 'B', '2026-12-03T09:00:00', NULL, 0),
    -- ⑬ 缺题 / 空模块 / 六名之外 / 空白模块 → 只进 excluded
    ('g3', 'qG',  'A', 'A', '2026-12-06T09:00:00', NULL, 0),
    ('g3', 'qH',  'A', 'A', '2026-12-06T09:01:00', NULL, 0),
    ('g3', 'qI',  'A', 'A', '2026-12-06T09:02:00', NULL, 0),
    ('g3', 'qJ',  'A', 'A', '2026-12-06T09:03:00', NULL, 0),
    -- ⑭ 数量关系 12-04 两题全错 → n=2 c=0（0% 是有效值，不是无数据）
    ('g1', 'qN1', 'A', 'B', '2026-12-04T09:00:00', NULL, 0),
    ('g1', 'qN2', 'A', 'B', '2026-12-04T09:10:00', NULL, 0),
    -- ⑮ 常识判断：12-01 1/1 + 12-02 0/9 → 3 天桶题数加权 1/10 = 10%（日均会得 50%）
    ('g1', 'qS1', 'A', 'A', '2026-12-01T09:00:00', NULL, 0),
    -- ⑯ 别人的组：不得串到 u1
    ('g6', 'qA',  'A', 'A', '2026-12-17T09:00:00', NULL, 0);
"""


class _Unauthorized(Exception):
    pass


class TrendQuerySemanticsTest(unittest.TestCase):
    """把 api() 里那段分支原样 exec 出来，对着内存 sqlite 夹具跑首答口径。"""

    def setUp(self):
        self.con = sqlite3.connect(":memory:")
        self.con.row_factory = sqlite3.Row
        self.con.executescript(SCHEMA_SQL)
        # 常识判断另外 9 道题（12-02 全错，凑 0/9）
        for i in range(2, 11):
            qid = "qS%d" % i
            self.con.execute("INSERT INTO qdb.questions VALUES(?,?)", (qid, "常识判断"))
            self.con.execute("INSERT INTO practice_items VALUES(?,?,?,?,?,?,?)",
                             ("g1", qid, "B", "A", "2026-12-02T09:%02d:00" % i, None, 0))

    def tearDown(self):
        self.con.close()

    def _int(self, value, default):
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    def run_route(self, token="good", days="30", today=TODAY):
        route = _path_if(_api_func(), ROUTE)
        args = ast.parse("def _f():\n    pass\n").body[0].args
        fn = ast.FunctionDef(name="_route", args=args, body=[route], decorator_list=[])
        module = ast.Module(body=[fn], type_ignores=[])
        ast.fix_missing_locations(module)

        sent = {}

        class FakeSelf:
            def _send(self, status, payload):
                sent["status"] = status
                sent["payload"] = payload
                return status, payload

        def need_uid(tok):
            if tok == "good":
                return "u1"
            if tok == "empty":
                return "u9"
            raise _Unauthorized()

        def q_all(sql, params=()):
            sent["sql"] = sql
            sent["params"] = tuple(params)
            return [dict(r) for r in self.con.execute(sql, params).fetchall()]

        ns = {
            "datetime": datetime,
            "today": lambda: today,
            "_int": self._int,
            "need_uid": need_uid,
            "TREND_MODULES": _module_constant("TREND_MODULES"),
            "q_all": q_all,
            "self": FakeSelf(),
            "path": ROUTE,
            "g": lambda k: {"token": token, "days": days}.get(k),
            "Unauthorized": _Unauthorized,
        }
        exec(compile(module, str(SERVER_PY), "exec"), ns)
        ns["_route"]()
        return sent

    # ---- 契约形状
    def test_window_and_shape(self):
        sent = self.run_route()
        self.assertEqual(sent["status"], 200)
        p = sent["payload"]
        self.assertEqual(set(p.keys()), {"from", "to", "dates", "modules", "excluded"})
        self.assertEqual(p["from"], DATES[0])
        self.assertEqual(p["to"], TODAY)
        self.assertEqual(p["dates"], DATES)
        self.assertEqual([m["m"] for m in p["modules"]], list(TREND_MODULES))
        for m in p["modules"]:
            self.assertEqual(set(m.keys()), {"m", "n", "c", "counts", "hits"}, "不得再返回 total / acc")
            self.assertEqual(len(m["counts"]), 30)
            self.assertEqual(len(m["hits"]), 30)
            for arr in (m["counts"], m["hits"]):
                self.assertTrue(all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in arr))
            self.assertEqual(m["n"], sum(m["counts"]), "n 必须等于 Σcounts")
            self.assertEqual(m["c"], sum(m["hits"]), "c 必须等于 Σhits")
            self.assertTrue(all(h <= n for h, n in zip(m["hits"], m["counts"])), "hits 不能超过 counts")
        self.assertEqual(sent["params"][:2], ("u1", "u1"))
        self.assertEqual(sent["params"][2:], (DATES[0], TODAY))

    def test_sql_is_first_answer_union_with_window_after_cte(self):
        sql = self.run_route()["sql"]
        self.assertIn("ROW_NUMBER() OVER (PARTITION BY it.qid", sql)
        self.assertIn("ORDER BY IFNULL(it.graded_at, gp.started), it.gid", sql)
        self.assertIn("IFNULL(gp.mode, '') NOT IN ('review','exam')", sql)
        self.assertIn("UNION ALL", sql)
        self.assertIn("LEFT JOIN qdb.questions", sql)
        self.assertIn("WHERE date(a.d) BETWEEN ? AND ?", sql)
        self.assertIn("UPPER(TRIM(it.choice)) = UPPER(TRIM(it.answer))", sql)
        self.assertLess(sql.index("ROW_NUMBER()"), sql.index("BETWEEN ? AND ?"),
                        "窗口过滤必须在全局首答 CTE 之外")

    # ---- 口径
    def test_first_answer_dedup_and_window_outside_first(self):
        p = self.run_route()["payload"]
        by = {m["m"]: m for m in p["modules"]}
        jl = by["判断推理"]
        # qA2(12-05 首答对) + qM(11-18 窗口首日) + qT(12-08 gid 破平取对) + qMn(12-12 错)
        # qA 首答在 11-10（窗口外）→ 窗口内 12-10 的重做不得计；qB 首答 11-17（窗口外）；
        # qK dropped=1 / qL 未判分 → 都不算
        self.assertEqual((jl["n"], jl["c"]), (4, 3), jl)
        self.assertEqual(jl["counts"][0], 1, "窗口首日 = dates[0]（11-18 23:59 计入）")
        self.assertEqual(jl["hits"][0], 1)
        self.assertEqual(jl["counts"][DATES.index("2026-12-05")], 1)
        self.assertEqual(jl["hits"][DATES.index("2026-12-05")], 1)
        self.assertEqual(jl["counts"][DATES.index("2026-12-10")], 0, "窗口内重做（首答在窗口外）不计")
        self.assertEqual(jl["counts"][DATES.index("2026-12-08")], 1, "同 graded_at 按 gid 破平只算一次")
        self.assertEqual(jl["hits"][DATES.index("2026-12-08")], 1)
        self.assertEqual(jl["counts"][DATES.index("2026-12-12")], 1, "mode NULL 的组按非模考计入")
        self.assertEqual(jl["hits"][DATES.index("2026-12-12")], 0)
        self.assertEqual(jl["counts"][DATES.index("2026-12-04")], 0, "dropped=1 不计")

    def test_exam_rows_not_deduped_and_dated_by_answered_at(self):
        p = self.run_route()["payload"]
        by = {m["m"]: m for m in p["modules"]}
        yy = by["言语理解与表达"]
        # qD(answered 12-01 跨日 → 归 12-01 且对) + qD 重答(12-03 错) + qE(answered 空 → 归 graded 12-02 错)
        # + qF(普通练习 12-03 错)；qC 空 choice / qEc 纯空格 choice / qEd 空 answer → 均不计
        self.assertEqual((yy["n"], yy["c"]), (4, 1), yy)
        self.assertEqual(yy["counts"][DATES.index("2026-12-01")], 1)
        self.assertEqual(yy["hits"][DATES.index("2026-12-01")], 1)
        self.assertEqual(yy["counts"][DATES.index("2026-12-02")], 1)
        self.assertEqual(yy["hits"][DATES.index("2026-12-02")], 0)
        self.assertEqual(yy["counts"][DATES.index("2026-12-03")], 2, "模考同题再答不去重 + 普通练习各 1")
        self.assertEqual(yy["hits"][DATES.index("2026-12-03")], 0)

    def test_zero_percent_and_no_data_modules(self):
        p = self.run_route()["payload"]
        by = {m["m"]: m for m in p["modules"]}
        sl = by["数量关系"]
        self.assertEqual((sl["n"], sl["c"]), (2, 0), "全错是 0% 有效数据：n>0、c=0")
        self.assertEqual(sl["counts"][DATES.index("2026-12-04")], 2)
        self.assertEqual(sl["hits"][DATES.index("2026-12-04")], 0)
        for name in ("资料分析", "政治理论"):
            self.assertEqual((by[name]["n"], by[name]["c"]), (0, 0), name)
            self.assertEqual(by[name]["counts"], [0] * 30)
            self.assertEqual(by[name]["hits"], [0] * 30)

    def test_module_trim_and_excluded_unknown_missing(self):
        p = self.run_route()["payload"]
        by = {m["m"]: m for m in p["modules"]}
        # qM 的 module 是 ' 判断推理 '，TRIM 后必须落进「判断推理」
        self.assertEqual(by["判断推理"]["counts"][0], 1)
        # qG 缺题（LEFT JOIN 仍留在结果里）+ qH 空模块 + qI 六名之外 + qJ 纯空格 = 4
        self.assertEqual(p["excluded"], 4, "缺题/空模块/六名之外/空白模块都只进 excluded")
        # 六模块 Σn 合计 = 判断 4 + 言语 4 + 数量 2 + 常识 10（excluded 不混进线里）
        self.assertEqual(sum(m["n"] for m in p["modules"]), 4 + 4 + 2 + 10)

    def test_weighted_three_day_bucket_source(self):
        """常识判断 12-01 1/1 + 12-02 0/9：3 天桶是该桶 Σc/Σn = 1/10 = 10%，不是日均 50%。"""
        p = self.run_route()["payload"]
        by = {m["m"]: m for m in p["modules"]}
        cs = by["常识判断"]
        self.assertEqual((cs["n"], cs["c"]), (10, 1))
        self.assertEqual(cs["counts"][DATES.index("2026-12-01")], 1)
        self.assertEqual(cs["hits"][DATES.index("2026-12-01")], 1)
        self.assertEqual(cs["counts"][DATES.index("2026-12-02")], 9)
        self.assertEqual(cs["hits"][DATES.index("2026-12-02")], 0)
        # 3 天桶按 idx 对齐：[idx12..14] = 11-30、12-01、12-02 同一桶
        a, b = DATES.index("2026-12-01") - 1, DATES.index("2026-12-02")
        self.assertEqual((sum(cs["counts"][a:b + 1]), sum(cs["hits"][a:b + 1])), (10, 1))
        self.assertEqual(round(1 * 1000 / 10) / 10, 10.0, "题数加权 10%（日均 50% 是错的）")

    def test_days_clamped_and_defaulted(self):
        p7 = self.run_route(days="3")["payload"]
        self.assertEqual(len(p7["dates"]), 7, "days 下限 7")
        self.assertEqual(p7["from"], "2026-12-11")
        self.assertEqual(p7["to"], TODAY)
        for m in p7["modules"]:
            self.assertEqual(len(m["counts"]), 7)
            self.assertEqual(m["n"], sum(m["counts"]))
        p90 = self.run_route(days="999")["payload"]
        self.assertEqual(len(p90["dates"]), 90, "days 上限 90")
        self.assertEqual(p90["to"], TODAY)
        self.assertEqual(len(self.run_route(days="abc")["payload"]["dates"]), 30)
        self.assertEqual(len(self.run_route(days=None)["payload"]["dates"]), 30)

    def test_new_account_all_zero(self):
        p = self.run_route(token="empty")["payload"]
        self.assertEqual([m["m"] for m in p["modules"]], list(TREND_MODULES))
        for m in p["modules"]:
            self.assertEqual((m["n"], m["c"]), (0, 0))
            self.assertEqual(m["counts"], [0] * 30)
            self.assertEqual(m["hits"], [0] * 30)
        self.assertEqual(p["excluded"], 0)

    def test_bad_token_raises_unauthorized(self):
        with self.assertRaises(_Unauthorized):
            self.run_route(token="bad")


# --------------------------------------------------------------------------- c) 前端纯函数
FUNCS = [
    "isoMD", "trendPct", "trendBuckets", "trendTipTitle", "trendSpokenDate",
    "trendReadGran", "trendSaveGran", "trendValid", "trendMods", "trendCatClass",
    "trendPlaceTip", "trendLegendHtml", "trendTipHtml", "trendLiveText", "trendSummary",
    "trendTableHtml", "trendFrameSvg", "trendDrawSvg",
]


def js_function(src, name):
    """按名字抠出 app.js 里的顶层 function（花括号配对；这些函数体内字符串不含花括号）。"""
    m = re.search(r"\nfunction %s\(" % re.escape(name), src)
    if not m:
        raise AssertionError("app.js 里找不到函数 %s" % name)
    start = m.start() + 1
    i = src.index("{", m.end())
    depth, j = 0, i
    while j < len(src):
        if src[j] == "{":
            depth += 1
        elif src[j] == "}":
            depth -= 1
            if depth == 0:
                break
        j += 1
    return src[start:j + 1]


JS_HARNESS = r"""
const esc = (s) => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const TREND_GRAN_KEY = 'kg_trend_gran';
const TREND_GRAN_NAME = { 1: '1 天', 3: '3 天', 7: '一周' };
const TREND_MOD_NAMES = ['判断推理', '言语理解与表达', '数量关系', '资料分析', '常识判断', '政治理论'];
const TREND_DAYS = 30;
const TREND_PL = 38;
const isInt = v => typeof v === 'number' && Number.isInteger(v);
let _ls = {};
let _lsThrow = false;
const localStorage = {
  getItem: k => { if (_lsThrow) throw new Error('denied'); return Object.prototype.hasOwnProperty.call(_ls, k) ? _ls[k] : null; },
  setItem: (k, v) => { if (_lsThrow) throw new Error('denied'); _ls[k] = String(v); },
};
__FUNCS__

const OUT = {};
const dates = [];
for (let d = 0; d < 30; d++) dates.push(new Date(Date.UTC(2026, 10, 18 + d)).toISOString().slice(0, 10));
OUT.dates = [dates[0], dates[29], dates.length];

// 夹具：0 判断推理 = 每天 1 题，首日错其余对；1 言语 = 前 3 天无作答、其后每天 3 题；
// 2 数量关系 = 只有 idx10 一次 1/2（1 天档里的孤立点）；3 资料分析 = 30 天无数据；
// 4 常识判断 = idx13 1/1 + idx14 0/9（题数加权样本）；5 政治理论 = 每天 0/2（全 0% 有效）
const mk = fn => dates.map((_, i) => fn(i));
const DEFS = [
  [mk(() => 1), mk(i => (i === 0 ? 0 : 1))],
  [mk(i => (i < 3 ? 0 : 3)), mk(i => (i < 3 ? 0 : (i % 3 === 0 ? 2 : 3)))],
  [mk(i => (i === 10 ? 2 : 0)), mk(i => (i === 10 ? 1 : 0))],
  [mk(() => 0), mk(() => 0)],
  [mk(i => (i === 13 ? 1 : (i === 14 ? 9 : 0))), mk(i => (i === 13 ? 1 : 0))],
  [mk(() => 2), mk(() => 0)],
];
const MODS = TREND_MOD_NAMES.map((m, i) => ({
  m, counts: DEFS[i][0], hits: DEFS[i][1],
  n: DEFS[i][0].reduce((a, b) => a + b, 0), c: DEFS[i][1].reduce((a, b) => a + b, 0),
}));
OUT.totals = MODS.map(x => [x.n, x.c]);

// ---- trendPct 唯一舍入入口
const PCT_CASES = [[8, 11], [2, 3], [3, 4], [0, 3], [1, 1], [0, 0], [1, 16], [1, 2000], [1999, 2000],
  [1, 3], [3, 3], [5, 5], [29, 30], [72, 81], [1, 10], [2, 0], [3, -1], [-2, 3], [0, 5]];
OUT.pct = PCT_CASES.map(v => trendPct(v[0], v[1]));

// ---- 分桶
const b1 = trendBuckets(MODS, dates, 1), b3 = trendBuckets(MODS, dates, 3), b7 = trendBuckets(MODS, dates, 7);
OUT.bucketCounts = [b1.length, b3.length, b7.length];
OUT.b7All = b7.map(x => [x.a, x.b, x.days]);
OUT.b1First = { a: b1[0].a, b: b1[0].b, days: b1[0].days, label: b1[0].label, end: b1[0].end };
OUT.b3First = { a: b3[0].a, b: b3[0].b, days: b3[0].days, label: b3[0].label };
OUT.b3Last = { a: b3[9].a, b: b3[9].b, days: b3[9].days, label: b3[9].label };
OUT.b7First = { a: b7[0].a, b: b7[0].b, days: b7[0].days, label: b7[0].label, end: b7[0].end };
OUT.b7Last = { a: b7[4].a, b: b7[4].b, days: b7[4].days, label: b7[4].label, end: b7[4].end };
// 桶值 = {c: Σhits, n: Σcounts} 或 null；null 只由 Σn === 0 判定
OUT.b1_0_vals = b1[0].vals;
OUT.b1_10_shuliang = b1[10].vals[2];
OUT.b1_13 = b1[13].vals;
OUT.b3_4_common = b3[4].vals[4];
OUT.b7_2_common = b7[2].vals[4];
OUT.b3_4_title = trendTipTitle(b3[4], dates);
OUT.nullOnlyWhenZero = [b1, b3, b7].every(bs => bs.every(bk => MODS.every((x, si) => {
  let n = 0; for (let i = bk.a; i <= bk.b; i++) n += x.counts[i];
  const v = bk.vals[si];
  return (v === null) === (n === 0) && (v === null || (v.n === n && typeof v.c === 'number'));
})));
OUT.sumByGran = [b1, b3, b7].map(bs => MODS.map((x, si) => {
  const n = bs.reduce((acc, bk) => acc + (bk.vals[si] ? bk.vals[si].n : 0), 0);
  const c = bs.reduce((acc, bk) => acc + (bk.vals[si] ? bk.vals[si].c : 0), 0);
  return [n, c];
}));

// ---- 空态 / 全 0%
const ZERO = MODS.map(x => ({ m: x.m, n: 0, c: 0, counts: dates.map(() => 0), hits: dates.map(() => 0) }));
OUT.emptyAllFlag = ZERO.every(x => x.n === 0);
OUT.notEmptyAll = MODS.every(x => x.n === 0);
const zB = trendBuckets(ZERO, dates, 1);

// ---- 文案
OUT.legend = trendLegendHtml(MODS);
OUT.legendEmpty = trendLegendHtml(ZERO);
OUT.tip13 = trendTipHtml(b1[13], MODS, dates);
OUT.tipAllNull = trendTipHtml({ a: 29, b: 29, days: 1, vals: MODS.map(() => null) }, MODS, dates);
OUT.liveSingle = trendLiveText(b1[13], MODS, dates);
OUT.liveAgg = trendLiveText(b3[4], MODS, dates);
OUT.liveAllNull = trendLiveText({ a: 29, b: 29, days: 1, vals: MODS.map(() => null) }, MODS, dates);
OUT.liveAllZero = trendLiveText({ a: 29, b: 29, days: 1, vals: MODS.map(() => ({ c: 0, n: 2 })) }, MODS, dates);
OUT.summary = trendSummary(MODS, false);
OUT.summaryEmpty = trendSummary(MODS, true);
OUT.table = trendTableHtml(MODS, dates);
OUT.isoMD = [isoMD('2026-01-03'), isoMD('2026-12-09'), isoMD('2026-12-17')];
OUT.spoken = [trendSpokenDate('2026-12-17'), trendSpokenDate('2026-01-03')];

// ---- 校验（旧 shape 必须被拒）
const GOOD = () => ({
  from: dates[0], to: dates[29], dates: dates.slice(),
  modules: MODS.map(x => ({ m: x.m, n: x.n, c: x.c, counts: x.counts.slice(), hits: x.hits.slice() })),
  excluded: 4,
});
const mut = fn => { const d = GOOD(); fn(d); return trendValid(d); };
OUT.valid = [
  trendValid(GOOD()),                                                   // 0 合法
  trendValid(null),                                                     // 1
  trendValid({ dates: dates.slice(), modules: MODS.map(x => ({ m: x.m, total: x.n, counts: x.counts })) }), // 2 旧做题量形状
  mut(d => { d.modules[0].m = '推理判断'; }),                            // 3 模块名错
  mut(d => { d.modules.reverse(); }),                                   // 4 模块顺序错
  mut(d => { d.dates = d.dates.slice(1); }),                            // 5 日期不足 30
  mut(d => { d.modules[0].hits[0] = 99; }),                             // 6 hits > counts
  mut(d => { d.modules[0].n += 1; }),                                   // 7 n !== Σcounts
  mut(d => { d.modules[0].c += 1; }),                                   // 8 c !== Σhits
  mut(d => { d.modules[0].counts[0] = 1.5; d.modules[0].n = d.modules[0].counts.reduce((a, b) => a + b, 0); }), // 9 非整数
  mut(d => { d.dates[0] = '2026/11/18'; d.from = '2026/11/18'; }),      // 10 日期格式
  mut(d => { d.from = '2026-11-19'; }),                                 // 11 from 与 dates 不一致
  mut(d => { d.modules.pop(); }),                                       // 12 少于 6 个模块
  mut(d => { d.modules[0].counts[1] = null; d.modules[0].n -= 1; }),    // 13 counts 里有 null
  mut(d => { d.modules[0].hits[1] = d.modules[0].counts[1] + 1; }),     // 14 单日 hits > counts
];
const good = GOOD();
const norm = trendMods(good);
OUT.modsShape = norm.map(x => ({ m: x.m, n: x.n, c: x.c, len: x.counts.length, hlen: x.hits.length }));
OUT.modsCopies = norm[0].counts !== good.modules[0].counts && norm[0].hits !== good.modules[0].hits;

// ---- SVG
const info = (r) => {
  if (!r) return null;
  const s = r.svg;
  const count = (re) => (s.match(re) || []).length;
  const byClass = (re, cls) => (s.match(new RegExp(re.source + ' viz-cat-' + cls + '"', 'g')) || []).length;
  const ticks = [...s.matchAll(/<text class="viz-axis" x="([\d.]+)" y="([\d.]+)" text-anchor="end">([\d.]+%)<\/text>/g)];
  const xl = [...s.matchAll(/<text class="viz-axis" x="([\d.]+)" y="([\d.]+)" text-anchor="(start|middle|end)">([^<%]+)<\/text>/g)];
  return {
    empty: r.empty,
    geo: r.geo ? { W: r.geo.W, H: r.geo.H, x0: r.geo.x0, x1: r.geo.x1, y0: r.geo.y0, y1: r.geo.y1,
                   pitch: r.geo.pitch, narrow: r.geo.narrow } : null,
    viewBox: (s.match(/viewBox="([^"]+)"/) || [])[1],
    width: (s.match(/ width="([^"]+)"/) || [])[1],
    height: (s.match(/ height="([^"]+)"/) || [])[1],
    lines: count(/class="viz-line /g),
    dots: count(/class="viz-dot /g),
    r34: count(/r="3\.4"/g),
    r32: count(/r="3\.2"/g),
    r24: count(/r="2\.4"/g),
    grid: count(/class="viz-grid/g),
    base: count(/class="viz-grid is-base"/g),
    ticks: ticks.map(m => [m[1], m[2], m[3]]),
    xlabels: xl.map(m => [m[3], m[4]]),
    axisCount: ticks.length + xl.length,
    dotsBy: [1, 2, 3, 4, 5, 6].map(c => byClass(/class="viz-dot/, c)),
    linesBy: [1, 2, 3, 4, 5, 6].map(c => byClass(/class="viz-line/, c)),
    cross: /class="viz-cross"/.test(s),
    hit: /class="viz-hit"/.test(s),
    bad: /NaN|undefined/.test(s),
    ariaHidden: /aria-hidden="true"/.test(s),
    svg: s,
  };
};
OUT.wide = info(trendDrawSvg(b1, MODS, { W: 1048, summary: 'S' }));
OUT.narrow = info(trendDrawSvg(b1, MODS, { W: 310, summary: 'S' }));
OUT.g3 = info(trendDrawSvg(b3, MODS, { W: 1048, summary: 'S' }));
OUT.g7 = info(trendDrawSvg(b7, MODS, { W: 1048, summary: 'S' }));
OUT.g3n = info(trendDrawSvg(b3, MODS, { W: 310, summary: 'S' }));
OUT.hi10 = info(trendDrawSvg(b1, MODS, { W: 1048, hi: 10, summary: 'S' }));
OUT.hi29 = info(trendDrawSvg(b1, MODS, { W: 1048, hi: 29, summary: 'S' }));
OUT.hi3_4 = info(trendDrawSvg(b3, MODS, { W: 1048, hi: 4, summary: 'S' }));
OUT.emptySvg = info(trendDrawSvg(zB, ZERO, { W: 1048, summary: 'E' }));
OUT.frame = info({ svg: trendFrameSvg(1048), empty: false, geo: null });
OUT.frameNarrow = info({ svg: trendFrameSvg(310), empty: false, geo: null });
OUT.noWidth = trendDrawSvg(b1, MODS, { W: 0 });

// ---- tooltip 定位
const wideRes = trendDrawSvg(b1, MODS, { W: 1048, summary: 'S' });
const narrowRes = trendDrawSvg(b1, MODS, { W: 310, summary: 'S' });
const round3 = p => ({ left: Math.round(p.left * 1000) / 1000, top: Math.round(p.top * 1000) / 1000 });
OUT.place = {
  right: round3(trendPlaceTip(wideRes.geo, 0, 208, 150)),
  flip: round3(trendPlaceTip(wideRes.geo, 29, 208, 150)),
  narrowLast: round3(trendPlaceTip(narrowRes.geo, 29, 208, 120)),
  tallTop: round3(trendPlaceTip(narrowRes.geo, 29, 208, 170)),
  mid: round3(trendPlaceTip(wideRes.geo, 15, 208, 150)),
  midX: wideRes.geo.X(15),
};

// ---- 档位记忆
_ls = {}; const g0 = trendReadGran();
_ls = { kg_trend_gran: '3' }; const g3v = trendReadGran();
_ls = { kg_trend_gran: '7' }; const g7v = trendReadGran();
_ls = { kg_trend_gran: '99' }; const gBad = trendReadGran();
_ls = { kg_trend_gran: 'abc' }; const gNan = trendReadGran();
_lsThrow = true; const gThrow = trendReadGran(); trendSaveGran(3); _lsThrow = false;
_ls = {}; trendSaveGran(7); const saved = _ls.kg_trend_gran;
OUT.gran = [g0, g3v, g7v, gBad, gNan, gThrow, saved];

process.stdout.write(JSON.stringify(OUT));
"""


class TrendFrontendPureTest(unittest.TestCase):
    """用 node 跑 app.js 里的纯函数：唯一舍入、题数加权分桶、严格校验、文案、固定 Y 轴几何与孤立点。"""

    @classmethod
    def setUpClass(cls):
        if not shutil.which("node"):
            raise unittest.SkipTest("node 不可用，跳过前端纯函数用例")
        src = APP_JS.read_text(encoding="utf-8")
        funcs = "\n".join(js_function(src, name) for name in FUNCS)
        script = JS_HARNESS.replace("__FUNCS__", funcs)
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as fh:
            fh.write(script)
            cls.tmp = fh.name
        try:
            res = subprocess.run(["node", cls.tmp], capture_output=True, text=True, encoding="utf-8")
        finally:
            pathlib.Path(cls.tmp).unlink()
        if res.returncode != 0:
            raise AssertionError("node 跑前端纯函数失败：\n%s" % (res.stderr or res.stdout)[-2000:])
        cls.out = json.loads(res.stdout)

    # ---- 唯一舍入
    def test_trend_pct_single_rounding_entry(self):
        self.assertEqual(self.out["pct"], [
            "72.7%", "66.7%", "75%", "0%", "100%", None, "6.3%", "0.1%", "99.9%",
            "33.3%", "100%", "100%", "96.7%", "88.9%", "10%", None, None, "0%", "0%",
        ])

    # ---- 分桶
    def test_bucket_alignment_and_week_ranges(self):
        o = self.out
        self.assertEqual(o["dates"], ["2026-11-18", "2026-12-17", 30])
        self.assertEqual(o["bucketCounts"], [30, 10, 5], "1 天 30 桶 / 3 天 10 桶 / 一周 5 桶")
        self.assertEqual(o["b1First"], {"a": 0, "b": 0, "days": 1, "label": "11/18", "end": "2026-11-18"})
        self.assertEqual(o["b3First"], {"a": 0, "b": 2, "days": 3, "label": "11/20"})
        self.assertEqual(o["b3Last"], {"a": 27, "b": 29, "days": 3, "label": "12/17"})
        self.assertEqual(o["b7First"], {"a": 0, "b": 1, "days": 2, "label": "11/19", "end": "2026-11-19"})
        self.assertEqual(o["b7Last"], {"a": 23, "b": 29, "days": 7, "label": "12/17", "end": "2026-12-17"})
        self.assertEqual(o["b7All"], [[0, 1, 2], [2, 8, 7], [9, 15, 7], [16, 22, 7], [23, 29, 7]])

    def test_bucket_values_are_count_weighted_and_null_only_by_zero_n(self):
        o = self.out
        self.assertEqual(o["totals"], [[30, 29], [81, 72], [2, 1], [0, 0], [10, 1], [60, 0]])
        v0 = o["b1_0_vals"]
        self.assertEqual(v0[0], {"c": 0, "n": 1}, "0% 是有效值，不是 null")
        self.assertIsNone(v0[1], "n=0 才是 null")
        self.assertIsNone(v0[3])
        self.assertEqual(v0[5], {"c": 0, "n": 2})
        self.assertEqual(o["b1_10_shuliang"], {"c": 1, "n": 2})
        self.assertEqual(o["b1_13"][4], {"c": 1, "n": 1})
        self.assertEqual(o["b3_4_common"], {"c": 1, "n": 10}, "3 天桶 Σc/Σn = 1/10（题数加权）")
        self.assertEqual(o["b7_2_common"], {"c": 1, "n": 10}, "一周桶同口径")
        self.assertEqual(o["b3_4_title"], "11/30–12/2 · 3 天")
        self.assertTrue(o["nullOnlyWhenZero"], "null 只由 Σn === 0 判定")
        # 三档 Σ桶 n / Σ桶 c 必须等于模块 n / c
        for sums in o["sumByGran"]:
            self.assertEqual(sums, o["totals"], "每模块各档桶值之和必须等于 (n, c)")

    # ---- 校验
    def test_trend_valid_strict(self):
        o = self.out
        self.assertEqual(o["valid"], [True] + [False] * 14, "旧 total 形状 / 坏数据必须被拒")
        self.assertTrue(o["modsCopies"], "trendMods 返回副本，不改写响应对象")
        self.assertEqual(o["modsShape"][0], {"m": "判断推理", "n": 30, "c": 29, "len": 30, "hlen": 30})
        self.assertEqual(o["modsShape"][3], {"m": "资料分析", "n": 0, "c": 0, "len": 30, "hlen": 30})
        self.assertEqual(len(o["modsShape"]), 6)

    # ---- 文案
    def test_legend_uses_whole_window_pct_and_dash_for_none(self):
        o = self.out
        leg = o["legend"]
        self.assertEqual(leg.count('class="is-null"'), 1, "只有 Σn=0 的资料分析用 —")
        self.assertNotIn("is-empty", leg)
        self.assertIn("<strong>96.7%</strong>", leg)
        self.assertIn("<strong>88.9%</strong>", leg)
        self.assertIn("<strong>50%</strong>", leg)
        self.assertIn("<strong>10%</strong>", leg)
        self.assertIn("<strong>0%</strong>", leg, "全 0% 模块写 0%，不是 —")
        self.assertEqual(leg.count("<strong>—</strong>"), 1)
        self.assertEqual(leg.count("viz-swatch"), 6)
        order = [leg.index(m) for m in TREND_MODULES]
        self.assertEqual(order, sorted(order))
        # 整卡空态：6 项全 — + .is-null
        self.assertEqual(o["legendEmpty"].count('class="is-null"'), 6)
        self.assertEqual(o["legendEmpty"].count("<strong>—</strong>"), 6)
        self.assertNotIn("0%", o["legendEmpty"])

    def test_tooltip_four_columns_with_hits_over_counts(self):
        tip = self.out["tip13"]
        self.assertTrue(tip.startswith('<div class="viz-tip-h">12/1</div>'))
        self.assertEqual(tip.count("viz-tip-row"), 6)
        self.assertEqual(tip.count("<em>"), 6)
        self.assertIn("<b>100%</b><em>1/1</em>", tip)
        self.assertIn("<b>0%</b><em>0/2</em>", tip, "0% 行主值 0% 且次值 0/2（不冒充无数据）")
        self.assertIn('class="viz-tip-row is-null ', tip)
        self.assertIn("<b>—</b><em></em>", tip, "无数据行主值 —、次值留空")
        order = [tip.index(m) for m in TREND_MODULES]
        self.assertEqual(order, sorted(order))
        # 整桶全 null：6 行全 is-null，无 0%
        self.assertEqual(self.out["tipAllNull"].count("viz-tip-row is-null"), 6)
        self.assertNotIn("0%", self.out["tipAllNull"])
        self.assertNotIn("is-empty", tip)

    def test_live_text_reads_pct_and_sample(self):
        o = self.out
        self.assertEqual(o["liveSingle"],
                         "12月1日：判断推理 100%（1/1 题），言语理解与表达 100%（3/3 题），数量关系 无数据，"
                         "资料分析 无数据，常识判断 100%（1/1 题），政治理论 0%（0/2 题）。")
        self.assertEqual(o["liveAgg"],
                         "11月30日至12月2日（3 天）：判断推理 100%（3/3 题），言语理解与表达 88.9%（8/9 题），"
                         "数量关系 无数据，资料分析 无数据，常识判断 10%（1/10 题），政治理论 0%（0/6 题）。")
        self.assertEqual(o["liveAllNull"], "12月17日：各模块均无作答记录。")
        self.assertEqual(o["liveAllZero"],
                         "12月17日：判断推理 0%（0/2 题），言语理解与表达 0%（0/2 题），数量关系 0%（0/2 题），"
                         "资料分析 0%（0/2 题），常识判断 0%（0/2 题），政治理论 0%（0/2 题）。")

    def test_summary_and_table(self):
        o = self.out
        self.assertEqual(o["summary"],
                         "近 30 天各模块正确率（首答口径，题数加权）：判断推理 96.7%（29/30 题），"
                         "言语理解与表达 88.9%（72/81 题），数量关系 50%（1/2 题），资料分析 无数据，"
                         "常识判断 10%（1/10 题），政治理论 0%（0/60 题）。")
        self.assertEqual(o["summaryEmpty"], "近 30 天还没有作答记录。")
        table = o["table"]
        self.assertIn("<caption>近 30 天各模块每日正确率（首答口径；答对/已判分）</caption>", table)
        self.assertEqual(table.count("<tr>"), 32, "表头 1 + 30 天 + 合计 1")
        self.assertEqual(table.count('scope="row"'), 31)
        self.assertIn("<td>100%（1/1）</td>", table)
        self.assertIn("<td>0%（0/2）</td>", table)
        self.assertIn("<td>—</td>", table, "n=0 的单元写 —（不是 0%）")
        self.assertIn(">2026-11-18<", table)
        # 合计行 = 30 天整体（与图例同值）
        self.assertIn("<td>96.7%（29/30）</td>", table)
        self.assertIn("<td>0%（0/60）</td>", table)
        self.assertIn(">合计<", table)
        self.assertEqual(o["isoMD"], ["1/3", "12/9", "12/17"])
        self.assertEqual(o["spoken"], ["12月17日", "1月3日"])

    # ---- 几何
    def test_fixed_y_axis_zero_to_hundred(self):
        o = self.out
        wide, frame = o["wide"], o["frame"]
        self.assertEqual(wide["viewBox"], "0 0 1048 220")
        self.assertEqual(wide["width"], "1048")
        self.assertEqual(wide["height"], "220")
        self.assertEqual(wide["geo"]["x0"], 38, "PL 恒 38（不再随数据算）")
        self.assertEqual(wide["geo"]["x1"], 1036)
        self.assertEqual(wide["geo"]["y0"], 14)
        self.assertEqual(wide["geo"]["y1"], 194)
        self.assertEqual(wide["grid"], 5)
        self.assertEqual(wide["base"], 1)
        self.assertEqual([t[2] for t in wide["ticks"]], ["0%", "25%", "50%", "75%", "100%"])
        self.assertEqual([t[1] for t in wide["ticks"]], ["197.6", "152.6", "107.6", "62.6", "17.6"])
        self.assertEqual({t[0] for t in wide["ticks"]}, {"32"}, "刻度 x = PL − 6 = 32")
        self.assertEqual(wide["axisCount"], 10, "5 条 Y 刻度 + 5 个 X 标签")
        # 加载态与有数据态同一副坐标系（刻度逐像素一致）
        self.assertEqual(frame["ticks"], wide["ticks"])
        self.assertEqual(frame["grid"], 5)
        self.assertEqual(frame["lines"], 0)
        self.assertEqual(frame["dots"], 0)
        self.assertTrue(frame["ariaHidden"])
        self.assertEqual(frame["viewBox"], "0 0 1048 220")
        # 窄档
        narrow, fn = o["narrow"], o["frameNarrow"]
        self.assertEqual(narrow["viewBox"], "0 0 310 176")
        self.assertEqual(narrow["geo"]["y1"], 150)
        self.assertEqual([t[1] for t in narrow["ticks"]], ["153.6", "119.6", "85.6", "51.6", "17.6"])
        self.assertEqual(narrow["axisCount"], 8, "窄档 5 条 Y 刻度 + 3 个 X 标签")
        self.assertEqual(len(narrow["xlabels"]), 3)
        self.assertEqual(fn["ticks"], narrow["ticks"])
        self.assertIsNone(o["noWidth"])

    def test_lines_dots_zero_and_hundred_percent(self):
        o = self.out
        wide = o["wide"]
        self.assertFalse(wide["bad"])
        self.assertTrue(wide["hit"])
        self.assertFalse(wide["empty"])
        # 1 天档（N=30 > 12）：只标末点 + 孤立点 → 每人 1 个
        self.assertEqual(wide["dots"], 5)
        self.assertEqual(wide["r32"], 5)
        self.assertEqual(wide["r24"], 0, "N>12 不逐桶标点")
        # 0% 是有效值：判断推理首日 0% 在基线上，并与次日 100% 直连（不跳点、不做平滑）
        self.assertIn("M38.0,194.0 L72.4,14.0", wide["svg"])
        self.assertIn('cy="14.0"', wide["svg"], "100% 贴顶 y0=14")
        # 数量关系只有 idx10 一次 → 孤立点必画（r=3.2），且不画线
        self.assertEqual(wide["dotsBy"][2], 1, "孤立点在 N>12 时也必须画出来")
        self.assertEqual(wide["linesBy"][2], 0, "整条只有一个非空桶：不画 path")
        self.assertEqual(wide["dotsBy"][3], 0, "30 天无数据的模块不出点")
        self.assertEqual(wide["linesBy"][3], 0)
        # 全 0% 的模块有线有点（贴基线 y1=194.0），不是空态
        self.assertEqual(wide["linesBy"][5], 1, "全 0% 照常画线")
        self.assertEqual(wide["dotsBy"][5], 1)
        self.assertIn('class="viz-dot viz-cat-6" cx="1036.0" cy="194.0" r="3.2"', wide["svg"])
        self.assertEqual(wide["lines"], 4, "判断推理 / 言语 / 常识判断(2 点) / 政治理论")

    def test_three_day_and_week_dot_density(self):
        o = self.out
        g3 = o["g3"]
        self.assertEqual(g3["dots"], 31, "3 天档 N=10 ≤ 12：每个非空桶都画点")
        self.assertEqual(g3["dotsBy"], [10, 9, 1, 0, 1, 10])
        self.assertEqual(g3["lines"], 3)
        self.assertEqual(g3["r32"], 5, "每模块末点 r=3.2")
        self.assertEqual(g3["r24"], 26, "其余非空点 r=2.4")
        self.assertEqual(g3["axisCount"], 10)
        self.assertEqual(o["g3n"]["axisCount"], 8)
        g7 = o["g7"]
        self.assertEqual(g7["dots"], 16)
        self.assertEqual(g7["dotsBy"], [5, 4, 1, 0, 1, 5])
        self.assertEqual(g7["axisCount"], 10)
        self.assertEqual([x[1] for x in g7["xlabels"]], ["11/19", "11/26", "12/3", "12/10", "12/17"])

    def test_hover_raises_dots_in_bucket(self):
        o = self.out
        self.assertTrue(o["hi29"]["cross"])
        self.assertEqual(o["hi29"]["r34"], 3, "末桶命中的 3 个系列点升到 3.4")
        self.assertEqual(o["hi29"]["dots"], 5)
        self.assertTrue(o["hi10"]["cross"])
        self.assertEqual(o["hi10"]["r34"], 1, "只命中孤立点那一处")
        self.assertEqual(o["hi3_4"]["r34"], 4, "3 天档命中桶内所有非空系列点")
        self.assertEqual(o["hi3_4"]["dots"], 31)

    def test_empty_state_uses_same_fixed_axis(self):
        o = self.out
        e = o["emptySvg"]
        self.assertTrue(o["emptyAllFlag"])
        self.assertFalse(o["notEmptyAll"], "有数据的夹具不是整卡空态")
        self.assertEqual(e["grid"], 5, "空态也画固定 5 条网格，不再只留一条基线")
        self.assertEqual([t[2] for t in e["ticks"]], ["0%", "25%", "50%", "75%", "100%"])
        self.assertEqual(e["ticks"], o["frame"]["ticks"], "空态 / 加载态 / 有数据态同一副坐标轴")
        self.assertEqual(e["lines"], 0)
        self.assertEqual(e["dots"], 0)
        self.assertFalse(e["bad"])

    def test_tooltip_placement_flip_and_clamp(self):
        p = self.out["place"]
        self.assertEqual(p["right"], {"left": 50, "top": 14})
        self.assertEqual(p["flip"], {"left": 816, "top": 14})
        self.assertEqual(p["narrowLast"], {"left": 78, "top": 14})
        self.assertEqual(p["tallTop"], {"left": 78, "top": 4}, "top 夹到 4：标题行永不被裁")
        self.assertEqual(p["mid"]["top"], 14)
        self.assertAlmostEqual(p["mid"]["left"], p["midX"] + 12, places=2)

    def test_granularity_preference(self):
        self.assertEqual(self.out["gran"], [1, 3, 7, 1, 1, 1, "7"])


if __name__ == "__main__":
    unittest.main()
