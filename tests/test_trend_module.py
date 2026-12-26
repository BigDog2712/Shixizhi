# -*- coding: utf-8 -*-
"""「各模块正确率趋势」（/api/stats/module-trend + 总览排行/趋势卡）回归测试。

约束（沿用仓库既有测试风格）：
  - 绝不 import server.py（import 会触发建库/迁移副作用）：常量、路由分支、SQL 一律按 AST 抽取后
    在干净命名空间里 compile + exec；
  - 不碰 kaogong.db、不写 users.db、不启动服务（data/ 目录跑完必须仍然为空）；
  - 统计口径用内存 sqlite 夹具验证（首答去重 / 首答=全局最早有效作答 / exam 不去重且按 answered_at 归日 /
    exam 空 choice 空 answer / review 组 / dropped / 未判分 / 模块 TRIM / 未知·空·缺题模块进 excluded /
    全 0% 有效 / 无数据 n=0 / 六模块顺序 / 全部时间窗口 = 最早有效作答日..今天 / 未来日期夹回今天 /
    新账号 / 坏 token / n=Σcounts、c=Σhits、hits<=counts）；
  - 前端纯函数（唯一舍入 trendPct / 切片与补零 / 范围解析 / 分桶加权 / 排行 / 近 7 天 / 校验 / 文案 /
    固定 Y 轴几何 / 圆点与悬浮 / 平滑路径夹取 / 偏好记忆）用 node 直接跑（没有 node 时 skip 该组）。
  - 按题粒度（/api/stats/module-trend-seq + 前端按题分桶）：同一窗口下逐模块 len(seq) == n、Σok == c；
    前端 trendSeqValid / trendQBuckets / 提示与读屏文案 / sr 表 / 绘图 / 偏好键 / 模板接线同样用 node 跑。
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

EXPECTED_VER = "shixizhi-1.0.0-preview.20261226a"
TREND_MODULES = ("判断推理", "言语理解与表达", "数量关系", "资料分析", "常识判断", "政治理论")
ROUTE = "/api/stats/module-trend"
SEQ_ROUTE = "/api/stats/module-trend-seq"
TODAY = "2026-12-17"
DATES = [(datetime.date(2026, 12, 17) - datetime.timedelta(days=29 - i)).isoformat() for i in range(30)]
FIRST = "2026-11-10"       # 夹具里最早的有效首答日（11-01 的无效空选项行不算）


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
        # 不再接受 days 窗口参数：全部时间从最早有效作答日到 today()，最多 3660 天保护
        self.assertNotIn("g('days')", dumped)
        self.assertIn("3659", dumped)

    def test_route_uses_shared_module_constant(self):
        api = _api_func()
        route = _path_if(api, ROUTE)
        names = {n.id for n in ast.walk(route) if isinstance(n, ast.Name)}
        self.assertIn("TREND_MODULES", names, "响应必须按 TREND_MODULES 顺序组装六项")

    def test_viewas_allowlist_contains_route(self):
        self.assertIn(ROUTE, _allowlist())
        self.assertIn(SEQ_ROUTE, _allowlist(), "按题序列接口与 module-trend 同样受代看只读白名单管控")

    def test_seq_route_is_standalone_branch(self):
        api = _api_func()
        route = _path_if(api, SEQ_ROUTE)
        self.assertIsNotNone(route, "api() 顶层没有 /api/stats/module-trend-seq 分支")
        stats = _path_if(api, "/api/stats")
        self.assertIsNotNone(stats)
        self.assertNotIn(SEQ_ROUTE, ast.dump(stats), "/api/stats 分支里不该出现按题序列接口路径")
        trend = _path_if(api, ROUTE)
        self.assertNotIn(id(route), {id(n) for n in ast.walk(trend)}, "两个趋势接口必须是各自独立的分支")
        dumped = ast.dump(route)
        self.assertIn("id='need_uid'", dumped, "必须走 need_uid(token) 鉴权")
        self.assertIn("id='today'", dumped, "日期基准必须用 server.today()")
        self.assertNotIn("date('now')", dumped)
        self.assertNotIn('date("now")', dumped)
        self.assertNotIn("g('days')", dumped, "按题序列不接 days 窗口参数")
        self.assertIn("3659", dumped, "同样有 3660 天保护")
        self.assertIn("TREND_SEQ_MAX", {n.id for n in ast.walk(route) if isinstance(n, ast.Name)})
        sql = " ".join(n.value for n in ast.walk(route) if isinstance(n, ast.Constant) and isinstance(n.value, str))
        for keep in ("ROW_NUMBER() OVER (PARTITION BY it.qid",
                     "ORDER BY IFNULL(it.graded_at, gp.started), it.gid",
                     "IFNULL(gp.mode, '') NOT IN ('review','exam')",
                     "UNION ALL", "LEFT JOIN qdb.questions",
                     "UPPER(TRIM(it.choice)) = UPPER(TRIM(it.answer))",
                     "COALESCE(NULLIF(it.answered_at,''), it.graded_at)",
                     "ORDER BY a.ts, a.gat, a.gid, a.qid, a.ok"):
            self.assertIn(keep, sql, "按题序列必须复用 module-trend 的首答 / 模考口径")
        self.assertNotIn("BETWEEN ? AND ?", sql)

    def test_trend_modules_constant_and_order(self):
        got = _module_constant("TREND_MODULES")
        self.assertEqual(got, TREND_MODULES)
        self.assertEqual(len(got), 6)
        self.assertEqual(_module_constant("TREND_SEQ_MAX"), 50000)

    def test_release_notes_describe_current_build(self):
        notes = _release_notes()
        lines = [ln for ln in notes.split("\n") if ln.strip()]
        self.assertGreaterEqual(len(lines), 2, "至少一条正文 + 刷新提示")
        self.assertLessEqual(len(lines), 5)
        body, tail = lines[:-1], lines[-1]
        for ln in body:
            self.assertTrue(ln.startswith(("新增：", "优化：", "修复：")),
                            "正文每行必须以新增 / 优化 / 修复开头：%r" % ln[:12])
        self.assertTrue(any(ln.startswith("新增：") and "黑龙江省考" in ln for ln in body),
                        "公告必须说明 2024 黑龙江省考整卷录入")
        self.assertTrue(any(ln.startswith("修复：") and "资料分析" in ln and "勘误" in ln for ln in body),
                        "公告必须说明资料分析材料漏显修复与题目勘误")
        self.assertTrue(any(ln.startswith("优化：") and "考点" in ln for ln in body),
                        "公告必须说明分类与考点归类优化")
        self.assertEqual(tail, "刷新页面即可生效。")
        for leaked in ("server.py", "app.js", "style.css", "module-trend", "SQL", "ROW_NUMBER"):
            self.assertNotIn(leaked, notes, "公告只写用户可感知的变化")
        # 公告与 CHANGELOG 首段一致；历史构建的趋势说明也保留在日志里
        changelog = CHANGELOG_MD.read_text(encoding="utf-8")
        self.assertIn(notes.strip(), changelog, "CHANGELOG 必须收录与 APP_RELEASE_NOTES 一致的公告原文")
        self.assertIn("shixizhi-1.0.0-preview.20261224a", changelog)
        self.assertIn("shixizhi-1.0.0-preview.20261223a", changelog)
        self.assertIn("shixizhi-1.0.0-preview.20261223c", changelog)
        self.assertIn("shixizhi-1.0.0-preview.20261223b", changelog)
        self.assertIn("shixizhi-1.0.0-preview.20261221b", changelog)
        self.assertIn("shixizhi-1.0.0-preview.20261221a", changelog)
        self.assertIn("shixizhi-1.0.0-preview.20261220d", changelog)
        self.assertIn("shixizhi-1.0.0-preview.20261220a", changelog)
        self.assertIn("shixizhi-1.0.0-preview.20261218b", changelog)
        self.assertIn("shixizhi-1.0.0-preview.20261218a", changelog)
        self.assertIn("shixizhi-1.0.0-preview.20261217h", changelog)
        self.assertIn("## re1.3.2 — 2026-12-20", changelog)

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
        self.assertIn("const TREND_API = '/api/stats/module-trend';", js)
        self.assertIn("const TREND_RANGE_KEY = 'kg_trend_range';", js)
        self.assertIn("const TREND_FROM_KEY = 'kg_trend_from';", js)
        self.assertIn("const TREND_TO_KEY = 'kg_trend_to';", js)
        self.assertIn("const TREND_GRAN_KEY = 'kg_trend_gran';", js)
        self.assertIn("const TREND_GRAN_N_KEY = 'kg_trend_gran_n';", js)
        self.assertIn("const trendRequest = API(TREND_API).then(data => ({ data }), error => ({ error }));", js)
        self.assertIn("bindTrendCard(app.querySelector('#folio-trend'), trendRequest);", js)
        totals_at = js.index('id="folio-totals-title"')
        trend_at = js.index('id="folio-trend"')
        workgrid_end = js.index("      </div>\n      ${encHtml(enc.items)}")
        self.assertLess(totals_at, trend_at)
        self.assertLess(trend_at, workgrid_end)
        for part in ('<div class="tr-list" id="viz-list" role="listbox"',
                     'id="viz-range"',
                     'id="viz-gran"',
                     'id="viz-range-custom" hidden',
                     'id="viz-gran-custom" hidden',
                     'id="viz-from"',
                     'id="viz-to"',
                     'id="viz-gran-n"',
                     'id="viz-range-text"',
                     'id="viz-top"',
                     'id="viz-foot"',
                     '<div class="tr-canvas"></div>',
                     'id="viz-trend-live"',
                     'id="viz-trend-table"',
                     '<div class="tr-tip" aria-hidden="true" hidden></div>',
                     'data-range="all">全部</button>',
                     'data-range="month">本月</button>',
                     'data-range="custom">自定义</button>',
                     'data-gran="1">按日</button>',
                     'data-gran="3">3 天</button>',
                     'data-gran="7">7 天</button>',
                     'data-gran="custom">自定义</button>',
                     '>各模块正确率趋势</h2>',
                     '首答口径 · 点击左侧模块切换查看',
                     '正在统计各模块正确率…',
                     '所选时间范围还没有作答记录',
                     '该模块在所选时间范围内无作答',
                     '暂时无法加载正确率趋势。',
                     '正在重新加载正确率趋势。',
                     '当前查看 · ',
                     '近 7 天 <b>',
                     '累计 <b>'):
            self.assertIn(part, js)
        # 旧固定 30 天口径必须清干净
        self.assertNotIn("?days=30", js)
        self.assertNotIn("TREND_DAYS", js)
        self.assertNotIn("TREND_GRAN_NAME", js)

    def test_q_granularity_wiring(self):
        """按题粒度：常量 / 偏好键 / 模板骨架 / 懒加载接线（序列接口只在需要时请求一次）。"""
        js = APP_JS.read_text(encoding="utf-8")
        for keep in ("const TREND_SEQ_API = '/api/stats/module-trend-seq';",
                     "const TREND_QN_KEY = 'kg_trend_qn';",
                     "const TREND_QN_DEFAULT = 20;",
                     "const TREND_QN_MIN = 5;",
                     "const TREND_QN_MAX = 100;",
                     "const TREND_SEQ_MAX = 50000;"):
            self.assertIn(keep, js)
        for part in ('data-gran="q">按题</button>',
                     'id="viz-q-opts" hidden',
                     'class="seg seg-sm" role="group" aria-label="每几题一组" id="viz-q-presets"',
                     'data-q="10">10 题</button>',
                     'data-q="15">15 题</button>',
                     'data-q="20">20 题</button>',
                     'data-q="30">30 题</button>',
                     'id="viz-q-n" min="5" max="100" step="1"',
                     '自定义 每 ',
                     '题一组</label>',
                     '<span class="tr-opt-hint">5–100 题</span>',
                     '正在加载按题分组数据…',
                     "'按题分组：每 ' + S.qn + ' 题一组，共 ' + chartCount() + ' 个图点。'"):
            self.assertIn(part, js)
        # 「按题」排在 7 天之后、自定义之前
        at7 = js.index('data-gran="7">7 天</button>')
        atq = js.index('data-gran="q">按题</button>')
        atc = js.index('data-gran="custom">自定义</button>')
        self.assertLess(at7, atq)
        self.assertLess(atq, atc)
        # 序列接口只在一处请求（懒加载）；主数据仍只来自 /api/stats/module-trend
        self.assertEqual(js.count("API(TREND_SEQ_API)"), 1, "序列接口只能懒加载一次")
        self.assertIn("const trendRequest = API(TREND_API).then(data => ({ data }), error => ({ error }));", js)
        self.assertNotIn("trendRequest = API(TREND_SEQ_API)", js, "初始加载不得直接请求按题序列")
        self.assertIn("function loadSeq() {", js)
        self.assertIn("if (needSeq()) { loadSeq(); return; }", js, "切到按题且无缓存时才触发懒加载")
        self.assertIn("if (needSeq()) { loadSeq(); return; }      // 按题粒度", js)
        # 失败重试：主数据在时不重拉主数据
        self.assertIn("function retry() {", js)
        self.assertIn("else if (needSeq()) loadSeq();", js)
        self.assertIn("if (err.status === 401 || err.viewasExpired) return;", js)
        self.assertIn("if (!root.isConnected) return;", js)

    def test_css_contract(self):
        css = APP_CSS.read_text(encoding="utf-8")
        for keep in ("--viz-cat-1: oklch(58% 0.108 253);", "--viz-cat-6: oklch(48% 0.120 28);",
                     "--viz-cat-1: oklch(76.6% 0.112 253);",
                     'html[data-palette="green-2"]', '--brand:oklch(45% 0.082 155)',
                     'html[data-theme="dark"][data-palette="gray-3"]', "--on-brand", "--ok-bg:", "--acc-4:",
                     ".tr-line{fill:none;stroke:var(--c);stroke-width:2.2;",
                     ".tr-dot{fill:var(--c);stroke:var(--surface);stroke-width:1.8}",
                     ".tr-cross{stroke:var(--viz-cross);stroke-width:1;stroke-dasharray:3 3}",
                     ".tr-body{display:grid;grid-template-columns:236px minmax(0,1fr);",
                     ".tr-tip{position:absolute;z-index:5;pointer-events:none;min-width:118px;",
                     ".tr-empty[hidden]{display:none}",
                     "@media (max-width:820px){\n  .folio-trend{padding:12px 12px 11px}\n  .tr-body{grid-template-columns:1fr}",
                     ".tr-card.is-error .tr-list,.tr-card.is-error .tr-top,.tr-card.is-error .tr-foot{display:none}"):
            self.assertIn(keep, css)
        for gone in (".viz-tip{position:absolute", ".viz-legend{display:grid", ".viz-line{fill:none",
                     ":where([data-palette=", "--swatch-dark:oklch(32%"):
            self.assertNotIn(gone, css, "旧折线卡样式应清理干净")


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
    -- ① 全部时间里首答仍只认最早一次：11-10 首答对，12-10 重做不得重复计
    ('g1', 'qA',  'B', 'B', '2026-11-10T10:00:00', NULL, 0),
    ('g1', 'qA',  'A', 'B', '2026-12-10T10:00:00', NULL, 0),
    -- ② 首答 = 全局最早「有效」作答：11-10 那次没选选项不进候选，12-05 才是首答
    ('g1', 'qA2', '',  'B', '2026-11-10T10:05:00', NULL, 0),
    ('g1', 'qA2', 'B', 'B', '2026-12-05T10:05:00', NULL, 0),
    -- ②b 更早的无效行（11-01 空选项）不能把「全部时间」的起点拉到 11-01
    ('g1', 'qA2', '',  'B', '2026-11-01T10:00:00', NULL, 0),
    -- ③ 模块名两端带空格 → TRIM 后归判断推理；11-18 23:59 归 11-18
    ('g1', 'qM',  'A', 'A', '2026-11-18T23:59:00', NULL, 0),
    -- ④ 11-17 的首答也进全部时间（不再有 30 天窗口抛掉旧题）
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

# 夹具全部时间窗口：11-10..12-17 共 38 天（11 月 21 天 + 12 月 17 天）
ALL_DATES = [(datetime.date(2026, 11, 10) + datetime.timedelta(days=i)).isoformat() for i in range(38)]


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

    def run_route(self, token="good", days=None, today=TODAY):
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
        self.assertEqual(p["from"], FIRST, "全部时间从最早有效作答日开始（11-01 的无效空选项行不算）")
        self.assertEqual(p["to"], TODAY)
        self.assertEqual(p["dates"], ALL_DATES)
        self.assertEqual(len(p["dates"]), 38)
        self.assertEqual([m["m"] for m in p["modules"]], list(TREND_MODULES))
        for m in p["modules"]:
            self.assertEqual(set(m.keys()), {"m", "n", "c", "counts", "hits"}, "不得再返回 total / acc")
            self.assertEqual(len(m["counts"]), len(ALL_DATES))
            self.assertEqual(len(m["hits"]), len(ALL_DATES))
            for arr in (m["counts"], m["hits"]):
                self.assertTrue(all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in arr))
            self.assertEqual(m["n"], sum(m["counts"]), "n 必须等于 Σcounts")
            self.assertEqual(m["c"], sum(m["hits"]), "c 必须等于 Σhits")
            self.assertTrue(all(h <= n for h, n in zip(m["hits"], m["counts"])), "hits 不能超过 counts")
        self.assertEqual(sent["params"], ("u1", "u1"), "只按 uid 查两次，不再带日期窗口参数")

    def test_sql_is_first_answer_union_without_window(self):
        sql = self.run_route()["sql"]
        self.assertIn("ROW_NUMBER() OVER (PARTITION BY it.qid", sql)
        self.assertIn("ORDER BY IFNULL(it.graded_at, gp.started), it.gid", sql)
        self.assertIn("IFNULL(gp.mode, '') NOT IN ('review','exam')", sql)
        self.assertIn("UNION ALL", sql)
        self.assertIn("LEFT JOIN qdb.questions", sql)
        self.assertIn("UPPER(TRIM(it.choice)) = UPPER(TRIM(it.answer))", sql)
        self.assertNotIn("BETWEEN ? AND ?", sql, "接口返回全部时间，不再按日期窗口过滤")

    # ---- 口径
    def test_first_answer_dedup_all_time(self):
        p = self.run_route()["payload"]
        by = {m["m"]: m for m in p["modules"]}
        jl = by["判断推理"]
        # qA(11-10 对) + qA2(12-05 首答对) + qM(11-18 对) + qB(11-17 对) + qT(12-08 对) + qMn(12-12 错)
        # qA 12-10 重做不计；qK dropped=1 / qL 未判分 不计
        self.assertEqual((jl["n"], jl["c"]), (6, 5), jl)
        for d, n, c in (("2026-11-10", 1, 1), ("2026-11-17", 1, 1), ("2026-11-18", 1, 1),
                        ("2026-12-05", 1, 1), ("2026-12-08", 1, 1), ("2026-12-12", 1, 0)):
            self.assertEqual((jl["counts"][ALL_DATES.index(d)], jl["hits"][ALL_DATES.index(d)]), (n, c), d)
        self.assertEqual(jl["counts"][ALL_DATES.index("2026-12-10")], 0, "同题重做不得算成首答")
        self.assertEqual(jl["counts"][ALL_DATES.index("2026-12-04")], 0, "dropped=1 不计")

    def test_exam_rows_not_deduped_and_dated_by_answered_at(self):
        p = self.run_route()["payload"]
        by = {m["m"]: m for m in p["modules"]}
        yy = by["言语理解与表达"]
        # qD(answered 12-01 跨日 → 归 12-01 且对) + qD 重答(12-03 错) + qE(answered 空 → 归 graded 12-02 错)
        # + qF(普通练习 12-03 错)；qC 空 choice / qEc 纯空格 choice / qEd 空 answer → 均不计
        self.assertEqual((yy["n"], yy["c"]), (4, 1), yy)
        self.assertEqual(yy["counts"][ALL_DATES.index("2026-12-01")], 1)
        self.assertEqual(yy["hits"][ALL_DATES.index("2026-12-01")], 1)
        self.assertEqual(yy["counts"][ALL_DATES.index("2026-12-02")], 1)
        self.assertEqual(yy["hits"][ALL_DATES.index("2026-12-02")], 0)
        self.assertEqual(yy["counts"][ALL_DATES.index("2026-12-03")], 2, "模考同题再答不去重 + 普通练习各 1")
        self.assertEqual(yy["hits"][ALL_DATES.index("2026-12-03")], 0)

    def test_zero_percent_and_no_data_modules(self):
        p = self.run_route()["payload"]
        by = {m["m"]: m for m in p["modules"]}
        sl = by["数量关系"]
        self.assertEqual((sl["n"], sl["c"]), (2, 0), "全错是 0% 有效数据：n>0、c=0")
        self.assertEqual(sl["counts"][ALL_DATES.index("2026-12-04")], 2)
        self.assertEqual(sl["hits"][ALL_DATES.index("2026-12-04")], 0)
        for name in ("资料分析", "政治理论"):
            self.assertEqual((by[name]["n"], by[name]["c"]), (0, 0), name)
            self.assertEqual(by[name]["counts"], [0] * len(ALL_DATES))
            self.assertEqual(by[name]["hits"], [0] * len(ALL_DATES))

    def test_module_trim_and_excluded_unknown_missing(self):
        p = self.run_route()["payload"]
        by = {m["m"]: m for m in p["modules"]}
        # qM 的 module 是 ' 判断推理 '，TRIM 后必须落进「判断推理」
        self.assertEqual(by["判断推理"]["counts"][ALL_DATES.index("2026-11-18")], 1)
        # qG 缺题（LEFT JOIN 仍留在结果里）+ qH 空模块 + qI 六名之外 + qJ 纯空格 = 4
        self.assertEqual(p["excluded"], 4, "缺题/空模块/六名之外/空白模块都只进 excluded")
        # 六模块 Σn 合计 = 判断 6 + 言语 4 + 数量 2 + 常识 10（excluded 不混进线里）
        self.assertEqual(sum(m["n"] for m in p["modules"]), 6 + 4 + 2 + 10)

    def test_weighted_three_day_bucket_source(self):
        """常识判断 12-01 1/1 + 12-02 0/9：3 天桶是该桶 Σc/Σn = 1/10 = 10%，不是日均 50%。"""
        p = self.run_route()["payload"]
        by = {m["m"]: m for m in p["modules"]}
        cs = by["常识判断"]
        self.assertEqual((cs["n"], cs["c"]), (10, 1))
        self.assertEqual(cs["counts"][ALL_DATES.index("2026-12-01")], 1)
        self.assertEqual(cs["hits"][ALL_DATES.index("2026-12-01")], 1)
        self.assertEqual(cs["counts"][ALL_DATES.index("2026-12-02")], 9)
        self.assertEqual(cs["hits"][ALL_DATES.index("2026-12-02")], 0)

    def test_days_param_is_ignored(self):
        p0 = self.run_route()["payload"]
        for days in ("7", "30", "90", "999", "abc"):
            p = self.run_route(days=days)["payload"]
            self.assertEqual(p, p0, "days 参数不再影响全部时间窗口")

    def test_future_dates_clamped_to_today(self):
        self.con.execute("INSERT INTO qdb.questions VALUES(?,?)", ("qF2", "资料分析"))
        self.con.execute("INSERT INTO practice_groups VALUES(?,?,?,?)",
                         ("g8", "u1", "exam", "2026-12-20T09:00:00"))
        self.con.execute("INSERT INTO practice_items VALUES(?,?,?,?,?,?,?)",
                         ("g8", "qF2", "B", "A", "2026-12-25T10:00:00", "2026-12-25T09:50:00", 0))
        p = self.run_route()["payload"]
        self.assertEqual(p["to"], TODAY, "未来日期不得把响应终点推到今天之后")
        by = {m["m"]: m for m in p["modules"]}
        zl = by["资料分析"]
        self.assertEqual((zl["n"], zl["c"]), (1, 0))
        self.assertEqual(zl["counts"][-1], 1, "未来日期夹回今天")

    def test_new_account_all_zero(self):
        p = self.run_route(token="empty")["payload"]
        self.assertEqual(p["from"], TODAY)
        self.assertEqual(p["to"], TODAY)
        self.assertEqual(p["dates"], [TODAY])
        self.assertEqual([m["m"] for m in p["modules"]], list(TREND_MODULES))
        for m in p["modules"]:
            self.assertEqual((m["n"], m["c"]), (0, 0))
            self.assertEqual(m["counts"], [0])
            self.assertEqual(m["hits"], [0])
        self.assertEqual(p["excluded"], 0)

    def test_bad_token_raises_unauthorized(self):
        with self.assertRaises(_Unauthorized):
            self.run_route(token="bad")


class TrendSeqQueryTest(unittest.TestCase):
    """按题序列接口（/api/stats/module-trend-seq）：同一夹具下与 module-trend 同窗口同口径，
    只是输出每题 [dayIndex, ok]。"""

    def setUp(self):
        self.con = sqlite3.connect(":memory:")
        self.con.row_factory = sqlite3.Row
        self.con.executescript(SCHEMA_SQL)
        for i in range(2, 11):
            qid = "qS%d" % i
            self.con.execute("INSERT INTO qdb.questions VALUES(?,?)", (qid, "常识判断"))
            self.con.execute("INSERT INTO practice_items VALUES(?,?,?,?,?,?,?)",
                             ("g1", qid, "B", "A", "2026-12-02T09:%02d:00" % i, None, 0))

    def tearDown(self):
        self.con.close()

    def run_route(self, route=SEQ_ROUTE, token="good", today=TODAY, seq_max=None):
        node = _path_if(_api_func(), route)
        self.assertIsNotNone(node, "api() 顶层没有 %s 分支" % route)
        args = ast.parse("def _f():\n    pass\n").body[0].args
        fn = ast.FunctionDef(name="_route", args=args, body=[node], decorator_list=[])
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
            "need_uid": need_uid,
            "TREND_MODULES": _module_constant("TREND_MODULES"),
            "TREND_SEQ_MAX": _module_constant("TREND_SEQ_MAX") if seq_max is None else seq_max,
            "q_all": q_all,
            "self": FakeSelf(),
            "path": route,
            "g": lambda k: {"token": token}.get(k),
            "Unauthorized": _Unauthorized,
        }
        exec(compile(module, str(SERVER_PY), "exec"), ns)
        ns["_route"]()
        return sent

    def seq(self, **kw):
        return self.run_route(**kw)["payload"]

    def trend(self, **kw):
        return self.run_route(route=ROUTE, **kw)["payload"]

    # ---- 形状与窗口
    def test_shape_and_window_match_module_trend(self):
        sent = self.run_route()
        self.assertEqual(sent["status"], 200)
        p = sent["payload"]
        self.assertEqual(set(p.keys()), {"from", "to", "dates", "modules", "excluded"})
        self.assertEqual(p["from"], FIRST, "窗口起点与 module-trend 同为最早有效作答日")
        self.assertEqual(p["to"], TODAY)
        self.assertEqual(p["dates"], ALL_DATES)
        self.assertEqual([m["m"] for m in p["modules"]], list(TREND_MODULES))
        for m in p["modules"]:
            self.assertEqual(set(m.keys()), {"m", "seq"}, "只返回模块名与题序，不得夹带 acc / total")
            for pair in m["seq"]:
                self.assertEqual(len(pair), 2)
                self.assertIsInstance(pair[0], int)
                self.assertTrue(0 <= pair[0] < len(ALL_DATES), "dayIndex 必须落在 dates 下标内")
                self.assertIn(pair[1], (0, 1), "ok 只能是 0 / 1 的整数")
                self.assertNotIsInstance(pair[1], bool)
            idxs = [pair[0] for pair in m["seq"]]
            self.assertEqual(idxs, sorted(idxs), "同模块按天非降序（作答时间升序）")
        self.assertEqual(sent["params"], ("u1", "u1"), "只按 uid 查两次，不带日期窗口参数")

    def test_seq_totals_match_module_trend(self):
        """同窗口下逐模块 len(seq) == n、Σok == c。"""
        p, t = self.seq(), self.trend()
        self.assertEqual((p["from"], p["to"], p["dates"]), (t["from"], t["to"], t["dates"]))
        for got, want in zip(p["modules"], t["modules"]):
            self.assertEqual(got["m"], want["m"])
            self.assertEqual(len(got["seq"]), want["n"], "%s 的题序条数必须等于已判分题数" % want["m"])
            self.assertEqual(sum(x[1] for x in got["seq"]), want["c"], "%s 的答对数必须等于 hits 合计" % want["m"])
        by = {m["m"]: len(m["seq"]) for m in p["modules"]}
        self.assertEqual(by, {"判断推理": 6, "言语理解与表达": 4, "数量关系": 2,
                              "资料分析": 0, "常识判断": 10, "政治理论": 0})

    # ---- 口径
    def test_first_answer_dedup_and_exam_rows(self):
        p = self.seq()
        by = {m["m"]: m["seq"] for m in p["modules"]}
        at = ALL_DATES.index
        self.assertEqual(by["判断推理"], [
            [at("2026-11-10"), 1],      # qA 首答（12-10 的重做不计）
            [at("2026-11-17"), 1],      # qB
            [at("2026-11-18"), 1],      # qM（module 带空格 → TRIM 后归判断推理）
            [at("2026-12-05"), 1],      # qA2 首答（11-01 / 11-10 两次空选项无效）
            [at("2026-12-08"), 1],      # qT 同日同题按 gid 破平，只认 g1
            [at("2026-12-12"), 0],      # qMn（mode 为 NULL 的组按普通练习计）
        ], "首答只认全历史最早一次有效作答；dropped / 未判分 / 空选项不进序列")
        self.assertEqual(by["言语理解与表达"], [
            [at("2026-12-01"), 1],      # 模考 qD 按 answered_at 归日
            [at("2026-12-02"), 0],      # 模考 qE answered_at 空 → 退回 graded_at
            [at("2026-12-03"), 0],      # 模考 qD 同题再答（不去重）
            [at("2026-12-03"), 0],      # 普通练习 qF
        ], "模考不去重、按 answered_at 归日；空 choice / 空 answer 不进序列")
        self.assertEqual(by["数量关系"], [[at("2026-12-04"), 0], [at("2026-12-04"), 0]], "全错是 0 的有效样本")
        self.assertEqual(by["常识判断"][0], [at("2026-12-01"), 1])
        self.assertEqual(by["常识判断"][1:], [[at("2026-12-02"), 0]] * 9)
        self.assertEqual(by["资料分析"], [], "无作答模块返回空序列")
        self.assertEqual(by["政治理论"], [], "复习组不进趋势口径")

    def test_module_trim_and_excluded(self):
        p = self.seq()
        by = {m["m"]: m["seq"] for m in p["modules"]}
        self.assertIn([ALL_DATES.index("2026-11-18"), 1], by["判断推理"])
        # qG 缺题 + qH 空模块 + qI 六名之外 + qJ 纯空格 = 4 条不进序列，只计入 excluded
        self.assertEqual(p["excluded"], 4)
        self.assertEqual(sum(len(m["seq"]) for m in p["modules"]), 6 + 4 + 2 + 0 + 10 + 0)

    def test_seq_order_is_stable_within_same_day(self):
        """同一天内按作答时间升序；同题同日多次只取最早一次首答。"""
        self.con.execute("INSERT INTO qdb.questions VALUES(?,?)", ("qS11", "常识判断"))
        for graded in ("2026-12-02T08:00:00", "2026-12-02T07:00:00"):
            self.con.execute("INSERT INTO practice_items VALUES(?,?,?,?,?,?,?)",
                             ("g1", "qS11", "A", "A", graded, None, 0))
        seq = {m["m"]: m["seq"] for m in self.seq()["modules"]}["常识判断"]
        d1, d2 = ALL_DATES.index("2026-12-01"), ALL_DATES.index("2026-12-02")
        self.assertEqual(seq[0], [d1, 1], "12-01 的 qS1 排在最前")
        self.assertEqual(seq[1], [d2, 1], "同日按作答时间升序：07:00 的 qS11 首答排在同日最前")
        self.assertEqual(seq[2:], [[d2, 0]] * 9, "其余 9 题按 graded_at 升序")
        self.assertEqual(len(seq), 11, "qS11 同一题的第二次作答不得重复计")

    def test_future_dates_clamped_to_today(self):
        self.con.execute("INSERT INTO qdb.questions VALUES(?,?)", ("qF2", "资料分析"))
        self.con.execute("INSERT INTO practice_groups VALUES(?,?,?,?)",
                         ("g8", "u1", "exam", "2026-12-20T09:00:00"))
        self.con.execute("INSERT INTO practice_items VALUES(?,?,?,?,?,?,?)",
                         ("g8", "qF2", "B", "A", "2026-12-25T10:00:00", "2026-12-25T09:50:00", 0))
        p = self.seq()
        self.assertEqual(p["to"], TODAY)
        self.assertEqual(p["dates"][-1], TODAY)
        zl = {m["m"]: m["seq"] for m in p["modules"]}["资料分析"]
        self.assertEqual(zl, [[len(ALL_DATES) - 1, 0]], "未来日期夹回今天")

    def test_empty_account_and_bad_token(self):
        p = self.seq(token="empty")
        self.assertEqual(p["from"], TODAY)
        self.assertEqual(p["to"], TODAY)
        self.assertEqual(p["dates"], [TODAY])
        self.assertEqual([m["m"] for m in p["modules"]], list(TREND_MODULES))
        for m in p["modules"]:
            self.assertEqual(m["seq"], [])
        self.assertEqual(p["excluded"], 0)
        with self.assertRaises(_Unauthorized):
            self.run_route(token="bad")

    def test_seq_max_keeps_latest(self):
        """超过 TREND_SEQ_MAX 时只保留最近的作答（不改变窗口、不产生脏数据）。"""
        p = self.seq(seq_max=2)
        jl = {m["m"]: m["seq"] for m in p["modules"]}["判断推理"]
        at = ALL_DATES.index
        self.assertEqual(jl, [[at("2026-12-08"), 1], [at("2026-12-12"), 0]], "超长截断保留最新的一段")

    def test_days_param_ignored(self):
        """按题接口同样不接受 days 窗口参数（与 module-trend 一致）：只读 token。"""
        route = _path_if(_api_func(), SEQ_ROUTE)
        reads = [n for n in ast.walk(route) if isinstance(n, ast.Call)
                 and isinstance(n.func, ast.Name) and n.func.id == "g"]
        self.assertEqual(len(reads), 1, "整个分支只读一次请求参数")
        self.assertEqual([a.value for a in reads[0].args if isinstance(a, ast.Constant)], ["token"])


# --------------------------------------------------------------------------- c) 前端纯函数
FUNCS = [
    "isoMD", "trendPct", "trendDateList", "trendSlice", "trendRangeBounds", "trendBuckets",
    "trendTipTitle", "trendSpokenDate", "trendReadRange", "trendSaveRange", "trendReadDate",
    "trendSaveDate", "trendReadGranMode", "trendSaveGranMode", "trendReadGranN", "trendSaveGranN",
    "trendNormQn", "trendReadQn", "trendSaveQn",
    "trendGranDays", "trendRank", "trendRecent", "trendValid", "trendMods", "trendCatClass",
    "trendSeqValid", "trendSeqMods", "trendQBuckets", "trendQBucketsFor", "trendQLabel",
    "trendQTipTitle", "trendQLiveHead", "trendQTableHtml",
    "trendPlaceTip", "trendTipHtml", "trendLiveText", "trendSummary", "trendTableHtml",
    "trendSmoothPath", "trendFrameSvg", "trendDrawSvg",
]


def js_function(src, name):
    """按名字抠出 app.js 里的顶层 function（花括号配对；这些函数体内字符串不含不成对花括号）。"""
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
const TREND_RANGE_KEY = 'kg_trend_range';
const TREND_FROM_KEY = 'kg_trend_from';
const TREND_TO_KEY = 'kg_trend_to';
const TREND_GRAN_KEY = 'kg_trend_gran';
const TREND_GRAN_N_KEY = 'kg_trend_gran_n';
const TREND_GRAN_MIN = 2;
const TREND_GRAN_MAX = 31;
const TREND_QN_KEY = 'kg_trend_qn';
const TREND_QN_DEFAULT = 20;
const TREND_QN_MIN = 5;
const TREND_QN_MAX = 100;
const TREND_SEQ_MAX = 50000;
const TREND_MOD_NAMES = ['判断推理', '言语理解与表达', '数量关系', '资料分析', '常识判断', '政治理论'];
const TREND_PL = 38;
const TREND_DOT_MAX = 45;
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
// 2 数量关系 = 只有 idx10 一次 1/2；3 资料分析 = 30 天无数据；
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

// 原始响应形状（全部时间：dates + MODS）
const DATA = () => ({
  from: dates[0], to: dates[29], dates: dates.slice(),
  modules: MODS.map(x => ({ m: x.m, n: x.n, c: x.c, counts: x.counts.slice(), hits: x.hits.slice() })),
  excluded: 4,
});

// ---- trendPct 唯一舍入入口
const PCT_CASES = [[8, 11], [2, 3], [3, 4], [0, 3], [1, 1], [0, 0], [1, 16], [1, 2000], [1999, 2000],
  [1, 3], [3, 3], [5, 5], [29, 30], [72, 81], [1, 10], [2, 0], [3, -1], [-2, 3], [0, 5]];
OUT.pct = PCT_CASES.map(v => trendPct(v[0], v[1]));
OUT.isoMD = [isoMD('2026-01-03'), isoMD('2026-12-09'), isoMD('2026-12-17')];
OUT.spoken = [trendSpokenDate('2026-12-17'), trendSpokenDate('2026-01-03')];

// ---- 日期序列 / 切片 / 范围解析
OUT.dateList = [
  trendDateList('2026-11-18', '2026-12-17').length,
  trendDateList('2026-12-17', '2026-12-17'),
  trendDateList('2026-12-17', '2026-12-01'),
  trendDateList('2026/11/18', '2026-12-17'),
  trendDateList('', '2026-12-17'),
  trendDateList('2026-11-18', '2026-12-17')[0],
  trendDateList('2026-11-18', '2026-12-17')[29],
];
const data = DATA();
const sumN = mod => mod.counts.reduce((a, v) => a + v, 0);
const sumC = mod => mod.hits.reduce((a, v) => a + v, 0);
const sliceAll = trendSlice(data, '2026-11-18', '2026-12-17');
const sliceMonth = trendSlice(data, '2026-12-01', '2026-12-17');
const slicePad = trendSlice(data, '2026-11-10', '2026-12-17');
const sliceCustom = trendSlice(data, '2026-12-01', '2026-12-05');
OUT.slice = {
  all: [sliceAll.dates.length, sliceAll.from, sliceAll.to, sliceAll.modules.map(x => [x.n, x.c])],
  month: [sliceMonth.dates.length, sliceMonth.from, sliceMonth.to, sliceMonth.modules.map(x => [x.n, x.c])],
  monthConsistent: sliceMonth.modules.every(x => x.n === sumN(x) && x.c === sumC(x)),
  pad: [slicePad.dates.length, slicePad.from, slicePad.to, slicePad.dates[0],
        slicePad.modules.map(x => [x.n, x.c]), slicePad.modules[0].counts.slice(0, 9), slicePad.modules[0].hits.slice(0, 9)],
  custom: [sliceCustom.dates.length, sliceCustom.from, sliceCustom.to, sliceCustom.modules.map(x => [x.n, x.c])],
};
const bnd = (k, a, b) => trendRangeBounds(data, k, a, b);
OUT.bounds = {
  all: bnd('all'),
  month: bnd('month'),
  monthJan: trendRangeBounds({ from: '2025-12-01', to: '2026-01-05', dates: [] }, 'month'),
  custom: bnd('custom', '2026-12-10', '2026-12-05'),
  customClamp: bnd('custom', '2026-01-01', '2027-01-01'),
  customInvalid: bnd('custom', 'bad', ''),
  customTail: bnd('custom', '2026-12-15', '2026-12-20'),
  customEmpty: bnd('custom', '', ''),
};

// ---- 分桶（1 天 / 3 天 / 7 天 / 自定义 5 天 / 超过跨度 31 天）
const b1 = trendBuckets(MODS, dates, 1), b3 = trendBuckets(MODS, dates, 3),
  b7 = trendBuckets(MODS, dates, 7), b5 = trendBuckets(MODS, dates, 5), b31 = trendBuckets(MODS, dates, 31);
OUT.bucketCounts = [b1.length, b3.length, b7.length, b5.length, b31.length];
OUT.b1First = { a: b1[0].a, b: b1[0].b, days: b1[0].days, label: b1[0].label, end: b1[0].end };
OUT.b3First = { a: b3[0].a, b: b3[0].b, days: b3[0].days, label: b3[0].label };
OUT.b3Last = { a: b3[9].a, b: b3[9].b, days: b3[9].days, label: b3[9].label };
OUT.b7First = { a: b7[0].a, b: b7[0].b, days: b7[0].days, label: b7[0].label, end: b7[0].end };
OUT.b7Last = { a: b7[4].a, b: b7[4].b, days: b7[4].days, label: b7[4].label, end: b7[4].end };
OUT.b5First = { a: b5[0].a, b: b5[0].b, days: b5[0].days, label: b5[0].label };
OUT.b5Last = { a: b5[5].a, b: b5[5].b, days: b5[5].days, label: b5[5].label };
OUT.b31 = { a: b31[0].a, b: b31[0].b, days: b31[0].days, label: b31[0].label };
OUT.b1_0_vals = b1[0].vals;
OUT.b1_10_shuliang = b1[10].vals[2];
OUT.b1_13 = b1[13].vals;
OUT.b3_4_common = b3[4].vals[4];
OUT.b7_2_common = b7[2].vals[4];
OUT.b3_4_title = trendTipTitle(b3[4], dates);
OUT.nullOnlyWhenZero = [b1, b3, b7, b5].every(bs => bs.every(bk => MODS.every((x, si) => {
  let n = 0; for (let i = bk.a; i <= bk.b; i++) n += x.counts[i];
  const v = bk.vals[si];
  return (v === null) === (n === 0) && (v === null || (v.n === n && typeof v.c === 'number'));
})));
OUT.sumByGran = [b1, b3, b7, b5].map(bs => MODS.map((x, si) => {
  const n = bs.reduce((acc, bk) => acc + (bk.vals[si] ? bk.vals[si].n : 0), 0);
  const c = bs.reduce((acc, bk) => acc + (bk.vals[si] ? bk.vals[si].c : 0), 0);
  return [n, c];
}));

// ---- 排行 / 近 7 天
OUT.rankAll = trendRank(MODS).map(x => [x.idx, x.m, x.rate == null ? null : Math.round(x.rate * 10000) / 10000]);
OUT.rankMonth = trendRank(trendMods(sliceMonth)).map(x => x.idx);
OUT.rankTie = trendRank([
  { m: 'A', n: 2, c: 1 }, { m: 'B', n: 4, c: 2 }, { m: 'C', n: 0, c: 0 }, { m: 'D', n: 3, c: 0 },
]).map(x => [x.m, x.rate]);
OUT.recent7 = [
  trendRecent(sliceAll.modules[0], 7),
  trendRecent(sliceAll.modules[1], 7),
  trendRecent(sliceAll.modules[4], 7),
  trendRecent(sliceMonth.modules[1], 7),
  trendRecent(sliceAll.modules[3], 7),
];

// ---- 校验（严格）
const GOOD = DATA;
const mut = fn => { const d = GOOD(); fn(d); return trendValid(d); };
const dropDay = (d, k) => {
  d.dates.splice(k, 1);
  d.from = d.dates[0]; d.to = d.dates[d.dates.length - 1];
  d.modules.forEach(x => {
    x.counts.splice(k, 1); x.hits.splice(k, 1);
    x.n = x.counts.reduce((a, v) => a + v, 0); x.c = x.hits.reduce((a, v) => a + v, 0);
  });
};
const reCount = (d, fn) => { d.modules.forEach(x => { fn(x); x.n = x.counts.reduce((a, v) => a + v, 0); x.c = x.hits.reduce((a, v) => a + v, 0); }); };
OUT.valid = [
  trendValid(GOOD()),                                                   // 0 合法
  trendValid(null),                                                     // 1
  trendValid({ dates: dates.slice(), modules: MODS.map(x => ({ m: x.m, total: x.n, counts: x.counts })) }), // 2 旧做题量形状
  mut(d => { d.modules[0].m = '推理判断'; }),                            // 3 模块名错
  mut(d => { d.modules.reverse(); }),                                   // 4 模块顺序错
  mut(d => dropDay(d, 5)),                                              // 5 中间缺一天（不连续）
  mut(d => { d.modules[0].hits[0] = 99; d.modules[0].n = 0; }),         // 6 hits > counts（n 故意不匹配，仍失败）
  mut(d => { d.modules[0].n += 1; }),                                   // 7 n !== Σcounts
  mut(d => { d.modules[0].c += 1; }),                                   // 8 c !== Σhits
  mut(d => { d.modules[0].counts[0] = 1.5; reCount(d, x => { }); }),    // 9 非整数
  mut(d => { d.dates[0] = '2026/11/18'; d.from = '2026/11/18'; }),      // 10 日期格式
  mut(d => { d.from = '2026-11-19'; }),                                 // 11 from 与 dates 不一致
  mut(d => { d.modules.pop(); }),                                       // 12 少于 6 个模块
  mut(d => { d.modules[0].counts[1] = null; d.modules[0].n -= 1; }),    // 13 counts 里有 null
  mut(d => { d.modules[0].hits[1] = d.modules[0].counts[1] + 1; }),     // 14 单日 hits > counts
  mut(d => { d.dates = []; d.from = ''; d.to = ''; }),                  // 15 空日期
  mut(d => { d.dates[29] = d.dates[28]; d.to = d.dates[29]; }),         // 16 末日重复（不递增/不连续）
];
const good = GOOD();
const norm = trendMods(good);
OUT.modsShape = norm.map(x => ({ m: x.m, n: x.n, c: x.c, len: x.counts.length, hlen: x.hits.length }));
OUT.modsCopies = norm[0].counts !== good.modules[0].counts && norm[0].hits !== good.modules[0].hits;

// ---- 文案
OUT.tip = trendTipHtml(b1[13], 0, MODS[0].m, dates);
OUT.tipNull = trendTipHtml(b1[13], 3, MODS[3].m, dates);
OUT.tipAgg = trendTipHtml(b3[4], 4, MODS[4].m, dates);
OUT.liveSingle = trendLiveText(b1[13], 0, MODS[0].m, dates);
OUT.liveAgg = trendLiveText(b3[4], 4, MODS[4].m, dates);
OUT.liveNull = trendLiveText(b1[13], 3, MODS[3].m, dates);
OUT.summary = trendSummary(MODS[0], '全部时间（11/18 – 12/17 · 30 天）');
OUT.summaryNull = trendSummary(MODS[3], '全部时间（11/18 – 12/17 · 30 天）');
OUT.table = trendTableHtml(b1, MODS, dates, '全部时间（11/18 – 12/17 · 30 天），', 1);
OUT.table3 = trendTableHtml(b3, MODS, dates, '全部时间（11/18 – 12/17 · 30 天），', 3);
OUT.tableHuge = trendTableHtml(new Array(401).fill(b1[0]), MODS, dates, 'X，', 1);

// ---- SVG
const info = (r) => {
  if (!r) return null;
  const s = r.svg;
  const count = (re) => (s.match(re) || []).length;
  const ticks = [...s.matchAll(/<text class="tr-axis" x="([\d.]+)" y="([\d.]+)" text-anchor="end">([\d.]+%)<\/text>/g)];
  const xl = [...s.matchAll(/<text class="tr-axis" x="([\d.]+)" y="([\d.]+)" text-anchor="(start|middle|end)">([^<%]+)<\/text>/g)];
  const avgL = (s.match(/<text class="tr-avg-l"[^>]*>([^<]+)<\/text>/) || [])[1] || null;
  const bubT = (s.match(/<text class="tr-bub-t"[^>]*>([^<]+)<\/text>/) || [])[1] || null;
  const dots = [...s.matchAll(/<circle class="tr-dot[^"]*" cx="([\d.]+)" cy="([\d.]+)" r="([\d.]+)"/g)];
  return {
    empty: r.empty,
    geo: r.geo ? { W: r.geo.W, H: r.geo.H, x0: r.geo.x0, x1: r.geo.x1, y0: r.geo.y0, y1: r.geo.y1,
                   pitch: r.geo.pitch, narrow: r.geo.narrow } : null,
    viewBox: (s.match(/viewBox="([^"]+)"/) || [])[1],
    width: (s.match(/ width="([^"]+)"/) || [])[1],
    height: (s.match(/ height="([^"]+)"/) || [])[1],
    areas: count(/class="tr-area"/g),
    lines: count(/class="tr-line"/g),
    dots: count(/class="tr-dot[^"]*"/g),
    lastDots: count(/class="tr-dot is-last"/g),
    hiDots: count(/class="tr-dot is-hi"/g),
    rings: count(/class="tr-ring"/g),
    avgLine: count(/class="tr-avg"/g),
    avgL,
    bub: count(/class="tr-bub"/g),
    bubT,
    grid: count(/class="tr-grid/g),
    base: count(/class="tr-grid is-base"/g),
    ticks: ticks.map(m => [m[1], m[2], m[3]]),
    xlabels: xl.map(m => [m[3], m[4]]),
    tickX: ticks.map(m => m[1]),
    dotXYR: dots.map(m => [+m[1], +m[2], +m[3]]),
    cross: /class="tr-cross"/.test(s),
    hit: /class="tr-hit"/.test(s),
    bad: /NaN|undefined/.test(s),
    ariaHidden: /aria-hidden="true"/.test(s),
    svg: s,
  };
};
const mod = i => ({ c: MODS[i].c, n: MODS[i].n });
OUT.wide = info(trendDrawSvg(b1, 0, { W: 1048, total: mod(0), summary: 'S' }));
OUT.narrow = info(trendDrawSvg(b1, 0, { W: 310, total: mod(0), summary: 'S' }));
OUT.g3 = info(trendDrawSvg(b3, 0, { W: 1048, total: mod(0), summary: 'S' }));
OUT.g7 = info(trendDrawSvg(b7, 0, { W: 1048, total: mod(0), summary: 'S' }));
OUT.g3n = info(trendDrawSvg(b3, 0, { W: 310, total: mod(0), summary: 'S' }));
OUT.hi13 = info(trendDrawSvg(b1, 0, { W: 1048, hi: 13, total: mod(0), summary: 'S' }));
OUT.hiNull = info(trendDrawSvg(b1, 1, { W: 1048, hi: 0, total: mod(1), summary: 'S' }));
OUT.zeroMod = info(trendDrawSvg(b1, 3, { W: 1048, total: { c: 0, n: 0 }, summary: 'S' }));
OUT.allZero = info(trendDrawSvg(trendBuckets(MODS.map(x => ({ m: x.m, counts: x.counts.map(() => 0), hits: x.hits.map(() => 0), n: 0, c: 0 })), dates, 1), 0, { W: 1048, total: { c: 0, n: 0 }, summary: 'S' }));
OUT.frame = info({ svg: trendFrameSvg(1048), empty: false, geo: null });
OUT.frameNarrow = info({ svg: trendFrameSvg(310), empty: false, geo: null });
OUT.noWidth = trendDrawSvg(b1, 0, { W: 0, total: mod(0) });

// 稀疏模块（数量关系只有 idx10 一个点）：单点不画线、只画点 + 气泡
OUT.single = info(trendDrawSvg(b1, 2, { W: 1048, total: mod(2), summary: 'S' }));
// 全 0% 模块（政治理论）：贴基线 y1，照常画线有点
OUT.allZeroPct = info(trendDrawSvg(b1, 5, { W: 1048, total: mod(5), summary: 'S' }));

// 圆点随题量变大：2 天，1 题(100%) 与 100 题(50%)
const tinyMods = [{ m: '判断推理', counts: [1, 100], hits: [1, 50], n: 101, c: 51 }];
const tinyB = trendBuckets(tinyMods, ['2026-12-16', '2026-12-17'], 1);
OUT.tiny = info(trendDrawSvg(tinyB, 0, { W: 1048, total: { c: 51, n: 101 }, summary: 'S' }));
// 60 桶（> TREND_DOT_MAX）：不逐点画圆点，只标末点；悬停时额外补悬停点
const dates60 = []; for (let i = 0; i < 60; i++) dates60.push(new Date(Date.UTC(2026, 9, 19 + i)).toISOString().slice(0, 10));
const mod60 = [{ m: '判断推理', counts: dates60.map((_, i) => (i === 10 ? 1 : (i === 59 ? 4 : 1))),
                 hits: dates60.map((_, i) => (i === 10 ? 1 : (i === 59 ? 2 : 1))), n: 62, c: 62 - 2 }];
const b60 = trendBuckets(mod60, dates60, 1);
OUT.dense = info(trendDrawSvg(b60, 0, { W: 1048, total: { c: mod60[0].c, n: mod60[0].n }, summary: 'S' }));
OUT.denseHi = info(trendDrawSvg(b60, 0, { W: 1048, hi: 10, total: { c: mod60[0].c, n: mod60[0].n }, summary: 'S' }));
// 最高点气泡位置可能贴顶：y=100% 时 by 夹到 1
const topMods = [{ m: '判断推理', counts: [2, 2], hits: [2, 2], n: 4, c: 4 }];
const topB = trendBuckets(topMods, ['2026-12-16', '2026-12-17'], 1);
OUT.top100 = info(trendDrawSvg(topB, 0, { W: 1048, total: { c: 4, n: 4 }, summary: 'S' }));

// 平滑路径：单点空串；控制点 y 夹在 [y0, y1]，端点（锚点）保留极值
const sp = trendSmoothPath([{ x: 0, y: 0 }, { x: 10, y: 100 }, { x: 20, y: 0 }], 20, 80);
OUT.smooth = {
  single: trendSmoothPath([{ x: 1, y: 2 }], 20, 80),
  two: trendSmoothPath([{ x: 0, y: 40 }, { x: 10, y: 60 }], 20, 80),
  segs: [...sp.matchAll(/C([\d.]+),([\d.]+) ([\d.]+),([\d.]+) ([\d.]+),([\d.]+)/g)].map(m => m.slice(1).map(Number)),
};

// ---- tooltip 定位
const wideGeo = trendDrawSvg(b1, 0, { W: 1048, total: mod(0), summary: 'S' }).geo;
const narrowGeo = trendDrawSvg(b1, 0, { W: 310, total: mod(0), summary: 'S' }).geo;
const round3 = p => ({ left: Math.round(p.left * 1000) / 1000, top: Math.round(p.top * 1000) / 1000 });
OUT.place = {
  right: round3(trendPlaceTip(wideGeo, 0, 208, 150)),
  flip: round3(trendPlaceTip(wideGeo, 29, 208, 150)),
  narrowLast: round3(trendPlaceTip(narrowGeo, 29, 208, 120)),
  tallTop: round3(trendPlaceTip(narrowGeo, 29, 208, 170)),
  mid: round3(trendPlaceTip(wideGeo, 15, 208, 150)),
  midX: wideGeo.X(15),
};

// ---- 偏好记忆
_ls = {}; const p0 = [trendReadRange(), trendReadDate('kg_trend_from'), trendReadGranMode(), trendReadGranN()];
_ls = { kg_trend_range: 'month' }; const rMonth = trendReadRange();
_ls = { kg_trend_range: 'custom' }; const rCustom = trendReadRange();
_ls = { kg_trend_range: 'bad' }; const rBad = trendReadRange();
_ls = { kg_trend_from: '2026-12-05', kg_trend_to: 'bad' }; const rDates = [trendReadDate(TREND_FROM_KEY), trendReadDate(TREND_TO_KEY)];
_ls = { kg_trend_gran: '3' }; const g3v = trendReadGranMode();
_ls = { kg_trend_gran: '7' }; const g7v = trendReadGranMode();
_ls = { kg_trend_gran: 'custom' }; const gcv = trendReadGranMode();
_ls = { kg_trend_gran: '99' }; const gBad = trendReadGranMode();
_ls = { kg_trend_gran_n: '3' }; const n3 = trendReadGranN();
_ls = { kg_trend_gran_n: '99' }; const n99 = trendReadGranN();
_ls = { kg_trend_gran_n: '1' }; const n1 = trendReadGranN();
_ls = { kg_trend_gran_n: 'abc' }; const nAbc = trendReadGranN();
_ls = { kg_trend_gran_n: '2.6' }; const nRound = trendReadGranN();
_lsThrow = true; const tRead = [trendReadRange(), trendReadDate(TREND_FROM_KEY), trendReadGranMode(), trendReadGranN()];
trendSaveRange('month'); trendSaveDate(TREND_FROM_KEY, '2026-12-01'); trendSaveGranMode('custom'); trendSaveGranN(4);
_lsThrow = false;
_ls = {};
trendSaveRange('month'); trendSaveDate(TREND_FROM_KEY, '2026-12-01'); trendSaveDate(TREND_TO_KEY, '2026-12-09');
trendSaveGranMode('custom'); trendSaveGranN(4);
const saved = { range: _ls.kg_trend_range, from: _ls.kg_trend_from, to: _ls.kg_trend_to,
                gran: _ls.kg_trend_gran, n: _ls.kg_trend_gran_n };
OUT.prefs = { p0, rMonth, rCustom, rBad, rDates, g3v, g7v, gcv, gBad, n3, n99, n1, nAbc, nRound, tRead, saved };
OUT.granDays = [trendGranDays('custom', 3), trendGranDays('custom', 99), trendGranDays('custom', 1),
                trendGranDays('3', 5), trendGranDays('1', 7), trendGranDays('custom', 'abc')];
OUT.cat = [trendCatClass(0), trendCatClass(5), trendCatClass(6)];

// ---- 按题粒度（/api/stats/module-trend-seq + 本地按题分桶）
// 题序夹具与 DEFS 同源：每题 [dayIdx, ok]，按天非降序
const SEQ_DEFS = [
  dates.map((_, i) => [i, i === 0 ? 0 : 1]),
  (() => {
    const a = [];
    dates.forEach((_, i) => {
      if (i < 3) return;
      for (let k = 0; k < 3; k++) a.push([i, (i % 3 === 0 && k === 0) ? 0 : 1]);
    });
    return a;
  })(),
  [[10, 1], [10, 0]],
  [],
  (() => { const a = [[13, 1]]; for (let k = 0; k < 9; k++) a.push([14, 0]); return a; })(),
  (() => { const a = []; dates.forEach((_, i) => { a.push([i, 0]); a.push([i, 0]); }); return a; })(),
];
const SEQ_MODS = TREND_MOD_NAMES.map((m, i) => ({ m, seq: SEQ_DEFS[i] }));
const SEQ_DATA = () => ({
  from: dates[0], to: dates[29], dates: dates.slice(),
  modules: SEQ_MODS.map(x => ({ m: x.m, seq: x.seq.map(p => p.slice()) })),
  excluded: 4,
});
OUT.seqTotals = SEQ_MODS.map(x => [x.seq.length, x.seq.reduce((acc, p) => acc + p[1], 0)]);

const smut = fn => { const d = SEQ_DATA(); fn(d); return trendSeqValid(d); };
OUT.seqValid = [
  trendSeqValid(SEQ_DATA()),                                                       // 0 合法
  trendSeqValid(null),                                                             // 1
  trendSeqValid(DATA()),                                                           // 2 主数据形状（没有 seq）
  smut(d => { d.modules.reverse(); }),                                             // 3 六模块顺序错
  smut(d => { d.modules[0].seq[0] = [0, 2]; }),                                    // 4 ok 不是 0/1
  smut(d => { d.modules[0].seq[1] = [5, 1]; }),                                    // 5 同模块 dayIdx 倒序
  smut(d => { d.modules[0].seq[0] = [30, 0]; }),                                   // 6 dayIdx 越界
  smut(d => { d.modules[0].seq[0] = [0, '1']; }),                                  // 7 ok 是字符串
  smut(d => { d.modules[0].seq[0] = [0.5, 1]; }),                                  // 8 dayIdx 非整数
  smut(d => { d.modules[0].seq = [null]; }),                                       // 9 seq 元素不是 [d, ok]
  smut(d => { d.modules.forEach(x => { x.seq = []; }); }),                         // 10 全空序列合法（新账号）
  smut(d => { d.modules.pop(); }),                                                 // 11 少于 6 个模块
  smut(d => { d.excluded = 1.5; }),                                                // 12 excluded 非整数
  (() => { const d = SEQ_DATA(); d.modules[3].seq = Array.from({ length: 50001 }, () => [0, 0]); return trendSeqValid(d); })(), // 13 超上限
  smut(d => { d.dates[29] = d.dates[28]; d.to = d.dates[29]; }),                    // 14 末两日重复（不连续）
];
const shortSeq = SEQ_DATA(); shortSeq.modules[0].seq.shift();
OUT.seqValidShort = trendSeqValid(shortSeq);      // 不与主数据总数强制相等 → 仍合法
OUT.seqMods = (() => {
  const d = SEQ_DATA(); const n = trendSeqMods(d);
  return [n[0].seq.length, n[0].seq[0].join(','), n[0].seq !== d.modules[0].seq,
          n[0].seq[0] !== d.modules[0].seq[0], d.modules[0].seq.length];
})();

const qbs = trendQBuckets(SEQ_MODS, 0, 30, 20);
OUT.qbLens = qbs.map(x => x.length);
OUT.qbSums = qbs.map(list => [list.reduce((a, b) => a + b.c, 0), list.reduce((a, b) => a + b.n, 0)]);
OUT.qb0 = qbs[0];
OUT.qb1Last = qbs[1][4];
OUT.qb2 = qbs[2][0];
OUT.qb4 = qbs[4][0];
OUT.qb5 = qbs[5].map(x => [x.q0, x.q1, x.c, x.n]);
OUT.qbFilter = trendQBuckets(SEQ_MODS, 15, 5, 20).map(list => list.map(x => [x.q0, x.q1, x.a, x.b, x.days, x.c, x.n]));
OUT.qbClamp = [
  trendQBuckets(SEQ_MODS, 0, 30, 3)[0].map(x => x.n),
  trendQBuckets(SEQ_MODS, 0, 30, 1)[0].map(x => x.n),
  trendQBuckets(SEQ_MODS, 0, 30, 999)[1].map(x => x.n),
  trendQBuckets(SEQ_MODS, 0, 30, 20.6)[0].map(x => x.n),
  trendQBuckets(SEQ_MODS, 0, 30, 'abc')[0].map(x => x.n),
];
const qbf0 = trendQBucketsFor(qbs, 0);
OUT.qbFor = qbf0.map(bk => [bk.label, bk.q0, bk.q1, bk.days, bk.a, bk.b, bk.vals[0], bk.vals[1]]);
OUT.qbForEmpty = trendQBucketsFor(qbs, 3).length;
OUT.qLabels = [trendQLabel(1, 20), trendQLabel(81, 81)];
OUT.qTip = trendQTipTitle(qbs[0][0], dates);
OUT.qTipSingle = trendQTipTitle(qbs[2][0], dates);
OUT.qTipHtml = trendTipHtml(qbf0[0], 0, MODS[0].m, dates);
OUT.qTipHtmlNull = trendTipHtml(qbf0[0], 1, MODS[1].m, dates);
OUT.qLive = trendLiveText(qbf0[0], 0, MODS[0].m, dates);
OUT.qLiveSingle = trendLiveText(trendQBucketsFor(qbs, 2)[0], 2, MODS[2].m, dates);
OUT.qLiveNull = trendLiveText(qbf0[0], 3, MODS[3].m, dates);
OUT.qTable = trendQTableHtml(qbs, MODS, '全部时间（11/18 – 12/17 · 30 天），', 20);
OUT.qTableHuge = trendQTableHtml(TREND_MOD_NAMES.map(() => new Array(401).fill({ q0: 1, q1: 20, c: 1, n: 20 })),
  MODS, 'X，', 20);

// 按题模式的绘图（X 刻度 = 题号区间）
OUT.qDraw = info(trendDrawSvg(qbf0, 0, { W: 1048, total: { c: 29, n: 30 }, summary: 'S' }));
OUT.qDrawNarrow = info(trendDrawSvg(qbf0, 0, { W: 310, total: { c: 29, n: 30 }, summary: 'S' }));
OUT.qDrawEmpty = info(trendDrawSvg(trendQBucketsFor(qbs, 3), 3, { W: 1048, total: { c: 0, n: 0 }, summary: 'S' }));

// 按题题数偏好（kg_trend_qn）与归一
_ls = {}; const qd = trendReadQn();
_ls = { kg_trend_qn: '15' }; const q15 = trendReadQn();
_ls = { kg_trend_qn: '3' }; const q3 = trendReadQn();
_ls = { kg_trend_qn: '999' }; const qBig = trendReadQn();
_ls = { kg_trend_qn: 'abc' }; const qBad = trendReadQn();
_ls = { kg_trend_qn: '20.6' }; const qRound = trendReadQn();
_ls = { kg_trend_qn: '' }; const qEmpty = trendReadQn();
_ls = { kg_trend_gran: 'q' }; const gq = trendReadGranMode();
_lsThrow = true; const qThrow = trendReadQn();
_lsThrow = false;
_ls = {}; trendSaveQn(30);
OUT.qPrefs = { read: [qd, q15, q3, qBig, qBad, qRound, qEmpty], gran: gq, throwSale: qThrow, saved: _ls.kg_trend_qn };
OUT.qnNorm = [trendNormQn(10), trendNormQn(3), trendNormQn(999), trendNormQn('25'),
              trendNormQn('abc'), trendNormQn(20.6), trendNormQn(''), trendNormQn(-5)];

process.stdout.write(JSON.stringify(OUT));
"""


class TrendFrontendPureTest(unittest.TestCase):
    """用 node 跑 app.js 里的纯函数：唯一舍入、切片补零、范围、加权分桶、排行、校验、文案与图表几何。"""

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

    # ---- 唯一舍入与日期工具
    def test_trend_pct_single_rounding_entry(self):
        self.assertEqual(self.out["pct"], [
            "72.7%", "66.7%", "75%", "0%", "100%", None, "6.3%", "0.1%", "99.9%",
            "33.3%", "100%", "100%", "96.7%", "88.9%", "10%", None, None, "0%", "0%",
        ])
        self.assertEqual(self.out["isoMD"], ["1/3", "12/9", "12/17"])
        self.assertEqual(self.out["spoken"], ["12月17日", "1月3日"])

    def test_date_list_slice_and_padding(self):
        o = self.out
        self.assertEqual(o["dateList"], [30, ["2026-12-17"], [], [], [], "2026-11-18", "2026-12-17"])
        self.assertEqual(o["dates"], ["2026-11-18", "2026-12-17", 30])
        self.assertEqual(o["slice"]["all"], [30, "2026-11-18", "2026-12-17",
                                             [[30, 29], [81, 72], [2, 1], [0, 0], [10, 1], [60, 0]]])
        # 本月：12-01..12-17 共 17 天
        self.assertEqual(o["slice"]["month"], [17, "2026-12-01", "2026-12-17",
                                              [[17, 17], [51, 46], [0, 0], [0, 0], [10, 1], [34, 0]]])
        self.assertTrue(o["slice"]["monthConsistent"])
        # 数据之前的日期补 0 天：11-10..11-17 共 8 天补 0，再 30 天数据 → 38 天
        pad = o["slice"]["pad"]
        self.assertEqual(pad[:4], [38, "2026-11-10", "2026-12-17", "2026-11-10"])
        self.assertEqual(pad[4], [[30, 29], [81, 72], [2, 1], [0, 0], [10, 1], [60, 0]])
        self.assertEqual(pad[5], [0, 0, 0, 0, 0, 0, 0, 0, 1])
        self.assertEqual(pad[6], [0, 0, 0, 0, 0, 0, 0, 0, 0])
        # 自定义 12-01..12-05 共 5 天
        self.assertEqual(o["slice"]["custom"], [5, "2026-12-01", "2026-12-05",
                                                [[5, 5], [15, 14], [0, 0], [0, 0], [10, 1], [10, 0]]])

    def test_range_bounds(self):
        b = self.out["bounds"]
        self.assertEqual(b["all"], {"from": "2026-11-18", "to": "2026-12-17"})
        self.assertEqual(b["month"], {"from": "2026-12-01", "to": "2026-12-17"})
        self.assertEqual(b["monthJan"], {"from": "2026-01-01", "to": "2026-01-05"})
        self.assertEqual(b["custom"], {"from": "2026-12-05", "to": "2026-12-05"}, "from>to 收拢到 to")
        self.assertEqual(b["customClamp"], {"from": "2026-11-18", "to": "2026-12-17"})
        self.assertEqual(b["customInvalid"], {"from": "2026-11-18", "to": "2026-12-17"})
        self.assertEqual(b["customTail"], {"from": "2026-12-15", "to": "2026-12-17"})
        self.assertEqual(b["customEmpty"], {"from": "2026-11-18", "to": "2026-12-17"})

    # ---- 分桶
    def test_bucket_alignment_and_custom_days(self):
        o = self.out
        self.assertEqual(o["bucketCounts"], [30, 10, 5, 6, 1], "1/3/7/5/31 天合并")
        self.assertEqual(o["b1First"], {"a": 0, "b": 0, "days": 1, "label": "11/18", "end": "2026-11-18"})
        self.assertEqual(o["b3First"], {"a": 0, "b": 2, "days": 3, "label": "11/20"})
        self.assertEqual(o["b3Last"], {"a": 27, "b": 29, "days": 3, "label": "12/17"})
        self.assertEqual(o["b7First"], {"a": 0, "b": 1, "days": 2, "label": "11/19", "end": "2026-11-19"})
        self.assertEqual(o["b7Last"], {"a": 23, "b": 29, "days": 7, "label": "12/17", "end": "2026-12-17"})
        self.assertEqual(o["b5First"], {"a": 0, "b": 4, "days": 5, "label": "11/22"})
        self.assertEqual(o["b5Last"], {"a": 25, "b": 29, "days": 5, "label": "12/17"})
        self.assertEqual(o["b31"], {"a": 0, "b": 29, "days": 30, "label": "12/17"}, "合并天数超过跨度 → 1 桶")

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
        for sums in o["sumByGran"]:
            self.assertEqual(sums, o["totals"], "每模块各档桶值之和必须等于 (n, c)")

    # ---- 排行 / 近 7 天
    def test_rank_order_and_recent(self):
        o = self.out
        self.assertEqual([x[0] for x in o["rankAll"]], [0, 1, 2, 4, 5, 3], "按正确率降序，无作答沉底")
        self.assertEqual(o["rankAll"][0], [0, "判断推理", 0.9667])
        self.assertEqual(o["rankAll"][5][2], None)
        self.assertEqual(o["rankMonth"], [0, 1, 4, 5, 2, 3], "本月：数量关系无作答与资料分析一起沉底，按原始序稳定")
        self.assertEqual(o["rankTie"], [["A", 0.5], ["B", 0.5], ["D", 0], ["C", None]], "同正确率按原序，0% 在无数据前")
        self.assertEqual(o["recent7"][0], {"c": 7, "n": 7, "pct": "100%"})
        self.assertEqual(o["recent7"][1], {"c": 19, "n": 21, "pct": "90.5%"})
        self.assertIsNone(o["recent7"][2], "近 7 天无作答 → null")
        self.assertEqual(o["recent7"][3], {"c": 19, "n": 21, "pct": "90.5%"})
        self.assertIsNone(o["recent7"][4])

    # ---- 校验
    def test_trend_valid_strict(self):
        o = self.out
        self.assertEqual(o["valid"], [True] + [False] * 16, "旧形状 / 缺日 / 坏数据必须被拒")
        self.assertTrue(o["modsCopies"], "trendMods 返回副本，不改写响应对象")
        self.assertEqual(o["modsShape"][0], {"m": "判断推理", "n": 30, "c": 29, "len": 30, "hlen": 30})
        self.assertEqual(o["modsShape"][3], {"m": "资料分析", "n": 0, "c": 0, "len": 30, "hlen": 30})
        self.assertEqual(len(o["modsShape"]), 6)

    # ---- 文案
    def test_tooltip_live_summary(self):
        o = self.out
        self.assertEqual(o["tip"], '<div class="tr-tip-h">12/1</div><div class="tr-tip-v"><b>100%</b><span>1 / 1 题</span></div>')
        self.assertEqual(o["tipNull"], '<div class="tr-tip-h">12/1</div><div class="tr-tip-empty">无作答</div>')
        self.assertEqual(o["tipAgg"], '<div class="tr-tip-h">11/30–12/2 · 3 天</div><div class="tr-tip-v"><b>10%</b><span>1 / 10 题</span></div>')
        self.assertEqual(o["liveSingle"], "12月1日：判断推理正确率 100%（1/1 题）。")
        self.assertEqual(o["liveAgg"], "11月30日至12月2日（3 天）：常识判断正确率 10%（1/10 题）。")
        self.assertEqual(o["liveNull"], "12月1日：资料分析无作答。")
        self.assertEqual(o["summary"], "全部时间（11/18 – 12/17 · 30 天） 判断推理 正确率 96.7%（29/30 题）")
        self.assertEqual(o["summaryNull"], "全部时间（11/18 – 12/17 · 30 天） 资料分析 无作答记录")

    def test_sr_table(self):
        o = self.out
        table = o["table"]
        self.assertIn("<caption>全部时间（11/18 – 12/17 · 30 天），各模块正确率（首答口径；答对/已判分；按日）</caption>", table)
        self.assertEqual(table.count("<tr>"), 32, "表头 1 + 30 天 + 合计 1")
        self.assertEqual(table.count('scope="row"'), 31)
        self.assertIn("<td>100%（1/1）</td>", table)
        self.assertIn("<td>0%（0/2）</td>", table)
        self.assertIn("<td>—</td>", table, "n=0 的单元写 —（不是 0%）")
        self.assertIn(">2026-11-18<", table)
        self.assertIn("<td>96.7%（29/30）</td>", table)
        self.assertIn("<td>0%（0/60）</td>", table)
        self.assertIn(">合计<", table)
        t3 = o["table3"]
        self.assertIn("3 天合并）</caption>", t3)
        self.assertEqual(t3.count("<tr>"), 12, "表头 1 + 10 个 3 天桶 + 合计 1")
        self.assertIn(">2026-11-18 至 2026-11-20（3 天）<", t3)
        self.assertEqual(o["tableHuge"], "", "超过 400 行不生成 sr 表")

    # ---- 几何与绘制
    def test_fixed_y_axis_zero_to_hundred(self):
        o = self.out
        wide, frame = o["wide"], o["frame"]
        self.assertEqual(wide["viewBox"], "0 0 1048 206")
        self.assertEqual(wide["width"], "1048")
        self.assertEqual(wide["height"], "206")
        self.assertEqual(wide["geo"]["x0"], 38, "PL 恒 38")
        self.assertEqual(wide["geo"]["x1"], 1034)
        self.assertEqual(wide["geo"]["y0"], 16)
        self.assertEqual(wide["geo"]["y1"], 178)
        self.assertEqual(wide["grid"], 5)
        self.assertEqual(wide["base"], 1)
        self.assertEqual([t[2] for t in wide["ticks"]], ["0%", "25%", "50%", "75%", "100%"])
        self.assertEqual([t[1] for t in wide["ticks"]], ["181.6", "141.1", "100.6", "60.1", "19.6"])
        self.assertEqual(set(wide["tickX"]), {"32"}, "刻度 x = PL − 6 = 32")
        frame_ticks = frame["ticks"]
        self.assertEqual(frame_ticks, wide["ticks"], "加载态与有数据态同一副坐标轴（刻度逐像素一致）")
        self.assertEqual(frame["grid"], 5)
        self.assertEqual(frame["dots"], 0)
        self.assertTrue(frame["ariaHidden"])
        self.assertEqual(frame["viewBox"], "0 0 1048 206")
        # 窄档
        narrow, fn = o["narrow"], o["frameNarrow"]
        self.assertEqual(narrow["viewBox"], "0 0 310 184")
        self.assertEqual(narrow["height"], "184")
        self.assertEqual(narrow["geo"]["x1"], 296)
        self.assertEqual(narrow["geo"]["y1"], 156)
        self.assertEqual([t[1] for t in narrow["ticks"]], ["159.6", "124.6", "89.6", "54.6", "19.6"])
        self.assertEqual(len(narrow["xlabels"]), 3, "窄档 3 个 X 标签")
        self.assertEqual(fn["ticks"], narrow["ticks"])
        self.assertIsNone(o["noWidth"])

    def test_line_area_dots_avg_and_bubble(self):
        o = self.out
        w = o["wide"]
        self.assertFalse(w["bad"])
        self.assertTrue(w["hit"])
        self.assertFalse(w["empty"])
        self.assertEqual(w["lines"], 1, "单模块一条折线")
        self.assertEqual(w["areas"], 1, "折线下方一块面积")
        self.assertEqual(w["dots"], 30, "30 桶 ≤ 45：逐点画圆点")
        self.assertEqual(w["lastDots"], 1)
        self.assertEqual(w["rings"], 1, "仅末点带外环")
        self.assertEqual(w["avgLine"], 1, "所选范围均值虚线")
        self.assertEqual(w["avgL"], "均值 96.7%")
        self.assertEqual(w["bub"], 1)
        self.assertEqual(w["bubT"], "100%", "气泡是最后一个有效点的正确率")
        self.assertEqual(w["xlabels"], [["start", "11/18"], ["middle", "11/25"], ["middle", "12/3"],
                                        ["middle", "12/10"], ["end", "12/17"]], "宽档 5 个 X 标签")
        # 首日 0% 贴基线 y1=178、末点 100% 贴顶 y0=16
        first = w["dotXYR"][0]
        self.assertEqual(first[1], 178.0)
        self.assertEqual(w["dotXYR"][29][1], 16.0)
        self.assertIn("M38.0,178.0", w["svg"], "折线从首点 (x0, y1) 出发")
        # 0% 是有效值（政治理论全 0%）：贴基线且照常画线有点
        z = o["allZeroPct"]
        self.assertEqual(z["lines"], 1)
        self.assertEqual(z["dots"], 30)
        self.assertTrue(all(p[1] == 178.0 for p in z["dotXYR"]))
        self.assertEqual(z["avgL"], "均值 0%")
        # 只有 1 个有效点：不画线不画面积，仍画点 + 气泡
        single = o["single"]
        self.assertEqual(single["lines"], 0)
        self.assertEqual(single["areas"], 0)
        self.assertEqual(single["dots"], 1)
        self.assertEqual(single["avgL"], "均值 50%")
        self.assertEqual(single["bubT"], "50%")
        # 圆点大小随题量：1 题 r≈2.3，100 题 r≈4.4（末点 +0.5）
        tiny = o["tiny"]
        self.assertEqual(len(tiny["dotXYR"]), 2)
        self.assertLess(tiny["dotXYR"][0][2], tiny["dotXYR"][1][2], "题量更大圆点更大")
        self.assertEqual(tiny["dotXYR"][0][2], 2.3)
        self.assertEqual(tiny["dotXYR"][1][2], 4.2)
        # 100% 气泡贴顶保护：by 夹到 1，不出现负坐标
        self.assertIn('class="tr-bub" x="', o["top100"]["svg"])
        self.assertNotIn('-', o["top100"]["svg"].split('class="tr-bub"')[1].split("/>")[0].split('y="')[1].split('"')[0])

    def test_merged_buckets_x_labels_and_hover(self):
        o = self.out
        g3 = o["g3"]
        self.assertEqual(g3["dots"], 10, "3 天合并：10 个桶都非空")
        self.assertEqual(g3["avgL"], "均值 96.7%")
        self.assertEqual([x[1] for x in g3["xlabels"]], ["11/20", "11/26", "12/5", "12/11", "12/17"])
        self.assertEqual(o["g3n"]["xlabels"], [["start", "11/20"], ["middle", "12/2"], ["end", "12/17"]])
        g7 = o["g7"]
        self.assertEqual(g7["dots"], 5)
        self.assertEqual([x[1] for x in g7["xlabels"]], ["11/19", "11/26", "12/3", "12/10", "12/17"])
        # 悬停：有数据的桶 → 竖线 + 高亮点；无数据的桶 → 只有竖线
        hi = o["hi13"]
        self.assertTrue(hi["cross"])
        self.assertEqual(hi["hiDots"], 1)
        self.assertEqual(hi["dots"], 31, "原 30 点 + 高亮 1 点")
        hn = o["hiNull"]
        self.assertTrue(hn["cross"])
        self.assertEqual(hn["hiDots"], 0, "该桶该模块无作答：只画竖线不造点")
        self.assertEqual(hn["avgL"], "均值 88.9%")

    def test_dense_and_empty_states(self):
        o = self.out
        # 60 桶 > 45：只标末点；悬停补一个点
        d = o["dense"]
        self.assertEqual(d["dots"], 1, "桶数过多时只保留末点")
        self.assertEqual(d["lastDots"], 1)
        self.assertEqual(d["rings"], 1)
        self.assertTrue(d["bubT"] and d["bubT"].endswith("%"))
        dh = o["denseHi"]
        self.assertEqual(dh["dots"], 3, "末点 + 悬停点 + 高亮圈")
        self.assertEqual(dh["hiDots"], 1)
        # 该模块在范围内无作答（资料分析）：保留同一副坐标轴与 X 标签，不画线/点/均值/气泡
        z = o["zeroMod"]
        self.assertTrue(z["empty"])
        self.assertEqual(z["grid"], 5)
        self.assertEqual(z["ticks"], o["frame"]["ticks"])
        self.assertEqual(z["lines"], 0)
        self.assertEqual(z["areas"], 0)
        self.assertEqual(z["dots"], 0)
        self.assertEqual(z["avgLine"], 0)
        self.assertEqual(z["avgL"], None)
        self.assertEqual(z["bub"], 0)
        self.assertEqual(len(z["xlabels"]), 5)
        # 整范围空态：同一副坐标轴、无均值线/点
        a = o["allZero"]
        self.assertTrue(a["empty"])
        self.assertEqual(a["ticks"], o["frame"]["ticks"])
        self.assertEqual(a["avgLine"], 0)
        self.assertEqual(a["dots"], 0)

    def test_smooth_path_clamps_y(self):
        s = self.out["smooth"]
        self.assertEqual(s["single"], "")
        self.assertIn("C", s["two"])
        self.assertEqual(len(s["segs"]), 2)
        for seg in s["segs"]:
            self.assertTrue(20 <= seg[1] <= 80, "c1y 必须夹在 [y0, y1]")
            self.assertTrue(20 <= seg[3] <= 80, "c2y 必须夹在 [y0, y1]")
        # 锚点坐标保留真实极值（首点 y=0、中点 y=100）
        self.assertTrue(s["two"].startswith("M0.0,40.0"))

    def test_tooltip_placement_flip_and_clamp(self):
        p = self.out["place"]
        self.assertEqual(p["right"], {"left": 50, "top": 8})
        self.assertEqual(p["flip"], {"left": 814, "top": 8})
        self.assertEqual(p["narrowLast"], {"left": 76, "top": 8})
        self.assertEqual(p["tallTop"], {"left": 76, "top": 4}, "top 夹到 4：标题行永不被裁")
        self.assertEqual(p["mid"]["top"], 8)
        self.assertAlmostEqual(p["mid"]["left"], p["midX"] + 12, places=2)

    def test_preferences_and_helpers(self):
        o = self.out
        p = o["prefs"]
        self.assertEqual(p["p0"], ["all", "", "1", 5])
        self.assertEqual(p["rMonth"], "month")
        self.assertEqual(p["rCustom"], "custom")
        self.assertEqual(p["rBad"], "all")
        self.assertEqual(p["rDates"], ["2026-12-05", ""])
        self.assertEqual([p["g3v"], p["g7v"], p["gcv"], p["gBad"]], ["3", "7", "custom", "1"])
        self.assertEqual([p["n3"], p["n99"], p["n1"], p["nAbc"], p["nRound"]], [3, 31, 2, 5, 3])
        self.assertEqual(p["tRead"], ["all", "", "1", 5], "localStorage 抛错时回落默认值")
        self.assertEqual(p["saved"], {"range": "month", "from": "2026-12-01", "to": "2026-12-09",
                                      "gran": "custom", "n": "4"})
        self.assertEqual(o["granDays"], [3, 31, 2, 3, 1, 5])
        self.assertEqual(o["cat"], ["viz-cat-1", "viz-cat-6", "viz-cat-1 viz-dash"])

    # ---- 按题粒度（按题分桶 / 校验 / 文案 / sr 表 / 绘图 / 偏好）
    def test_seq_valid_strict(self):
        o = self.out
        self.assertEqual(o["seqTotals"], o["totals"], "夹具题序与日粒度数据同源（len == n、Σok == c）")
        self.assertEqual(o["seqValid"], [True, False, False, False, False, False, False, False,
                                         False, False, True, False, False, False, False],
                         "坏序列一律拒绝；全空序列（新账号）合法")
        self.assertTrue(o["seqValidShort"], "不强制与主数据总数完全相等")
        self.assertEqual(o["seqMods"], [30, "0,0", True, True, 30], "归一化返回副本、不改写响应")

    def test_q_buckets_split_and_weighted(self):
        o = self.out
        self.assertEqual(o["qbLens"], [2, 5, 1, 0, 1, 3], "每 20 题一组：整除 / 有余数尾组 / 空模块")
        self.assertEqual(o["qbSums"], [list(reversed(x)) for x in o["totals"]],
                         "各组 (c, n) 求和必须等于整段 (c, n)")
        self.assertEqual(o["qb0"], [
            {"q0": 1, "q1": 20, "a": 0, "b": 19, "days": 20, "c": 19, "n": 20, "label": "1–20"},
            {"q0": 21, "q1": 30, "a": 20, "b": 29, "days": 10, "c": 10, "n": 10, "label": "21–30"},
        ])
        self.assertEqual(o["qb1Last"], {"q0": 81, "q1": 81, "a": 29, "b": 29, "days": 1, "c": 1, "n": 1, "label": "81"},
                         "最后一组不足 20 题也保留，单题组不写 1–1")
        self.assertEqual(o["qb2"], {"q0": 1, "q1": 2, "a": 10, "b": 10, "days": 1, "c": 1, "n": 2, "label": "1–2"})
        self.assertEqual(o["qb4"], {"q0": 1, "q1": 10, "a": 13, "b": 14, "days": 2, "c": 1, "n": 10, "label": "1–10"})
        self.assertEqual(o["qb5"], [[1, 20, 0, 20], [21, 40, 0, 20], [41, 60, 0, 20]], "全 0% 仍按题分组")
        # 范围过滤：切片 off=15 len=5 → 只保留窗口内（dayIdx 15..19），组序号从 1 重排
        self.assertEqual(o["qbFilter"], [
            [[1, 5, 0, 4, 5, 5, 5]],
            [[1, 15, 0, 4, 5, 13, 15]],
            [], [], [], [[1, 10, 0, 4, 5, 0, 10]],
        ])
        # 题数夹到 5..100 并取整（3 / 1 → 5，999 → 100，20.6 → 21，非法 → 默认 20）
        self.assertEqual(o["qbClamp"], [
            [5, 5, 5, 5, 5, 5], [5, 5, 5, 5, 5, 5], [81], [21, 9], [20, 10],
        ])

    def test_q_bucket_view_tooltip_and_live_text(self):
        o = self.out
        self.assertEqual(o["qbFor"][0], ["1–20", 1, 20, 20, 0, 19, {"c": 19, "n": 20}, None],
                         "只填当前模块的 vals，其余为 null")
        self.assertEqual([x[0] for x in o["qbFor"]], ["1–20", "21–30"])
        self.assertEqual(o["qbForEmpty"], 0, "该模块无作答 → 空桶列表")
        self.assertEqual(o["qLabels"], ["第 1–20 题", "第 81 题"])
        self.assertEqual(o["qTip"], "第 1–20 题 · 11/18–12/7")
        self.assertEqual(o["qTipSingle"], "第 1–2 题 · 11/28", "单日只写一次日期")
        self.assertEqual(o["qTipHtml"],
                         '<div class="tr-tip-h">第 1–20 题 · 11/18–12/7</div>'
                         '<div class="tr-tip-v"><b>95%</b><span>19 / 20 题</span></div>')
        self.assertEqual(o["qTipHtmlNull"],
                         '<div class="tr-tip-h">第 1–20 题 · 11/18–12/7</div>'
                         '<div class="tr-tip-empty">无作答</div>')
        self.assertEqual(o["qLive"], "第 1 至 20 题（11月18日至12月7日）：判断推理正确率 95%（19/20 题）。")
        self.assertEqual(o["qLiveSingle"], "第 1 至 2 题（11月28日）：数量关系正确率 50%（1/2 题）。")
        self.assertEqual(o["qLiveNull"], "第 1 至 20 题（11月18日至12月7日）：资料分析无作答。")

    def test_q_sr_table(self):
        o = self.out
        t = o["qTable"]
        self.assertIn("<caption>全部时间（11/18 – 12/17 · 30 天），各模块正确率（首答口径；答对/已判分；"
                      "每 20 题一组）</caption>", t)
        self.assertEqual(t.count("<tr>"), 7, "表头 1 + 5 组 + 合计 1")
        self.assertEqual(t.count('scope="row"'), 6)
        for label in ("第 1–20 题", "第 21–40 题", "第 41–60 题", "第 61–80 题", "第 81 题", "合计"):
            self.assertIn(">" + label + "<", t)
        self.assertIn("<td>95%（19/20）</td>", t)
        self.assertIn("<td>85%（17/20）</td>", t)
        self.assertIn("<td>0%（0/20）</td>", t)
        self.assertIn("<td>—</td>", t, "模块没有该组题 → —")
        self.assertIn("<td>96.7%（29/30）</td>", t, "合计行 = 所选范围整体")
        self.assertIn("<td>0%（0/60）</td>", t)
        self.assertEqual(o["qTableHuge"], "", "超过 400 行不生成 sr 表")

    def test_q_draw_uses_question_ticks(self):
        o = self.out
        d = o["qDraw"]
        self.assertFalse(d["bad"])
        self.assertEqual(d["dots"], 2)
        self.assertEqual(d["lines"], 1)
        self.assertEqual(d["areas"], 1)
        self.assertEqual(d["avgL"], "均值 96.7%")
        self.assertEqual(d["bubT"], "100%")
        self.assertEqual(d["xlabels"], [["start", "1–20"], ["end", "21–30"]], "X 刻度 = 题号区间")
        self.assertEqual(d["ticks"], o["frame"]["ticks"], "按题模式仍用同一副固定 0–100% 坐标轴")
        self.assertEqual(o["qDrawNarrow"]["xlabels"], [["start", "1–20"], ["end", "21–30"]])
        z = o["qDrawEmpty"]
        self.assertTrue(z["empty"])
        self.assertEqual(z["dots"], 0)
        self.assertEqual(z["lines"], 0)
        self.assertEqual(z["avgLine"], 0)

    def test_q_preferences(self):
        o = self.out
        q = o["qPrefs"]
        self.assertEqual(q["read"], [20, 15, 5, 100, 20, 21, 20], "默认每 20 题；夹 5..100 取整；非法回落默认")
        self.assertEqual(q["gran"], "q", "kg_trend_gran 接受 'q'")
        self.assertEqual(q["throwSale"], 20, "localStorage 抛错时回落默认题数")
        self.assertEqual(q["saved"], "30")
        self.assertEqual(o["qnNorm"], [10, 5, 100, 25, 20, 21, 5, 5])


if __name__ == "__main__":
    unittest.main()
