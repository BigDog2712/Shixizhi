"""学习时长记账修正与历史计时界面回归测试。

学习时长仍按原口径累计并进入总览统计，不显示独立浮窗或并入答题计时胶囊；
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


def media_block(css, header, must_contain=None):
    """按大括号配对截出 @media 块；同标题的块可能有多处，用 must_contain 选中要找的那一块。"""
    start = 0
    while True:
        try:
            idx = css.index(header, start)
        except ValueError:
            raise AssertionError("media block not found: " + header)
        bstart = css.index("{", idx)
        depth = 0
        i = bstart
        block = None
        while i < len(css):
            ch = css[i]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    block = css[idx:i + 1]
                    break
            i += 1
        if block is None:
            raise AssertionError("Unclosed block: " + header)
        if must_contain is None or must_contain in block:
            return block
        start = idx + 1


class StudyTimeStaticTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = APP_JS.read_text(encoding="utf-8")
        cls.css = STYLE_CSS.read_text(encoding="utf-8")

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

    def test_qtimer_keeps_original_clocks_and_only_embeds_today_in_practice(self):
        markup = next(line for line in self.js.splitlines() if 'id="qtimer"' in line)
        for part in ('id="qt-now"', 'id="qt-all"', 'id="qt-hint"', 'id="qt-today"', 'id="qt-today-text"', '!VIEWAS && !isRev(S) && !isExam'):
            self.assertIn(part, markup)
        self.assertIn('id="qt-today" hidden', markup)
        for gone in ("kg-study-float", "kg-time-card", "stFloatBoot",
                     "stFloatRender", "FLOAT_POS_KEY", "FLOAT_ON_KEY", "kg_float_on",
                     "v10-dot", "v10-lbl", "v10-rows"):
            self.assertNotIn(gone, self.js, "浮窗残留: " + gone)
        self.assertIn("ST.todayMs = j.today_ms; ST.totalMs = j.total_ms || 0;", self.js)
        self.assertIn("ST.todayParts = j.today_parts || null;", self.js)
        server = SERVER_PY.read_text(encoding="utf-8")
        m = re.search(r"PREFS_KEYS = \(([^)]*)\)", server)
        self.assertIsNotNone(m)
        self.assertNotIn('"floatOn"', m.group(1))

    def test_no_legacy_study_float_or_timed_review_deck_css(self):
        for gone in ("#kg-study-float", ".kg-time-card", ".qt-study", ".qt-sep", ".timed-review-deck"):
            self.assertNotIn(gone, self.css)
        narrow = media_block(self.css, "@media(max-width:359px)", ".qt-today")
        self.assertIn(".qtimer .qt-today{display:none}", narrow)

    def test_timed_review_has_no_deck_but_regular_review_keeps_question_cards(self):
        fn = extract_js_function(self.js, "revSheetHtml") + "\n" + extract_js_function(self.js, "revAnswerSheetHtml")
        script = r"""
let state = { session: { queue: [{id: 1}], idx: 0, rev: {} } };
function gradeLabel(g) { return String(g); }
""" + fn + r"""
const regular = revSheetHtml();
state.session = { reviewDurationMs: 60000, reviewTarget: 0, queue: [{id: 1}], idx: 0, rev: {} };
const timed = revSheetHtml();
const plain = (() => { state.session.reviewDurationMs = 0; state.session.reviewTarget = 0; return revSheetHtml(); })();
console.log(JSON.stringify({ regular, timed, plain }));
"""
        out = run_node(script)
        self.assertIn('data-rev-i="0"', out["regular"])
        self.assertEqual(out["timed"], "")
        self.assertIn('data-rev-i="0"', out["plain"])

    def test_timed_review_progress_updates_without_deck_dom(self):
        sync = extract_js_function(self.js, "syncRevProgress") + "\n" + extract_js_function(self.js, "syncRevSheet")
        script = r"""
const S = { mode: 'review', reviewDurationMs: 60000, reviewTarget: 5, reviewCount: 2,
  idx: 0, queue: [{id: 1}, {id: 2}], rev: {1: {g: 4}}, reviewCounted: new Set() };
const state = { session: S };
const nodes = {
  'pp-stat': { innerHTML: '', textContent: '' },
  'pp-sr': { textContent: '' },
  'pp-txt': { title: '' },
  'pp-bar': { style: { width: '' } },
};
globalThis.document = {
  getElementById: id => nodes[id] || null,
  querySelector: sel => sel === '.rev-sheet' ? null : null,
};
function isRev(x) { return !!x && x.mode === 'review'; }
function ppReviewHint(x) { return `已复习 ${x.reviewCount} 题 / 目标 ${x.reviewTarget} 题`; }
function gradeLabel(g) { return String(g); }
""" + sync + r"""
syncRevProgress();
console.log(JSON.stringify({ stat: nodes['pp-stat'].innerHTML, sr: nodes['pp-sr'].textContent,
  title: nodes['pp-txt'].title, width: nodes['pp-bar'].style.width }));
"""
        out = run_node(script)
        self.assertEqual(out["stat"], "2/5")
        self.assertEqual(out["sr"], "已复习 2 题 / 目标 5 题")
        self.assertEqual(out["title"], out["sr"])
        self.assertEqual(out["width"], "50.00%")


class ProgressBarNumbersTest(unittest.TestCase):
    """答题页顶栏左侧只留数字（3/20 · 1 · 0）：文案口径全部挪进 title 与 .sr-only。

    窄屏保持题号与计数在一行；就地更新后仍维持数字格式，读屏文案同步更新。
    """

    @classmethod
    def setUpClass(cls):
        cls.js = APP_JS.read_text(encoding="utf-8")
        cls.css = STYLE_CSS.read_text(encoding="utf-8")

    def test_progress_text_is_bare_numbers(self):
        m = re.search(r"const ppTxt = isRev\(S\)[\s\S]*?;\n", self.js)
        self.assertIsNotNone(m, "顶栏文案 ppTxt 声明不见了")
        body = m.group(0)
        for gone in ("第 ", " 题", "练习", "已做", "本次对", "错 ", "边答边对", "先答后对", "mode-badge"):
            self.assertNotIn(gone, body, "顶栏仍写着长文案: " + gone)
        # 位置 + 计数两段，都是数字；分隔只用 ·
        self.assertIn("${S.idx + 1}/${S.queue.length}", body)
        self.assertIn('id="pp-stat"', body)

    def test_characters_are_green_red_only(self):
        # 「对 · 错」不写字，靠绿/红辨认；先答后对没有对错概念，换成「已答 / 总数」
        m = re.search(r"const ppStat = deferred[\s\S]*?;\n", self.js)
        self.assertIsNotNone(m)
        body = m.group(0)
        self.assertIn("var(--ok)", body)
        self.assertIn("var(--bad)", body)
        self.assertIn("${doneN}</b>/${S.queue.length}", body)

    def test_full_wording_moved_to_title_and_sr_only(self):
        m = re.search(r'<div class="progress session-progress[\s\S]*?\n', self.js)
        self.assertIsNotNone(m)
        head = m.group(0)
        self.assertIn('title="${esc(ppHint)}"', head)
        self.assertIn('<span aria-hidden="true">${ppTxt}</span>', head)
        self.assertIn('<span class="sr-only" id="pp-sr">${esc(ppHint)}</span>', head)
        self.assertNotIn("mode-badge", head, "顶栏的「边答边对」胶囊应已撤掉")
        # 提示句仍带着完整口径（含超时与模考标题）
        hint = re.search(r"const ppHint = isRev\(S\)[\s\S]*?;\n", self.js).group(0)
        self.assertIn("第 ${S.idx + 1} 题 / 共 ${S.queue.length} 题", hint)
        self.assertIn("超时 ${S.timeoutN}", hint)
        self.assertIn("examTitle", hint)

    def test_every_inplace_update_writes_numbers(self):
        # 顶栏进度由 syncRevProgress 独立更新；答题卡可不存在。
        progress = extract_js_function(self.js, "syncRevProgress")
        self.assertIn("pp-stat", progress)
        self.assertIn("pp-sr", progress)
        self.assertIn("pp-txt", progress)
        self.assertIn("syncRevSheet()", progress)
        sheet = extract_js_function(self.js, "syncRevSheet")
        self.assertIn("const box = document.querySelector('.rev-sheet')", sheet)
        self.assertIn("if (box)", sheet)
        self.assertIn("pp-stat", progress)
        self.assertIn("ppReviewHint(S)", progress)

    def test_review_narrow_hides_nothing(self):
        # 计时复习只有「已复习/目标」一个数，藏 #pp-stat 会把左栏藏空
        block = media_block(self.css, "@media(max-width:560px)", ".rev-progress #pp-txt")
        self.assertIn(".rev-progress #pp-txt{white-space:nowrap}", block)
        self.assertNotIn("#pp-stat{display:none}", block)

    def test_review_hint_reads_like_a_sentence(self):
        decls = extract_js_function(self.js, "ppReviewHint")
        script = decls + r"""
const out = [
  ppReviewHint({ reviewCount: 7, reviewTarget: 20 }),
  ppReviewHint({ reviewCount: 3 }),
  ppReviewHint({ reviewCount: -2, reviewTarget: 20 }),
  ppReviewHint({}),
];
console.log(JSON.stringify(out));
"""
        out = run_node(script)
        self.assertEqual(out[0], "已复习 7 题 / 目标 20 题")
        self.assertEqual(out[1], "已复习 3 题")
        self.assertEqual(out[2], "已复习 0 题 / 目标 20 题")
        self.assertEqual(out[3], "已复习 0 题")


class StudyTimeRuntimeTest(unittest.TestCase):
    def test_study_time_acknowledgement_keeps_server_totals(self):
        src = APP_JS.read_text(encoding="utf-8")
        flush = extract_js_function(src, "stFlush")
        self.assertIn("today_ms", flush)
        self.assertIn("total_ms", flush)
        self.assertIn("today_parts", flush)
        self.assertIn("ST.todayMs = j.today_ms", flush)
        self.assertIn("ST.todayParts = j.today_parts || null", flush)
        self.assertIn("stPending()", extract_js_function(src, "stPending"))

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
