"""学习时长三段计时修正与悬浮窗（全透明两行小条 / 拖动 / 设置开关）的回归测试。

不启动 server.py：静态约束直接读 static/app.js、static/style.css 与 server.py；
前端函数用 Node 在轻量 DOM 桩里执行（Node 不可用时跳过运行时用例）。
"""

import json
import pathlib
import re
import shutil
import subprocess
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[1]
APP_JS = ROOT / "static" / "app.js"
STYLE_CSS = ROOT / "static" / "style.css"
SERVER_PY = ROOT / "server.py"


def extract_js_function(source, name):
    """按词法括号配对截出顶层函数（与 test_p2_runtime 同一套状态机，避免互相 import）。"""
    match = re.search(r"(?:async\s+)?function\s+" + re.escape(name) + r"\s*\([^)]*\)\s*\{", source)
    if not match:
        raise AssertionError("Function not found: " + name)
    start = match.start()
    brace_start = source.find("{", match.start())
    depth = 0
    state = "code"
    escaped = False
    i = brace_start
    while i < len(source):
        char = source[i]
        nxt = source[i + 1] if i + 1 < len(source) else ""
        if state == "code":
            if char == "'":
                state = "single"
            elif char == '"':
                state = "double"
            elif char == "`":
                state = "template"
            elif char == "/" and nxt == "/":
                state = "line_comment"
                i += 1
            elif char == "/" and nxt == "*":
                state = "block_comment"
                i += 1
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    return source[start:i + 1]
        elif state in ("single", "double", "template"):
            quote = {"single": "'", "double": '"', "template": "`"}[state]
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                state = "code"
        elif state == "line_comment":
            if char == "\n":
                state = "code"
        elif state == "block_comment" and char == "*" and nxt == "/":
            state = "code"
            i += 1
        i += 1
    raise AssertionError("Unclosed function body: " + name)


def run_node(script):
    if not shutil.which("node"):
        raise unittest.SkipTest("Node.js is required for frontend runtime tests")
    proc = subprocess.run(
        ["node", "-e", script],
        capture_output=True, text=True, encoding="utf-8", timeout=30,
    )
    if proc.returncode != 0:
        raise AssertionError("node failed:/n" + proc.stderr + "\n" + proc.stdout)
    return json.loads(proc.stdout.strip().splitlines()[-1])


def float_css():
    css = STYLE_CSS.read_text(encoding="utf-8")
    idx = css.index("/* ===== 学习时长悬浮窗")
    return css[idx:]


class StudyTimeStaticTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = APP_JS.read_text(encoding="utf-8")
        cls.css = STYLE_CSS.read_text(encoding="utf-8")
        cls.float_css = float_css()

    def test_analysis_routes_cover_all_review_views(self):
        m = re.search(r"const ST_ANALYSIS_ROUTES = new Set\(\[([^\]]*)\]\);", self.js)
        self.assertIsNotNone(m, "缺少 ST_ANALYSIS_ROUTES")
        routes = set(re.findall(r"'([^']+)'", m.group(1)))
        for route in ("#/detail", "#/browse", "#/kadian", "#/doubts",
                      "#/today", "#/wrongbook", "#/favorites", "#/materials", "#/exam"):
            self.assertIn(route, routes, "回看题目/解析的路由必须计入看解析: " + route)

    def test_should_run_uses_rendered_views_not_hash_guess(self):
        body = extract_js_function(self.js, "stShouldRun")
        self.assertIn("stOnAnalysisView()", body)
        self.assertIn("stOnPracticePage()", body)
        self.assertIn("ST_ANALYSIS_ROUTES.has(h)", body)
        self.assertNotIn("ST_ROUTES", body)
        self.assertNotIn("#/study", body)
        self.assertNotIn("#/review", body)

    def test_analysis_views_carry_marker(self):
        report = extract_js_function(self.js, "renderReport")
        page = extract_js_function(self.js, "analysisPage")
        self.assertIn('data-kg-view="analysis"', report)
        self.assertIn('data-kg-view="analysis"', page)
        self.assertIn('id="rp-report"', report)
        self.assertIn('id="rp-analysis"', page)

    def test_current_kind_checks_analysis_view_before_routes(self):
        body = extract_js_function(self.js, "stCurrentKind")
        self.assertIn("if (stOnAnalysisView()) return 'analysis';", body)
        self.assertIn("ST_ANALYSIS_ROUTES.has(h)", body)
        self.assertNotIn("ST_READ_ONLY_ROUTES", body)
        self.assertNotIn("S.submitted", body)

    def test_float_widget_wired(self):
        self.assertIn("stFloatBoot();", extract_js_function(self.js, "stBoot"))
        self.assertIn("stPrime();", extract_js_function(self.js, "stBoot"))
        tick = extract_js_function(self.js, "stTick")
        self.assertIn("stFloatRender()", tick)
        prime = extract_js_function(self.js, "stPrime")
        self.assertIn("'/api/study-time'", prime)
        self.assertIn("ms: 0", prime)
        boot = extract_js_function(self.js, "stFloatBoot")
        self.assertIn("kg-study-float", boot)
        self.assertIn("kg-time-card", boot)
        self.assertIn("已学", boot)
        self.assertNotIn("ktf-panel", boot)
        self.assertIn("stFloatBindDrag(", boot)
        self.assertIn("stFloatRestorePos(", boot)
        render = extract_js_function(self.js, "stFloatRender")
        self.assertIn("VIEWAS", render)
        self.assertIn("stFmtMin", render)
        self.assertIn("stCurrentKind()", render)
        self.assertIn("isFloatOn()", render)
        self.assertIn("v10-dot ", render)

    def test_float_is_two_rows_minute_format(self):
        fmt = extract_js_function(self.js, "stFmtMin")
        self.assertIn("60000", fmt)
        self.assertIn("'min'", fmt)
        boot = extract_js_function(self.js, "stFloatBoot")
        # 上行「已学」+ 总时长；下行圆点 + 当前任务时长，没有旧的折叠面板
        self.assertIn('class="v10-lbl">已学<', boot)
        self.assertIn("v10-dot answer", boot)
        self.assertIn('data-k="total"', boot)
        self.assertIn('data-k="task"', boot)
        self.assertNotIn("ktf-", self.js)

    def test_float_css_transparent_and_draggable(self):
        css = self.float_css
        self.assertIn(".kg-time-card", css)
        self.assertIn("background:transparent", css)
        self.assertIn("touch-action:none", css)
        self.assertIn("cursor:grab", css)
        self.assertIn("cursor:grabbing", css)
        self.assertNotIn("backdrop-filter", css, "背景应为全透明，不再做毛玻璃底")
        self.assertNotIn(".kg-time-card:hover", css)
        for sel in (".v10-dot.answer", ".v10-dot.review", ".v10-dot.analysis", ".v10-lbl", ".v10-rows"):
            self.assertIn(sel, css, "缺少悬浮窗样式: " + sel)
        self.assertIn("prefers-reduced-transparency", css)
        for old in (".kg-time-float", ".ktf-pill", ".ktf-panel", ".ktf-row", ".ktf-stat"):
            self.assertNotIn(old, css, "旧悬浮窗样式应已移除: " + old)
        # 默认位避开底部：不再用 bottom 定位，改 top 偏上
        head = css[css.index(".kg-time-card{"):css.index(".kg-time-card{") + 500]
        self.assertIn("top:calc(26dvh", head)
        self.assertNotIn("bottom:", head)
        self.assertIn("right:10px;top:calc(68px", css)

    def test_float_drag_behavior_in_source(self):
        clamp = extract_js_function(self.js, "stFloatClamp")
        self.assertIn("getBoundingClientRect", clamp)
        self.assertIn("clientWidth", clamp)
        self.assertIn("innerHeight", clamp)
        place = extract_js_function(self.js, "stFloatPlace")
        self.assertIn("FLOAT_POS_KEY", place)
        self.assertIn("style.left", place)
        self.assertIn("JSON.stringify", place)
        drag = extract_js_function(self.js, "stFloatBindDrag")
        for token in ("pointerdown", "pointermove", "pointerup", "pointercancel",
                      "setPointerCapture", "ArrowLeft", "resize", "dragging"):
            self.assertIn(token, drag)
        self.assertIn("Math.abs(dx) + Math.abs(dy) < 4", drag)
        self.assertIn("stFloatRestorePos", self.js)

    def test_float_setting_toggle_and_prefs_sync(self):
        self.assertIn('id="st-float"', self.js)
        self.assertIn("学习时长悬浮窗", self.js)
        self.assertIn("setFloatOn(!isFloatOn())", self.js)
        self.assertIn("kg_float_on", self.js)
        collect = extract_js_function(self.js, "collectPrefs")
        self.assertIn("floatOn: isFloatOn() ? 1 : 0", collect)
        apply = extract_js_function(self.js, "applyPrefs")
        self.assertIn("d.floatOn === 0 || d.floatOn === 1", apply)
        self.assertIn("FLOAT_ON_KEY", apply)
        self.assertNotIn("cloudSchedule", apply, "应用远端偏好时不能回推，避免循环")
        server = SERVER_PY.read_text(encoding="utf-8")
        m = re.search(r"PREFS_KEYS = \(([^)]*)\)", server)
        self.assertIsNotNone(m)
        self.assertIn('"floatOn"', m.group(1))
        # 设置开关样式单独占一整行
        self.assertIn("#st-float-row", self.css)


class StudyTimeRuntimeTest(unittest.TestCase):
    def test_minute_format_and_live_totals(self):
        src = APP_JS.read_text(encoding="utf-8")
        decls = "\n".join(extract_js_function(src, n) for n in ("stFmtMin", "stLive"))
        script = r"""
const ST = {
  acc: { answer: 5000, analysis: 3000, review: 2000 },
  sent: { answer: 2000, analysis: 1000, review: 0 },
  todayMs: 60000,
  todayParts: { answer: 40000, analysis: 15000, review: 5000 },
};
""" + decls + r"""
const live = stLive();
console.log(JSON.stringify({
  fmt: [stFmtMin(0), stFmtMin(59999), stFmtMin(60000), stFmtMin(3599999), stFmtMin(-5000)],
  today: live.today,
  parts: live.parts,
  neg: (() => {
    ST.sent.answer = 99999;
    return stLive().today;
  })(),
}));
"""
        out = run_node(script)
        self.assertEqual(out["fmt"], ["0min", "0min", "1min", "59min", "0min"])
        self.assertEqual(out["today"], 67000)
        self.assertEqual(out["parts"], {"answer": 43000, "analysis": 17000, "review": 7000})
        # sent 超过 acc 不会倒扣：60000 + (0 + 2000 + 2000)
        self.assertEqual(out["neg"], 64000)

    def test_float_render_switches_task_and_color(self):
        src = APP_JS.read_text(encoding="utf-8")
        decls = "\n".join(extract_js_function(src, n) for n in ("stFmtMin", "stLive", "stFloatRender"))
        script = r"""
const ST = {
  acc: { answer: 0, analysis: 0, review: 0 },
  sent: { answer: 0, analysis: 0, review: 0 },
  todayMs: 3600000,
  todayParts: { answer: 20 * 60000, analysis: 25 * 60000, review: 15 * 60000 },
};
let VIEWAS = '';
let ME = { username: 'u' };
function isTeacher() { return false; }
let ON = true;
function isFloatOn() { return ON; }
let K = 'answer';
function stCurrentKind() { return K; }
let RUN = true;
function stShouldRun() { return RUN; }
globalThis.document = { hidden: false, getElementById: () => null };
function node() {
  return {
    textContent: '', className: '', title: '', attrs: {}, hidden: false,
    classList: { on: false, toggle(n, v) { this.on = !!v; } },
    setAttribute(k, v) { this.attrs[k] = v; },
  };
}
const STF = { root: node(), total: node(), task: node(), dot: node() };
""" + decls + r"""
function snap() {
  return {
    hidden: STF.root.hidden, total: STF.total.textContent, task: STF.task.textContent,
    dot: STF.dot.className, on: STF.root.classList.on,
    tip: STF.root.attrs['aria-label'] || '',
  };
}
const out = {};
stFloatRender(); out.answer = snap();
K = 'review'; stFloatRender(); out.review = snap();
K = 'analysis'; RUN = false; stFloatRender(); out.analysis = snap();
RUN = true; ON = false; stFloatRender(); out.off = snap();
ON = true; VIEWAS = 'other'; stFloatRender(); out.viewas = snap();
console.log(JSON.stringify(out));
"""
        out = run_node(script)
        self.assertEqual(out["answer"]["total"], "60min")
        self.assertEqual(out["answer"]["task"], "20min")
        self.assertEqual(out["answer"]["dot"], "v10-dot answer")
        self.assertTrue(out["answer"]["on"])
        self.assertEqual(out["review"]["task"], "15min")
        self.assertEqual(out["review"]["dot"], "v10-dot review")
        self.assertEqual(out["analysis"]["task"], "25min")
        self.assertEqual(out["analysis"]["dot"], "v10-dot analysis")
        self.assertFalse(out["analysis"]["on"], "不在计时时圆点应变灰(on=false)")
        self.assertIn("未在计时", out["analysis"]["tip"])
        self.assertTrue(out["off"]["hidden"], "设置关闭后隐藏")
        self.assertTrue(out["viewas"]["hidden"], "代看别人数据时隐藏")

    def test_float_clamp_and_place(self):
        src = APP_JS.read_text(encoding="utf-8")
        decls = "\n".join(extract_js_function(src, n) for n in ("stFloatClamp", "stFloatPlace"))
        script = r"""
const store = {};
globalThis.localStorage = {
  getItem: k => (k in store ? store[k] : null),
  setItem: (k, v) => { store[k] = String(v); },
  removeItem: k => { delete store[k]; },
};
globalThis.document = { documentElement: { clientWidth: 390 }, getElementById: () => null };
globalThis.window = { innerHeight: 844 };
const STF = { root: { style: {}, getBoundingClientRect: () => ({ left: 0, top: 0, width: 61, height: 29 }) } };
const FLOAT_POS_KEY = 'kg_study_float_pos';
""" + decls + r"""
const clamped = [stFloatClamp(-10, -20), stFloatClamp(999, 999)];
stFloatPlace(100, 120, true);
const style = Object.assign({}, STF.root.style);
const saved = JSON.parse(store['kg_study_float_pos']);
stFloatPlace(0, 0, true);
console.log(JSON.stringify({
  clamped,
  style,
  saved,
  moved: JSON.parse(store['kg_study_float_pos']),
}));
"""
        out = run_node(script)
        self.assertEqual(out["clamped"][0], {"x": 6, "y": 6})
        self.assertEqual(out["clamped"][1], {"x": 323, "y": 809})
        self.assertEqual(out["style"], {"left": "100px", "top": "120px", "right": "auto"})
        self.assertEqual(out["saved"], {"x": 100, "y": 120})
        self.assertEqual(out["moved"], {"x": 6, "y": 6})

    def test_kind_and_should_run_on_rendered_views(self):
        src = APP_JS.read_text(encoding="utf-8")
        routes_decl = re.search(r"const ST_ANALYSIS_ROUTES = new Set\(\[[^\]]*\]\);", src).group(0)
        funcs = "\n".join(extract_js_function(src, n) for n in
                          ("stOnPracticePage", "stOnAnalysisView", "stCurrentKind", "stShouldRun"))
        script = r"""
const flags = { hidden: false, qtimer: false, done: false, ana: false };
let state = { session: null };
let VIEWAS = '';
globalThis.document = {
  get hidden() { return flags.hidden; },
  getElementById: id => {
    if (id === 'qtimer' && flags.qtimer) return { id };
    if (id === 'session-done' && flags.done) return { id };
    return null;
  },
  querySelector: sel => (flags.ana && sel === '#app-body [data-kg-view="analysis"]') ? {} : null,
};
globalThis.location = { hash: '#/' };
function isRev(S) { return !!(S && S.mode === 'review'); }
function isClockPaused(S) { return !!(S && S.paused); }
""" + routes_decl + "\n" + funcs + r"""
const out = {};
function scenario(name, cfg) {
  flags.hidden = !!cfg.hidden; flags.qtimer = !!cfg.qtimer; flags.done = !!cfg.done; flags.ana = !!cfg.ana;
  location.hash = cfg.hash || '#/';
  state.session = cfg.session || null;
  VIEWAS = cfg.viewas || '';
  out[name] = { run: stShouldRun(), kind: stCurrentKind() };
}
const practice = phase => ({ mode: 'mix', phase, submitted: false });
const review = phase => ({ mode: 'review', phase, submitted: false });
scenario('rv_analysis', { hash: '#/today', ana: true });
scenario('rv_list', { hash: '#/today' });
scenario('report_at_root', { hash: '#/', ana: true });
scenario('old_done', { hash: '#/today', done: true });
scenario('practice_q', { hash: '#/today', qtimer: true, session: practice('question') });
scenario('practice_ans', { hash: '#/today', qtimer: true, session: practice('answer') });
scenario('review_q', { hash: '#/review', qtimer: true, session: review('question') });
scenario('review_ans', { hash: '#/review', qtimer: true, session: review('answer') });
scenario('paused', { hash: '#/', qtimer: true, session: Object.assign(practice('question'), { paused: true }) });
scenario('setup_study', { hash: '#/study' });
scenario('setup_review', { hash: '#/review' });
scenario('hidden', { hash: '#/today', ana: true, hidden: true });
scenario('viewas', { hash: '#/today', viewas: 'u1' });
scenario('detail', { hash: '#/detail?id=1' });
scenario('wrongbook', { hash: '#/wrongbook' });
scenario('exam', { hash: '#/exam' });
scenario('dashboard', { hash: '#/' });
scenario('submitted_old_session', { hash: '#/study', ana: true, session: { mode: 'mix', phase: 'question', submitted: true } });
console.log(JSON.stringify(out));
"""
        out = run_node(script)
        self.assertEqual(out["rv_analysis"], {"run": True, "kind": "analysis"})
        self.assertEqual(out["rv_list"], {"run": True, "kind": "analysis"})
        self.assertEqual(out["report_at_root"], {"run": True, "kind": "analysis"})
        self.assertEqual(out["old_done"], {"run": True, "kind": "analysis"})
        self.assertEqual(out["practice_q"], {"run": True, "kind": "answer"})
        self.assertEqual(out["practice_ans"], {"run": True, "kind": "analysis"})
        self.assertEqual(out["review_q"], {"run": True, "kind": "review"})
        self.assertEqual(out["review_ans"], {"run": True, "kind": "analysis"})
        self.assertFalse(out["paused"]["run"])
        self.assertFalse(out["setup_study"]["run"], "停在练习设置页不计时")
        self.assertFalse(out["setup_review"]["run"], "停在复习设置页不计时")
        self.assertFalse(out["hidden"]["run"])
        self.assertFalse(out["viewas"]["run"])
        self.assertEqual(out["detail"], {"run": True, "kind": "analysis"})
        self.assertEqual(out["wrongbook"], {"run": True, "kind": "analysis"})
        self.assertEqual(out["exam"], {"run": True, "kind": "analysis"})
        self.assertFalse(out["dashboard"]["run"])
        self.assertEqual(out["submitted_old_session"], {"run": True, "kind": "analysis"})


if __name__ == "__main__":
    unittest.main()
