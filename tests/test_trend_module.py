# -*- coding: utf-8 -*-
"""「各模块做题量趋势」（/api/stats/module-trend + 总览折线卡）回归测试。

约束（沿用仓库既有测试风格）：
  - 绝不 import server.py（import 会触发建库/迁移副作用）：常量、路由分支、SQL 一律按 AST 抽取后
    在干净命名空间里 compile + exec；
  - 不碰 kaogong.db、不写 users.db、不启动服务（data/ 目录跑完必须仍然为空）；
  - 统计口径用内存 sqlite 夹具验证（practice / exam+answered_at / exam 空 choice / dropped /
    未知模块 / 窗口外 / 别的账号 全覆）；
  - 前端纯函数（分桶 / 刻度取整 / 日期与文案 / SVG 几何）用 node 直接跑（没有 node 时 skip 该组）。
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
INDEX_HTML = ROOT / "static" / "index.html"

EXPECTED_VER = "shixizhi-1.0.0-preview.20261217b"
TREND_MODULES = ("判断推理", "言语理解与表达", "数量关系", "资料分析", "常识判断", "政治理论")
ROUTE = "/api/stats/module-trend"
TODAY = "2026-12-17"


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
    """端点存在且是独立分支、代看白名单、模块常量顺序、版本号三处一致、公告文案。"""

    def test_route_is_standalone_branch(self):
        api = _api_func()
        route = _path_if(api, ROUTE)
        self.assertIsNotNone(route, "api() 顶层没有 /api/stats/module-trend 分支")
        # 独立 if（不是 elif），且不在 /api/stats 大分支内部
        stats = _path_if(api, "/api/stats")
        self.assertIsNotNone(stats)
        inside = {id(n) for n in ast.walk(stats)}
        self.assertNotIn(id(route), inside, "趋势接口不能塞进 /api/stats 大分支")
        self.assertNotIn(ROUTE, ast.dump(stats), "/api/stats 分支里不该出现趋势接口路径")
        # 必须用 need_uid（token 无效走既有 401），日期基准必须用 today()，不能用 SQLite 的 date('now')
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

    def test_release_notes_describe_trend_chart(self):
        notes = _release_notes()
        lines = [ln for ln in notes.split("\n") if ln.strip()]
        self.assertTrue(lines[0].startswith("新增："), "首行应是「新增：…」")
        self.assertIn("做题量趋势", lines[0])
        self.assertIn("30 天", lines[0])
        self.assertIn("一周", lines[0])
        self.assertEqual(lines[-1], "刷新页面即可生效。")
        self.assertEqual(len(lines), 2, "本次只有新增，不写优化/修复两行")
        self.assertNotIn("server.py", notes)
        self.assertNotIn("app.js", notes)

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
        # 骨架：卡片是 .folio-workgrid 最后一个子节点（在 folio-totals 之后、workgrid 闭合之前）
        totals_at = js.index('id="folio-totals-title"')
        trend_at = js.index('id="folio-trend"')
        workgrid_end = js.index("      </div>\n      ${encHtml(enc.items)}")
        self.assertLess(totals_at, trend_at)
        self.assertLess(trend_at, workgrid_end)
        # 三个兼容点：常驻兄弟 tooltip、纯只读图例、六个固定按钮
        for part in ('<div class="viz-canvas"></div>',
                     '<p class="viz-empty is-loading">正在统计各模块做题量…</p>',
                     '<div class="viz-tip" aria-hidden="true" hidden></div>',
                     'id="viz-gran"',
                     'id="viz-trend-live"',
                     'id="viz-trend-table"'):
            self.assertIn(part, js)


# --------------------------------------------------------------------------- b) 接口口径
SCHEMA_SQL = """
CREATE TABLE practice_groups(gid TEXT PRIMARY KEY, uid TEXT, mode TEXT, started TEXT);
CREATE TABLE practice_items(gid TEXT, qid TEXT, choice TEXT, answer TEXT,
                            graded_at TEXT, answered_at TEXT, dropped INTEGER DEFAULT 0);
ATTACH DATABASE ':memory:' AS qdb;
CREATE TABLE qdb.questions(qid TEXT PRIMARY KEY, module TEXT);
INSERT INTO qdb.questions VALUES
    ('q1', '判断推理'),
    ('q2', '言语理解与表达'),
    ('q3', ' 数量关系 '),            -- 两端带空格：必须 TRIM 后才归模块
    ('q4', ''),                      -- 空模块 → excluded
    ('q5', '常识判断（扩展）'),       -- 不在六名内 → excluded
    ('q6', '资料分析');
INSERT INTO practice_groups VALUES
    ('g1', 'u1', 'study', '2026-12-17 09:00:00'),
    ('g2', 'u1', 'exam',  '2026-12-11 09:00:00'),
    ('g3', 'u1', 'review', '2026-12-01 09:00:00'),
    ('g4', 'u2', 'study', '2026-12-17 09:00:00');
INSERT INTO practice_items VALUES
    -- 练习组：同一道题两次判分算两题（与 done_by_day 同口径）
    ('g1', 'q1', 'A', 'A', '2026-12-17 10:00:00', NULL, 0),
    ('g1', 'q1', 'A', 'A', '2026-12-17 10:05:00', NULL, 0),
    ('g1', 'q3', 'A', 'A', '2026-11-18 09:00:00', NULL, 0),      -- 窗口首日 dates[0]
    ('g1', 'q6', 'A', 'A', '2026-11-01 09:00:00', NULL, 0),      -- 窗口外（40 天前）
    ('g1', 'q1', 'A', 'A', '2026-12-17 10:10:00', NULL, 1),      -- dropped=1 不计
    ('g1', 'q1', 'A', 'A', NULL, NULL, 0),                       -- 未判分不计
    ('g1', 'q4', 'A', 'A', '2026-12-17 11:00:00', NULL, 0),      -- 空模块 → excluded
    ('g1', 'q5', 'A', 'A', '2026-12-16 11:00:00', NULL, 0),      -- 六名之外 → excluded
    ('g1', 'q-nosuch', 'A', 'A', '2026-12-16 11:00:00', NULL, 0), -- 题库里没有这题 → excluded
    -- 模考组：归日优先 answered_at；choice 空白不计；answered_at 空退回 graded_at
    ('g2', 'q2', 'B', 'A', '2026-12-10 23:00:00', '2026-12-11 00:30:00', 0),
    ('g2', 'q1', '',  'A', '2026-12-17 09:00:00', '2026-12-17 08:00:00', 0),
    ('g2', 'q1', '   ', 'A', '2026-12-17 09:00:00', '', 0),
    ('g2', 'q2', 'C', 'A', '2026-12-15 08:00:00', '', 0),
    -- 复习组（非 exam）：不要求 choice
    ('g3', 'q6', '', 'A', '2026-12-01 10:00:00', NULL, 0),
    -- 别人的组：绝不串到 u1
    ('g4', 'q1', 'A', 'A', '2026-12-17 09:00:00', NULL, 0);
"""


class _Unauthorized(Exception):
    pass


class TrendQuerySemanticsTest(unittest.TestCase):
    """把 api() 里那段分支原样 exec 出来，对着内存 sqlite 夹具跑口径。"""

    def setUp(self):
        self.con = sqlite3.connect(":memory:")
        self.con.row_factory = sqlite3.Row
        self.con.executescript(SCHEMA_SQL)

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

    def test_window_and_shape(self):
        sent = self.run_route()
        self.assertEqual(sent["status"], 200)
        p = sent["payload"]
        self.assertEqual(p["from"], "2026-11-18")
        self.assertEqual(p["to"], TODAY)
        self.assertEqual(len(p["dates"]), 30)
        self.assertEqual(p["dates"][0], p["from"])
        self.assertEqual(p["dates"][-1], p["to"])
        self.assertEqual(p["dates"], sorted(p["dates"]))
        self.assertEqual([m["m"] for m in p["modules"]], list(TREND_MODULES))
        for m in p["modules"]:
            self.assertEqual(len(m["counts"]), 30)
            self.assertTrue(all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in m["counts"]))
            self.assertEqual(m["total"], sum(m["counts"]))
            self.assertIsNone(next((v for v in m["counts"] if v is None), None), "counts 不返回 null")

    def test_semantics_by_module(self):
        p = self.run_route()["payload"]
        by = {m["m"]: m for m in p["modules"]}
        # 练习组同题两次判分 = 2 题；dropped / 未判分 / 30 天外 / 别人账号都不计
        self.assertEqual(by["判断推理"]["counts"][29], 2)
        self.assertEqual(by["判断推理"]["total"], 2)
        # 模考组归到 answered_at 那天（12-11 = 索引 23），不是 graded_at 那天（12-10 = 22）
        self.assertEqual(by["言语理解与表达"]["counts"][23], 1)
        self.assertEqual(by["言语理解与表达"]["counts"][22], 0)
        # answered_at 为空 → 退回 graded_at（12-15 = 索引 27）
        self.assertEqual(by["言语理解与表达"]["counts"][27], 1)
        self.assertEqual(by["言语理解与表达"]["total"], 2)
        # module 两端带空格 → TRIM 后归入数量关系，落在窗口首日
        self.assertEqual(by["数量关系"]["counts"][0], 1)
        self.assertEqual(by["数量关系"]["total"], 1)
        # 复习组（非 exam）不要求 choice
        self.assertEqual(by["资料分析"]["counts"][13], 1)
        self.assertEqual(by["资料分析"]["total"], 1)
        self.assertEqual(by["常识判断"]["total"], 0)
        self.assertEqual(by["政治理论"]["total"], 0)
        # 空模块 / 六名之外 / 题库无此题 → 只进 excluded，不进任何一条线
        self.assertEqual(p["excluded"], 3)

    def test_exam_blank_choice_excluded_from_lines(self):
        p = self.run_route()["payload"]
        by = {m["m"]: m for m in p["modules"]}
        # 模考组两条 choice 空白（'' 与 '   '）都不计；否则判断推理末桶会变 3
        self.assertEqual(by["判断推理"]["counts"][29], 2)
        self.assertEqual(sum(by["判断推理"]["counts"]), 2)

    def test_days_is_clamped_and_defaulted(self):
        p3 = self.run_route(days="3")["payload"]
        self.assertEqual(len(p3["dates"]), 7, "days 下限 7")
        self.assertEqual(p3["from"], "2026-12-11")
        p_hi = self.run_route(days="999")["payload"]
        self.assertEqual(len(p_hi["dates"]), 90, "days 上限 90")
        self.assertEqual(p_hi["to"], TODAY)
        self.assertEqual(len(self.run_route(days="abc")["payload"]["dates"]), 30)
        self.assertEqual(len(self.run_route(days=None)["payload"]["dates"]), 30)

    def test_new_account_all_zero(self):
        p = self.run_route(token="empty")["payload"]
        self.assertEqual([m["m"] for m in p["modules"]], list(TREND_MODULES))
        for m in p["modules"]:
            self.assertEqual(m["total"], 0)
            self.assertEqual(m["counts"], [0] * 30)
        self.assertEqual(p["excluded"], 0)

    def test_bad_token_raises_unauthorized(self):
        with self.assertRaises(_Unauthorized):
            self.run_route(token="bad")


# --------------------------------------------------------------------------- c) 前端纯函数
FUNCS = [
    "isoMD", "trendBuckets", "trendNiceStep", "trendTipTitle", "trendSpokenDate",
    "trendReadGran", "trendSaveGran", "trendValid", "trendMods", "trendCatClass",
    "trendLegendHtml", "trendTipHtml", "trendLiveText", "trendSummary", "trendTableHtml",
    "trendFrameSvg", "trendDrawSvg", "trendPlaceTip",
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
let _ls = {};
let _lsThrow = false;
const localStorage = {
  getItem: k => { if (_lsThrow) throw new Error('denied'); return Object.prototype.hasOwnProperty.call(_ls, k) ? _ls[k] : null; },
  setItem: (k, v) => { if (_lsThrow) throw new Error('denied'); _ls[k] = String(v); },
};
__FUNCS__

const OUT = {};
const MODULES = ['判断推理', '言语理解与表达', '数量关系', '资料分析', '常识判断', '政治理论'];
const dates = [];
for (let d = 0; d < 30; d++) dates.push(new Date(Date.UTC(2026, 10, 18 + d)).toISOString().slice(0, 10));
const COUNTS = MODULES.map((m, s) => dates.map((_, i) => (s + 1) * (i % 4)));
const MODS = MODULES.map((m, s) => ({ m, total: COUNTS[s].reduce((a, b) => a + b, 0), counts: COUNTS[s] }));
OUT.dates = dates;
OUT.totals = MODS.map(x => x.total);

const b1 = trendBuckets(MODS, dates, 1), b3 = trendBuckets(MODS, dates, 3), b7 = trendBuckets(MODS, dates, 7);
OUT.bucketCounts = [b1.length, b3.length, b7.length];
OUT.b1First = { a: b1[0].a, b: b1[0].b, days: b1[0].days, label: b1[0].label, end: b1[0].end };
OUT.b3First = { a: b3[0].a, b: b3[0].b, days: b3[0].days, label: b3[0].label };
OUT.b3Last = { a: b3[9].a, b: b3[9].b, days: b3[9].days, label: b3[9].label };
OUT.b7First = { a: b7[0].a, b: b7[0].b, days: b7[0].days, label: b7[0].label, end: b7[0].end };
OUT.b7Last = { a: b7[4].a, b: b7[4].b, days: b7[4].days, label: b7[4].label, end: b7[4].end };
OUT.b7All = b7.map(x => [x.a, x.b, x.days]);
OUT.sumByGran = [b1, b3, b7].map(bs => MODS.map((_, si) => bs.reduce((acc, bk) => acc + (bk.vals[si] || 0), 0)));

const d6 = ['2026-01-01', '2026-01-02', '2026-01-03', '2026-01-04', '2026-01-05', '2026-01-06'];
OUT.nullBucket = trendBuckets([{ m: 'X', total: 2, counts: [1, null, 1, null, null, null] }], d6, 3).map(b => b.vals[0]);
OUT.allNullBucket = trendBuckets([{ m: 'Y', total: null, counts: [null, null, null, null, null, null] }], d6, 3).map(b => b.vals[0]);
OUT.emptyModsBucket = trendBuckets([], d6, 3).map(b => b.vals.length);

OUT.nice = [0, 1, 3, 4, 5, 100, 1000, 1240, 2000, 2001].map(v => trendNiceStep(v));
OUT.isoMD = [isoMD('2026-01-03'), isoMD('2026-12-09'), isoMD('2026-12-17')];
OUT.tipTitles = [trendTipTitle(b1[29], dates), trendTipTitle(b7[0], dates), trendTipTitle(b7[4], dates), trendTipTitle(b3[2], dates)];
OUT.spoken = [trendSpokenDate('2026-12-17'), trendSpokenDate('2026-01-03')];
OUT.liveAgg = trendLiveText(b7[0], MODS, dates);
OUT.liveSingle = trendLiveText(b1[29], MODS, dates);
OUT.liveZero = trendLiveText({ a: 29, b: 29, days: 1, vals: [0, 0, 0, 0, 0, 0] }, MODS, dates);
OUT.liveNull = trendLiveText({ a: 29, b: 29, days: 1, vals: [null, 0, 0, 0, 0, 0] }, MODS, dates);
OUT.summary = trendSummary(MODS, false);
OUT.summaryEmpty = trendSummary(MODS, true);
OUT.valid = [
  trendValid({ dates: ['2026-12-17'], modules: [{ m: 'a', counts: [1] }] }),
  trendValid(null),
  trendValid({ dates: [], modules: [] }),
  trendValid({ dates: ['2026-12-17', '2026-12-18'], modules: [{ m: 'a', counts: [1] }] }),
  trendValid({ dates: ['2026-12-17'], modules: [{ counts: [1] }] }),
  trendValid({ dates: ['2026-12-17'], modules: [{ m: 'a', counts: [1] }, { m: 'b', counts: [1] }] }),
];
OUT.mods = trendMods({ modules: [{ m: 'x', total: '5', counts: ['2', null, 'abc', 3] }, { m: 'y', counts: [1, null, 2] }] });

OUT.legendZero = trendLegendHtml([{ m: 'A', total: 3, counts: [1, 2] }, { m: 'B', total: 0, counts: [0, 0] }], false);
OUT.legendEmptyAll = trendLegendHtml([{ m: 'A', total: 0, counts: [0, 0] }], true);
OUT.legendNull = trendLegendHtml([{ m: 'A', total: null, counts: [null, null] }], false);
OUT.tip = trendTipHtml(b1[29], MODS, dates);
OUT.tipNull = trendTipHtml({ a: 29, b: 29, days: 1, vals: [1, null, 0, 0, 0, 0] }, MODS, dates);
OUT.table = trendTableHtml(MODS, dates);

const svgInfo = (r) => {
  if (!r) return null;
  const s = r.svg;
  return {
    empty: r.empty, geo: r.geo ? { W: r.geo.W, H: r.geo.H, x0: r.geo.x0, x1: r.geo.x1, pitch: r.geo.pitch } : null,
    viewBox: (s.match(/viewBox="([^"]+)"/) || [])[1],
    width: (s.match(/ width="([^"]+)"/) || [])[1],
    height: (s.match(/ height="([^"]+)"/) || [])[1],
    lines: (s.match(/class="viz-line /g) || []).length,
    dots: (s.match(/class="viz-dot /g) || []).length,
    r34: (s.match(/r="3\.4"/g) || []).length,
    r32: (s.match(/r="3\.2"/g) || []).length,
    axis: (s.match(/<text class="viz-axis"/g) || []).length,
    grid: (s.match(/class="viz-grid/g) || []).length,
    cross: /class="viz-cross"/.test(s),
    hit: /class="viz-hit"/.test(s),
    bad: /NaN|undefined/.test(s),
    ariaHidden: /aria-hidden="true"/.test(s),
    svg: s,
  };
};
OUT.wideSvg = svgInfo(trendDrawSvg(b1, MODS, { W: 1048, summary: 'S' }));
OUT.narrowSvg = svgInfo(trendDrawSvg(b1, MODS, { W: 310, summary: 'S' }));
OUT.g3Svg = svgInfo(trendDrawSvg(b3, MODS, { W: 1048, summary: 'S' }));
OUT.g7Svg = svgInfo(trendDrawSvg(b7, MODS, { W: 1048, summary: 'S' }));
OUT.hiSvg = svgInfo(trendDrawSvg(b1, MODS, { W: 1048, hi: 29, summary: 'S' }));
OUT.hiMidSvg = svgInfo(trendDrawSvg(b1, MODS, { W: 1048, hi: 3, summary: 'S' }));
OUT.hiG3Svg = svgInfo(trendDrawSvg(b3, MODS, { W: 1048, hi: 2, summary: 'S' }));
const ZERO = MODS.map(m => ({ m: m.m, total: 0, counts: m.counts.map(() => 0) }));
OUT.zeroSvg = svgInfo(trendDrawSvg(trendBuckets(ZERO, dates, 1), ZERO, { W: 1048, summary: 'E' }));
const singleMods = [
  { m: 'S', total: 5, counts: dates.map((_, i) => i === 10 ? 5 : null) },
  { m: 'Z', total: 0, counts: dates.map(() => null) },
];
const bS = trendBuckets(singleMods, dates, 1);
OUT.singleSvg = svgInfo(trendDrawSvg(bS, singleMods, { W: 1048, summary: 'S' }));
const bigMods = [{ m: 'B', total: 1240, counts: dates.map((_, i) => i === 29 ? 1240 : 0) }];
OUT.bigSvg = svgInfo(trendDrawSvg(trendBuckets(bigMods, dates, 1), bigMods, { W: 1048, summary: 'B' }));
const wideRes = trendDrawSvg(b1, MODS, { W: 1048, summary: 'S' });
const narrowRes = trendDrawSvg(b1, MODS, { W: 310, summary: 'S' });
OUT.place = {
  right: trendPlaceTip(wideRes.geo, 0, 157, 156),
  flip: trendPlaceTip(wideRes.geo, 29, 157, 156),
  narrowLast: trendPlaceTip(narrowRes.geo, 29, 157, 156),
  tallTop: trendPlaceTip(narrowRes.geo, 29, 157, 160),
  mid: trendPlaceTip(wideRes.geo, 15, 157, 156),
};
OUT.frameSvg = svgInfo({ svg: trendFrameSvg(1048), empty: false, geo: null });
OUT.frameNarrow = svgInfo({ svg: trendFrameSvg(310), empty: false, geo: null });
OUT.noWidth = trendDrawSvg(b1, MODS, { W: 0 });

_ls = {}; const g0 = trendReadGran();
_ls = { kg_trend_gran: '3' }; const g3 = trendReadGran();
_ls = { kg_trend_gran: '7' }; const g7 = trendReadGran();
_ls = { kg_trend_gran: '99' }; const gBad = trendReadGran();
_ls = { kg_trend_gran: 'abc' }; const gNan = trendReadGran();
_lsThrow = true; const gThrow = trendReadGran(); trendSaveGran(3); _lsThrow = false;
_ls = {}; trendSaveGran(7); const saved = _ls.kg_trend_gran;
OUT.gran = [g0, g3, g7, gBad, gNan, gThrow, saved];

process.stdout.write(JSON.stringify(OUT));
"""


class TrendFrontendPureTest(unittest.TestCase):
    """用 node 跑 app.js 里的纯函数：分桶对齐、刻度取整、文案、SVG 几何与容错。"""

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

    def test_bucket_counts_and_alignment(self):
        o = self.out
        self.assertEqual(o["dates"][0], "2026-11-18")
        self.assertEqual(o["dates"][-1], "2026-12-17")
        self.assertEqual(o["bucketCounts"], [30, 10, 5], "1 天 30 桶 / 3 天 10 桶 / 一周 5 桶")
        self.assertEqual(o["b1First"], {"a": 0, "b": 0, "days": 1, "label": "11/18", "end": "2026-11-18"})
        self.assertEqual(o["b3First"], {"a": 0, "b": 2, "days": 3, "label": "11/20"})
        self.assertEqual(o["b3Last"], {"a": 27, "b": 29, "days": 3, "label": "12/17"})
        # 短桶放最旧端；末桶恒以今天收尾且是满桶
        self.assertEqual(o["b7First"], {"a": 0, "b": 1, "days": 2, "label": "11/19", "end": "2026-11-19"})
        self.assertEqual(o["b7Last"], {"a": 23, "b": 29, "days": 7, "label": "12/17", "end": "2026-12-17"})
        self.assertEqual(o["b7All"], [[0, 1, 2], [2, 8, 7], [9, 15, 7], [16, 22, 7], [23, 29, 7]])

    def test_bucket_sums_equal_module_totals(self):
        o = self.out
        self.assertEqual(o["totals"], [43, 86, 129, 172, 215, 258])
        for sums in o["sumByGran"]:
            self.assertEqual(sums, o["totals"], "每模块各档桶值之和必须等于 total")

    def test_null_and_bad_data_tolerance(self):
        o = self.out
        self.assertEqual(o["nullBucket"], [2, None], "null 不参与求和；整桶全未知 → null")
        self.assertEqual(o["allNullBucket"], [None, None])
        self.assertEqual(o["emptyModsBucket"], [0, 0])
        self.assertEqual(o["valid"], [True, False, False, False, False, True])
        self.assertEqual(o["mods"], [
            {"m": "x", "total": 5, "counts": [2, None, None, 3]},
            {"m": "y", "total": 3, "counts": [1, None, 2]},
        ])

    def test_nice_step(self):
        self.assertEqual(self.out["nice"], [1, 1, 1, 1, 2, 25, 250, 500, 500, 1000])

    def test_date_and_tooltip_titles(self):
        o = self.out
        self.assertEqual(o["isoMD"], ["1/3", "12/9", "12/17"])
        self.assertEqual(o["tipTitles"], ["12/17", "11/18–11/19 · 2 天", "12/11–12/17 · 7 天", "11/24–11/26 · 3 天"])
        self.assertEqual(o["spoken"], ["12月17日", "1月3日"])

    def test_live_text_and_summary(self):
        o = self.out
        self.assertEqual(o["liveAgg"], "11月18日至11月19日（2 天）：判断推理 1 题，言语理解与表达 2 题，数量关系 3 题，"
                                       "资料分析 4 题，常识判断 5 题，政治理论 6 题。")
        self.assertEqual(o["liveSingle"], "12月17日：判断推理 1 题，言语理解与表达 2 题，数量关系 3 题，"
                                          "资料分析 4 题，常识判断 5 题，政治理论 6 题。")
        self.assertEqual(o["liveZero"], "12月17日：各模块均为 0 题。")
        self.assertTrue(o["liveNull"].startswith("12月17日：判断推理 无数据，言语理解与表达 0 题"))
        self.assertEqual(o["summary"], "近 30 天各模块做题量，共 903 题。判断推理 43 题，言语理解与表达 86 题，"
                                       "数量关系 129 题，资料分析 172 题，常识判断 215 题，政治理论 258 题。")
        self.assertEqual(o["summaryEmpty"], "近 30 天还没有做题记录。")

    def test_legend_and_tooltip_and_table(self):
        o = self.out
        # 零活跃模块：图例淡化但数值仍是 0（裁决 A）；— 只留给 null
        self.assertEqual(o["legendZero"].count('class="is-empty"'), 1)
        self.assertIn("<strong>0</strong>", o["legendZero"])
        self.assertIn('title="B"', o["legendZero"])
        self.assertNotIn("—", o["legendZero"])
        # 整卡空态：不淡化
        self.assertNotIn("is-empty", o["legendEmptyAll"])
        self.assertIn("<strong>0</strong>", o["legendEmptyAll"])
        # 防御性 null
        self.assertIn("is-null", o["legendNull"])
        self.assertIn("—", o["legendNull"])
        # tooltip：标题 + 6 行定序（= 模块序，永不按数值排）
        self.assertTrue(o["tip"].startswith('<div class="viz-tip-h">12/17</div>'))
        self.assertEqual(o["tip"].count("viz-tip-row"), 6)
        order = [o["tip"].index(m) for m in TREND_MODULES]
        self.assertEqual(order, sorted(order))
        self.assertEqual(o["tipNull"].count("viz-tip-row"), 6)
        self.assertIn("viz-tip-row is-null", o["tipNull"])
        self.assertIn("—", o["tipNull"])
        # 数据表：表头 1 + 30 天 + 合计 1
        self.assertIn("<caption>", o["table"])
        self.assertEqual(o["table"].count("<tr>"), 32)
        self.assertEqual(o["table"].count('scope="row"'), 31)
        self.assertIn("2026-11-18", o["table"])
        self.assertIn("合计", o["table"])

    def test_svg_geometry_wide_and_narrow(self):
        o = self.out
        wide = o["wideSvg"]
        # 1:1：viewBox 宽高 = 实际像素，不靠缩放
        self.assertEqual(wide["viewBox"], "0 0 1048 220")
        self.assertEqual(wide["width"], "1048")
        self.assertEqual(wide["height"], "220")
        self.assertEqual(wide["geo"]["W"], 1048)
        self.assertEqual(wide["geo"]["H"], 220)
        self.assertEqual(wide["lines"], 6, "六条折线各一条 path")
        self.assertEqual(wide["dots"], 6, "30 桶只标末点（每模块 1 个）")
        self.assertEqual(wide["axis"], 10, "5 条 Y 刻度 + 5 个 X 标签")
        self.assertEqual(wide["grid"], 5)
        self.assertTrue(wide["hit"]) 
        self.assertFalse(wide["cross"])
        self.assertFalse(wide["bad"])
        narrow = o["narrowSvg"]
        self.assertEqual(narrow["viewBox"], "0 0 310 176")
        self.assertEqual(narrow["height"], "176")
        self.assertEqual(narrow["geo"]["W"], 310)
        self.assertEqual(narrow["geo"]["H"], 176)
        self.assertEqual(narrow["axis"], 8, "窄档 5 条 Y 刻度 + 3 个 X 标签")
        self.assertEqual(narrow["dots"], 6)
        self.assertEqual(narrow["lines"], 6)

    def test_svg_granularity_and_highlight(self):
        o = self.out
        self.assertEqual(o["g3Svg"]["dots"], 60, "3 天档 10 桶逐桶标点")
        self.assertEqual(o["g3Svg"]["lines"], 6)
        self.assertEqual(o["g3Svg"]["axis"], 10)
        self.assertEqual(o["g7Svg"]["dots"], 30, "一周档 5 桶逐桶标点")
        self.assertEqual(o["g7Svg"]["axis"], 10)
        # 激活末桶：竖线出现，末点升到 3.4
        self.assertTrue(o["hiSvg"]["cross"])
        self.assertEqual(o["hiSvg"]["r34"], 6)
        self.assertTrue(o["hiMidSvg"]["cross"])
        self.assertEqual(o["hiMidSvg"]["r34"], 0, "1 天档非末桶不画点（不与『只标末点』冲突）")
        self.assertEqual(o["hiMidSvg"]["dots"], 6)
        self.assertEqual(o["hiG3Svg"]["r34"], 6, "3 天档命中桶内所有系列点升到 3.4")
        self.assertEqual(o["hiG3Svg"]["dots"], 60)

    def test_svg_edge_cases(self):
        o = self.out
        zero = o["zeroSvg"]
        self.assertTrue(zero["empty"])
        self.assertIsNone(zero["geo"])
        self.assertEqual(zero["lines"], 0)
        self.assertEqual(zero["dots"], 0)
        self.assertEqual(zero["grid"], 1, "空态只留 y=0 基线")
        self.assertEqual(zero["axis"], 1, "空态只留一条 0 刻度")
        single = o["singleSvg"]
        self.assertEqual(single["lines"], 0, "只有一个非空节点：不画线段")
        self.assertEqual(single["dots"], 1)
        self.assertEqual(single["r32"], 1, "单点照常画 r=3.2 圆点")
        # 极大值：Y 刻度取整 + PL 随最长刻度标签自适应
        big = o["bigSvg"]
        self.assertFalse(big["bad"])
        self.assertEqual(big["geo"]["x0"], 45, "PL = 12 + 5×6.6 = 45")
        for tick in (">0<", ">500<", ">1,000<", ">1,500<", ">2,000<"):
            self.assertIn(tick, big["svg"])
        # 加载态空坐标系 / 无宽度不画
        self.assertEqual(o["frameSvg"]["grid"], 5)
        self.assertEqual(o["frameSvg"]["lines"], 0)
        self.assertTrue(o["frameSvg"]["ariaHidden"])
        self.assertEqual(o["frameSvg"]["viewBox"], "0 0 1048 220")
        self.assertEqual(o["frameNarrow"]["viewBox"], "0 0 310 176")
        self.assertEqual(o["frameNarrow"]["grid"], 5)
        self.assertIsNone(o["noWidth"])

    def test_tooltip_placement(self):
        p = self.out["place"]
        # 默认贴竖线右侧 12px、top 恒 14px
        self.assertEqual(p["right"], {"left": 42, "top": 14})
        # 末桶右侧放不下 → 翻到左侧（不越过绘图区右边界）
        self.assertEqual(p["flip"], {"left": 867, "top": 14})
        # 窄屏末桶翻左后仍夹在 [4, W − tw − 4]；高 tooltip 的 top 夹到 4（标题行永不被裁）
        self.assertEqual(p["narrowLast"], {"left": 129, "top": 4})
        self.assertEqual(p["tallTop"], {"left": 129, "top": 4})
        # 中间桶：左侧跟随竖线，top 不随鼠标 y 抖
        self.assertEqual(p["mid"]["top"], 14)

    def test_granularity_preference(self):
        self.assertEqual(self.out["gran"], [1, 3, 7, 1, 1, 1, "7"])


if __name__ == "__main__":
    unittest.main()
