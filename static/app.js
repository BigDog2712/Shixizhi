/* Modified for Shixizhi: 本项目早期参考 GongkaoNaoku，现已围绕多端学习与复习持续独立演进。
   当前前端结构与功能以本仓库为准；保留 Apache-2.0 修改声明，内容许可见 NOTICE。 */

/* 时习之 · 多端学习与复习 - 前端 SPA (vanilla) */

/* ---------- 版本自愈 ----------
   旧版页面被浏览器 / CDN 边缘节点用 max-age=86400 强缓存，导致"改了代码但打开还是旧界面"。
   这里让脚本核对页面里的版本标记：不一致就一次性跳到带版本号的新地址，
   绕过浏览器与边缘节点的两层缓存。kg_healed 防止极端情况下死循环。 */
const APP_VER = 'shixizhi-1.0.0-preview.20261230g';
let HEALING = false;
(function selfHeal() {
  try {
    const meta = document.querySelector('meta[name="kg-app-ver"]');
    if ((meta && meta.getAttribute('content')) === APP_VER) return;
    if (sessionStorage.getItem('kg_healed') === APP_VER) return;
    sessionStorage.setItem('kg_healed', APP_VER);
    HEALING = true;
    location.replace('/index.html?v=' + APP_VER + (location.hash || ''));
  } catch (e) { }
})();

/* 注册 Service Worker：让页面导航与 js/css 一律重新校验网络，
   彻底摆脱本机 HTTP 缓存里的旧版本（仅 https 下生效，失败不影响正常使用）。 */
(function regSW() {
  try {
    if (!('serviceWorker' in navigator) || location.protocol !== 'https:') return;
    navigator.serviceWorker.register('/sw.js').catch(() => { });
  } catch (e) { }
})();

/* 暗色公式图分类：flag="tex" 里除了透明底公式 webp，还有白底黑字的 PNG。
   小的分数/符号图（HTML width<120）交给 style.css 反相+screen 变透明白字；
   图形推理/资料图这类大图保留白底原图，避免整图反相成负片翻转黑白关系。
   插入 DOM 时按 width 属性立即打标，无 width 的图等 load 后按 naturalWidth 补标。 */
(function markTexFigures() {
  function mark(img) {
    if (!img || img.tagName !== 'IMG' || img.getAttribute('flag') !== 'tex') return;
    var src = img.getAttribute('src') || '';
    if (!/\.png(?:[?#]|$)/i.test(src)) { img.classList.remove('tex-figure'); return; }
    var w = parseInt(img.getAttribute('width'), 10) || img.naturalWidth || 0;
    img.classList.toggle('tex-figure', w >= 120);
  }
  function scan(node) {
    if (!node || node.nodeType !== 1) return;
    if (node.tagName === 'IMG') { mark(node); return; }
    if (!node.querySelectorAll) return;
    var list = node.querySelectorAll('img[flag="tex"]');
    for (var i = 0; i < list.length; i++) mark(list[i]);
  }
  document.addEventListener('load', function (e) {
    var t = e.target;
    if (t && t.tagName === 'IMG') mark(t);
  }, true);
  if (window.MutationObserver) {
    new MutationObserver(function (muts) {
      for (var i = 0; i < muts.length; i++) {
        var nodes = muts[i].addedNodes;
        for (var j = 0; j < nodes.length; j++) scan(nodes[j]);
      }
    }).observe(document.documentElement, { childList: true, subtree: true });
  }
  scan(document.documentElement);
})();

/* ---------- 账号：用户名 + 密码登录，token 鉴权（服务端按账号隔离数据） ---------- */
let TOKEN = '';
let ME = null;   // 当前登录账号 {id,name,username}
try { TOKEN = localStorage.getItem('kg_token') || ''; } catch (e) { }
function tok() { return TOKEN || ''; }
function setTok(t) {
  TOKEN = t || '';
  try { if (t) localStorage.setItem('kg_token', t); else localStorage.removeItem('kg_token'); } catch (e) { }
}
/* ---------- 代看：陪伴者以只读视角看对方 ----------
   进入后每个 GET 自动带 as=目标账号，服务端把 need_uid 换成目标，
   于是总览 / 统计 / 错题本 / 收藏 / 浏览 / 考点这些数据页**不用改任何一行**就变成「他的数据」。
   写操作两道锁：这里 POST 直接抛，服务端 do_POST 也拒。
   用 sessionStorage 而不是 localStorage：同一台电脑开两个标签，一个看自己一个看对方不会互相串。 */
const VIEWAS_KEY = 'kg_viewas';
let VIEWAS = '', VIEWAS_NAME = '';
try {
  VIEWAS = sessionStorage.getItem(VIEWAS_KEY) || '';
  VIEWAS_NAME = sessionStorage.getItem(VIEWAS_KEY + '_n') || '';
} catch (e) { }
function viewAsOn() { return !!VIEWAS; }
function clearExpiredViewAs() {
  setViewAs('', '');
  if (VAS_TIMER) { clearInterval(VAS_TIMER); VAS_TIMER = null; }
  const h = (location.hash || '#/').split('?')[0];
  if (h === '#/') viewDashboard().catch(e => fatal((e && e.message) || e));
  else location.hash = '#/coach';
}
function setViewAs(uid, name) {
  VIEWAS = uid || ''; VIEWAS_NAME = name || '';
  try {
    if (uid) {
      sessionStorage.setItem(VIEWAS_KEY, uid);
      sessionStorage.setItem(VIEWAS_KEY + '_n', VIEWAS_NAME);
    } else {
      sessionStorage.removeItem(VIEWAS_KEY);
      sessionStorage.removeItem(VIEWAS_KEY + '_n');
    }
  } catch (e) { }
  document.documentElement.setAttribute('data-viewas', VIEWAS ? '1' : '');
  // 顶栏 / 侧栏立刻跟着切换：退出查看或切人时不用等下一次路由
  try { renderCoachShell(); } catch (e) { }
  try { renderNav(); syncWorkspaceSignature(); } catch (e) { }
}
/* 代看时侧栏只留「看数据」的入口：答题类（练习/复习/模考）、设置、陪伴者本身都收起来，
   避免点进去一个注定不能用的页面。 */
const VIEWAS_NAV_OK = ['#/wrongbook', '#/favorites', '#/browse', '#/kadian'];
const VIEWAS_BLOCK = ['#/learn', '#/study', '#/review', '#/exam', '#/materials', '#/settings', '#/coach', '#/coach/encourage', '#/papers', '#/bank/manage'];

function withU(p) {
  let s = p + (p.indexOf('?') >= 0 ? '&' : '?') + 'token=' + encodeURIComponent(tok());
  if (VIEWAS) s += '&as=' + encodeURIComponent(VIEWAS);   // 代看：读接口一律改成查对方
  return s;
}

/* 统一的失败语义：接口不通就抛异常，交给 nav() 的 catch 显示"重试"。
   以前这里返回 {}，调用方直接取字段就抛 TypeError，而异常没人接，
   页面永远停在"加载中…"——这正是线上偶发空白的真实原因。 */
class ApiError extends Error {
  constructor(msg, status) { super(msg); this.status = status; this.name = 'ApiError'; }
  // 很多地方写的是 '收藏失败：' + e，默认会拼成「ApiError: xxx」。统一只留人话。
  toString() { return this.message; }
}
async function API(p) {
  let r;
  try { r = await fetch(withU(p)); }
  catch (e) {
    // 手机切网 / 锁屏常把在途请求直接掐断，浏览器只给一个 TypeError。
    // GET 是幂等的，等 400ms 再取一次，别让用户看到「网络连接失败」。
    await new Promise(s => setTimeout(s, 400));
    try { r = await fetch(withU(p)); }
    catch (e2) { throw new ApiError('网络连接失败，请检查网络后重试', 0); }
  }
  if (r.status === 401) { onExpired(); throw new ApiError('登录已失效', 401); }
  if (r.status === 403) {
    const body = await r.json().catch(() => ({}));
    if (body.code === 'viewas_expired') {
      if (VIEWAS) clearExpiredViewAs();
      const error = new ApiError(body.error || '代看权限已失效，请返回陪伴页重新进入', 403);
      error.viewasExpired = true;
      throw error;
    }
  }
  if (r.status === 414) throw new ApiError('请求内容过长，请刷新页面后重试', 414);
  if (!r.ok) throw new ApiError('服务器返回 ' + r.status + '，请稍后重试', r.status);
  try { return await r.json(); }
  catch (e) { throw new ApiError('服务器返回数据异常，请重试', r.status); }
}
async function POST(p, b) {
  // 代看只读：这里先拦一道，用户点到的写操作会立刻得到明确提示，
  // 也保证不会把「看着他的界面」写成「动了我自己的数据」。
  if (VIEWAS) throw new ApiError('查看视角下只能看，不能修改（答题、笔记、收藏都会写进对方账号）', 403);
  let r;
  try {
    r = await fetch(p, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(Object.assign({}, b, { token: tok() })),
    });
  } catch (e) { throw new ApiError('网络连接失败，请检查网络后重试', 0); }
  if (r.status === 401) { onExpired(); throw new ApiError('登录已失效', 401); }
  if (!r.ok) throw new ApiError('服务器返回 ' + r.status + '，请稍后重试', r.status);
  try { return await r.json(); }
  catch (e) { throw new ApiError('服务器返回数据异常，请重试', r.status); }
}
function onExpired() { setTok(''); showLogin('登录已失效，请重新登录'); }
const esc = (s) => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
/* 题头来源标签：地区未标注时只显示年份，不再露出占位问号；都缺才写「来源未标注」。 */
const srcLabel = (o) => [o && o.region, o && o.year].map(x => String(x == null ? '' : x).trim()).filter(Boolean).join(' ') || '来源未标注';
/* 选项正文：题库里部分选项的 label/html 就是字母本身（如 {"key":"A","label":"A","html":"A"}），
   左侧已有 <span class="k">A</span> 字母徽标，正文再显示一次会变成「A A」重复字母。
   这里当正文恰好等于选项 key 时留空，只保留左侧字母徽标。（纯显示修正，不碰判分） */
function optBody(o) {
  const raw = String(o.html || esc(o.label || '') || '').trim();
  return raw === String(o.key || '') ? '' : raw;
}
/* 视图容器：所有 viewXxx 都往这里写。外层 #app 只负责宽度与内边距，
   代看时的只读条 / 实时卡（#coach-shell）挂在它上面，因此不会被视图重绘冲掉。 */
const app = document.getElementById('app-body');
document.getElementById('skip-to-content')?.addEventListener('click', () => {
  document.getElementById('app').focus();
});
let BOOT = null;

const state = { session: null, exam: null, ink: Object.create(null), inkTxt: Object.create(null), inkRef: null, ul: Object.create(null), gradeCtx: null, reportAnaOpen: false };

/* ---------- 功能2：限时模式配置 ---------- */
const LIMIT_DEFAULT = {
  '言语理解与表达': 45, '判断推理': 40, '数量关系': 90,
  '资料分析': 60, '常识判断': 30, '政治理论': 45,
};
function loadLimits() {
  try { return Object.assign({}, LIMIT_DEFAULT, JSON.parse(localStorage.getItem('kg_limits') || '{}')); }
  catch (e) { return Object.assign({}, LIMIT_DEFAULT); }
}
function saveLimits(o) { try { localStorage.setItem('kg_limits', JSON.stringify(o)); } catch (e) { } cloudSchedule(); }
let LIMIT_ON = false;
try { LIMIT_ON = localStorage.getItem('kg_limit_on') === '1'; } catch (e) { }

/* ---------- 每次做题数（与「每日目标」分开设置） ---------- */
const SESSION_SIZE_KEY = 'kg_session_size';
const SESSION_SIZE_DEFAULT = 15;      // 每组题量默认 15 题
const GOAL_DEFAULT = 120;             // 每日目标默认 120 题
function clampSessionSize(v) { return Math.max(1, Math.min(200, Math.round(+v || SESSION_SIZE_DEFAULT))); }
function loadSessionSize() {
  try { const v = +localStorage.getItem(SESSION_SIZE_KEY); return clampSessionSize(v || SESSION_SIZE_DEFAULT); }
  catch (e) { return SESSION_SIZE_DEFAULT; }
}
function saveSessionSize(v) {
  const n = clampSessionSize(v);
  try { localStorage.setItem(SESSION_SIZE_KEY, String(n)); } catch (e) { }
  cloudSchedule(); return n;
}

/* ---------- 答题区宽度（PC 可调：窄 / 标准 / 宽 / 满屏） ---------- */
const READW_KEY = 'kg_readw';
const READW_ORDER = ['narrow', 'normal', 'wide', 'full'];
const READW_LABEL = { narrow: '窄', normal: '标准', wide: '宽', full: '满屏' };
function getReadW() {
  try { const v = localStorage.getItem(READW_KEY); return READW_ORDER.indexOf(v) >= 0 ? v : 'normal'; }
  catch (e) { return 'normal'; }
}
function setReadW(v) {
  const w = READW_ORDER.indexOf(v) >= 0 ? v : 'normal';
  try { localStorage.setItem(READW_KEY, w); } catch (e) { }
  document.documentElement.setAttribute('data-readw', w);
  cloudSchedule();
  return w;
}

/* ---------- PC 端右键快捷画笔（右键切画笔 / 双击切橡皮 / 滚轮调粗细） ---------- */
const RMOUSE_KEY = 'kg_rmouse';
const RMOUSE_DEFAULT = true;
function getRmouse() {
  try { const v = localStorage.getItem(RMOUSE_KEY); return v === null ? RMOUSE_DEFAULT : v === '1'; }
  catch (e) { return RMOUSE_DEFAULT; }
}
function setRmouse(on) {
  try { localStorage.setItem(RMOUSE_KEY, on ? '1' : '0'); } catch (e) { }
  cloudSchedule();
  return !!on;
}
/* 设置页控件回显（云端恢复后也要跟着变） */
function syncRmouseBtn() {
  const b = document.getElementById('st-rmouse'); if (!b) return;
  const on = getRmouse();
  b.textContent = on ? '已开启 · 点击关闭' : '已关闭 · 点击开启';
  b.className = 'btn ' + (on ? 'ok' : 'ghost');
  const tip = document.getElementById('st-rmouse-tip');
  if (tip) tip.textContent = on ? '右键手势已启用：右键切画笔、双击切橡皮、滚轮调粗细' : '右键为浏览器默认菜单，不启用手势';
}
function syncReadWSeg() {
  document.querySelectorAll('#st-readw .seg-btn').forEach(b => {
    const on = b.dataset.w === getReadW();
    b.classList.toggle('on', on); b.setAttribute('aria-checked', String(on));
  });
}

/* ---------- 功能4：搜索历史（最近 5 条） ---------- */
function loadSearchHist() {
  try { const a = JSON.parse(localStorage.getItem('kg_search_hist') || '[]'); return Array.isArray(a) ? a.slice(0, 5) : []; }
  catch (e) { return []; }
}
function pushSearchHist(kw) {
  try {
    const a = loadSearchHist().filter(x => x !== kw); a.unshift(kw);
    localStorage.setItem('kg_search_hist', JSON.stringify(a.slice(0, 5)));
  } catch (e) { }
}

/* ---------- 功能5：下载 Markdown ---------- */
function downloadMd(filename, text) {
  const blob = new Blob([text || ''], { type: 'text/markdown;charset=utf-8' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob); a.download = filename;
  document.body.appendChild(a); a.click();
  setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 500);
}

const MODE_LABEL = { new: '新题', mix: '智能复习', review: '复习', wrong: '错题重练', wrongredo: '错题重练', wrongreview: '错题复习', fav: '收藏练习', material: '材料组题', exam: '模拟考试' };
/* 记忆曲线四档：值对应 SM2 评分（1 again / 3 hard / 4 good / 5 easy），顺序对应键盘 1/2/3/4 */
const GRADE_DEF = [{ v: 1, n: '忘记', key: 'again' }, { v: 3, n: '困难', key: 'hard' }, { v: 4, n: '一般', key: 'good' }, { v: 5, n: '熟悉', key: 'easy' }];
let REVIEW_PREFS = { daily_limit: 40, intervals: { again: 1, hard: 1, good: 3, easy: 5 } };
function gradeIntervalDays(grade) {
  const item = GRADE_DEF.find(x => x.v === +grade);
  /* 没有服务端给的 review_intervals 时的兜底（练习/错题重练的档位条）。
     用户把四档天数填反时也要保证 困难 < 一般 < 熟悉，别让按钮上出现「困难更远」。 */
  const cfg = REVIEW_PREFS.intervals || {};
  const again = Math.max(1, Number(cfg.again || 1));
  const good = Math.max(2, Number(cfg.good || 3));
  const hard = Math.max(1, Math.min(Number(cfg.hard || 1), good - 1));
  const easy = Math.max(good + 1, Number(cfg.easy || 5));
  const days = { again, hard, good, easy }[item?.key] ?? 1;
  return Math.max(1, Number(days) || 1);
}
function gradeDueLabel(grade, card) {
  const table = card && card.review_intervals;
  const predicted = table && table[String(grade)];
  if (predicted !== undefined && predicted !== null) {
    const days = Math.max(1, Number(predicted));
    return days === 1 ? '1 天后' : `${days} 天后`;
  }
  const days = gradeIntervalDays(grade);
  return days === 1 ? '1 天后' : `${days} 天后`;
}
/* 四档间隔必须现算。卡片是会话开始时抓的，隔十几分钟再回来（或跨版本修复前后），
   卡片上的 review_intervals 就是旧数字——「困难」比「一般」还远的老毛病会一直显示，
   哪怕服务端早已改对。恢复会话时把队列剩下的题重新问一遍；问不到就删掉旧表，
   退回到按设置算的天数（那个顺序已经被 normalize 过，不会倒挂）。 */
async function syncReviewIntervals(S) {
  if (!isRev(S)) return;
  const rest = (S.queue || []).slice(S.idx || 0).filter(Boolean);
  const ids = rest.map(c => c.id).filter(Boolean);
  if (!ids.length) return;
  try {
    const d = await POST('/api/review-intervals', { ids });
    const tables = (d && d.tables) || {};
    rest.forEach(c => {
      if (tables[String(c.id)]) c.review_intervals = tables[String(c.id)];
      else delete c.review_intervals;
    });
    if (state.session === S && S.phase === 'question') renderCard();
  } catch (e) {
    rest.forEach(c => delete c.review_intervals);
  }
}
/* 四档天数的「奖惩版」：这题刚选完选项，把客观对错一并带上再问一遍，
   答对拉长、答错缩短。服务端只把倍率乘在本次到期日上，四档编号不变。
   只在「揭晓答案」那一刻问一次，且一定在 renderOptions 之前 await 完成——
   第一次画出来就是奖惩后的数字，不需要「先画旧值再就地改」的二次刷新。 */
async function refreshReviewIntervals(S, c, answer) {
  if (!isRev(S) || !c || !c.id) return;
  try {
    const body = { ids: [c.id] };
    if (answer) body.answer = answer;      // 不传 = 没选选项，与旧口径逐档一致
    const d = await POST('/api/review-intervals', body);
    const t = (d && d.tables) || {};
    if (t[String(c.id)]) c.review_intervals = t[String(c.id)];
  } catch (e) { /* 网络失败就保留卡片上那份，只影响文案精度 */ }
}
const GRADE_BY_KEY = { '1': 1, '2': 3, '3': 4, '4': 5 };
/* 揭晓答案后有一小段「不接评分」的窗口：连点 / 长按重复触发的第二下会落到
   刚出现的档位条上，最常见的落点就是「困难」。0.3 秒足够挡住误触，又不影响正常评分。 */
const GRADE_ARM_MS = 320;
function gradeReady(S) { return !S || !S.gradeArmedAt || Date.now() >= S.gradeArmedAt; }
/* 复习模式点选项答对时，自动写进记忆曲线的档位：熟悉程度 3 =「一般」(good)，即 SM2 的 grade 4。
   想改成答对记「困难」就把这里换成 3，记「熟悉」换成 5。 */
/* 复习键盘：作答前 1-4 选 A-D（作答后同一个键改为选掌握程度） */
const KEY2OPT = { '1': 'A', '2': 'B', '3': 'C', '4': 'D' };
/* 复习默认档位「一般」。v1.13.3 起不再自动使用：选完选项必须由用户自己选掌握程度，
   这里只留作「报告页补写」等兜底场景的默认强度。 */
const REV_AUTO_GRADE = 4;
const REV_AUTO_GRADE_NAME = (GRADE_DEF.find(x => x.v === REV_AUTO_GRADE) || {}).n || '一般';

/* ---------- 练习 session 快照（继续上次刷题 / 多端续做） ---------- */
const SS_KEY = 'kg_session_v1';
/* 账号里的「骨架版」快照（只有题号，没有题干）：换设备接着做靠它。
   整组题干传上去太重——复习一组最多 500 道，每答一题上传一次手机扛不住；
   恢复时按题号把题干重新取回来（POST /api/session/cards）。 */
const SSC_KEY = 'kg_session_v1:cloud';
const SS_CLOUD = 'main';
let SS_PUSH_TIMER = null;
let SS_LAST_MERGE = 0;
/* 快照按「自己 / 代看的谁」分键：否则陪伴者点进练习页会覆盖自己未交的卷子，
   或者把对方的半套卷当成自己的接着做（快照里带 gid，服务端会认它）。 */
function ssKey() { return VIEWAS ? SS_KEY + ':as:' + VIEWAS : SS_KEY; }
/* 答题模式：instant = 边答边对（选完立即显示答案与解析）；deferred = 先答后对（整组做完统一判分出报告） */
const ANSWER_MODE_KEY = 'kg_answer_mode';
function getAnswerMode() { try { return localStorage.getItem(ANSWER_MODE_KEY) === 'deferred' ? 'deferred' : 'instant'; } catch (e) { return 'instant'; } }
function setAnswerMode(m) {
  const mode = m === 'deferred' ? 'deferred' : 'instant';
  try { localStorage.setItem(ANSWER_MODE_KEY, mode); } catch (e) { }
  cloudSchedule();
  prefsPushNow().catch(e => console.warn('答题模式偏好同步失败：', e));
}
function isDeferred(S) { return !!(S && S.answerMode === 'deferred' && !isRev(S)); }
/* 复习态：mode=review / wrongreview，或通过「再复习今天做过的题」等入口进入的 ids 组 —— 可点选项作答（答对即跳题），也可凭回忆直接自评 */
function isRev(S) { return !!S && (S.mode === 'review' || S.mode === 'wrongreview' || !!S.revMode); }
const ANSWER_MODE_TIP = {
  instant: '边答边对：选完选项立即显示对错与解析，再按记忆强度自评。',
  deferred: '先答后对：作答时不提示对错，整组做完交卷后给出正确率报告，可查看错题解析或全部解析。',
};
/* 一组还剩多少题：本地快照带整组题目(queue)，云端骨架只有题号(qids)。 */
function sessionCount(o) {
  if (!o) return 0;
  if (o.queue && o.queue.length) return o.queue.length;
  return Math.max((o.qids || []).length, +o.qcount || 0);
}
/* 当前一组 → 快照对象。queue 是整组题目，上传云端前会被剥掉（见 sessionPortable）。 */
function sessionSnapshot() {
  const S = state.session;
  if (!S || !S.queue || !S.queue.length || S.submitted) return null;
  return {
    kind: 'study', mode: S.mode, cfg: S.cfg || {}, revMode: !!S.revMode,
    queue: S.queue, idx: S.idx,
    tally: S.tally, marked: Array.from(S.marked || []),
    answerMode: S.answerMode, answers: S.answers || {}, spent: S.spent || {},
    gid: S.gid || '', rev: S.rev || {},
    // 模拟考试的截止时间与暂停点跟着快照走：刷新 / 切后台 / 换设备回来，倒计时还是原来那条命，
    // 暂停期间流逝的时间会在恢复时补回 examDeadline（与本题/累计计时共用同一个暂停开关）
    examMeta: S.examMeta || null, examDeadline: S.examDeadline || 0, examPausedAt: S.examPausedAt || 0,
    reviewDurationMs: S.reviewDurationMs || 0, reviewTarget: S.reviewTarget || 0, reviewCount: S.reviewCount || 0,
    reviewPoolDone: !!S.reviewPoolDone, reviewEnded: !!S.reviewEnded,
    reviewCounted: Array.from(S.reviewCounted || []),
    savedAt: Date.now(), cAcc: allElapsed(S), qAcc: qElapsed(S), qQid: S.qQid || null,
    qTimes: S.qTimes || {},
    qids: S.queue.map(c => c && c.id).filter(Boolean), qcount: S.queue.length,
  };
}
/* 上传云端的那一份：题干不上传，只留题号。 */
function sessionPortable(o) {
  if (!o) return null;
  const p = Object.assign({}, o);
  delete p.queue;
  return p;
}
function saveSession() {
  const o = sessionSnapshot(); if (!o) return;
  try { localStorage.setItem(ssKey(), JSON.stringify(o)); } catch (e) { /* 隐私模式等：静默降级 */ }
  try { sessionPushSoon(); } catch (e) { }   // 账号里留一份骨架，换设备才接得上
}
function readSnap(key) {
  if (!key) return null;
  try {
    const s = localStorage.getItem(key); if (!s) return null;
    const o = JSON.parse(s);
    if (!o || o.kind !== 'study') return null;
    const n = sessionCount(o);
    if (!n || o.idx >= n) return null; // 空组 / 已全部做完
    return o;
  } catch (e) { return null; }
}
/* 本机与账号里各存一份，谁新听谁的：只有在另一台设备上接着做过，云端才会更新。 */
function loadSession() {
  const local = readSnap(ssKey());
  const cloud = VIEWAS ? null : readSnap(SSC_KEY);
  if (local && cloud) return (+cloud.savedAt || 0) > (+local.savedAt || 0) ? cloud : local;
  return local || cloud;
}
function loadSeen() {
  try { const a = JSON.parse(localStorage.getItem('kg_seen') || '[]'); return Array.isArray(a) ? a : []; }
  catch (e) { return []; }
}
function addSeen(qids) {
  try {
    const s = new Set(loadSeen());
    qids.forEach(q => s.add(String(q)));
    localStorage.setItem('kg_seen', JSON.stringify(Array.from(s).slice(-800))); // 仅保留近期 800 个
    cloudSchedule();
  } catch (e) { /* 隐私模式降级 */ }
}

function clearSession() {
  try { localStorage.removeItem(ssKey()); } catch (e) { }
  if (!VIEWAS) { try { localStorage.removeItem(SSC_KEY); } catch (e) { } }
  try { sessionPushClear(); } catch (e) { }   // 账号里那份一起收掉，否则换设备还会「续」到已做完的组
}
/* ---------- 多端续做：进度写进账号 ---------- */
/* 作答 / 切题都会走 saveSession，这里 1.5 秒合并一次，别每题一次请求。 */
function sessionPushSoon() {
  if (!ME || !tok() || VIEWAS) return;
  clearTimeout(SS_PUSH_TIMER);
  SS_PUSH_TIMER = setTimeout(() => { SS_PUSH_TIMER = null; sessionPushNow().catch(() => { }); }, 1500);
}
function sessionPushNow() {
  if (!ME || !tok() || VIEWAS) return Promise.resolve({ ok: false });
  const o = sessionSnapshot(); if (!o) return Promise.resolve({ ok: false });
  return POST('/api/session', { key: SS_CLOUD, data: sessionPortable(o) }).catch(() => ({ ok: false }));
}
function sessionPushClear() {
  if (!ME || !tok() || VIEWAS) return;
  clearTimeout(SS_PUSH_TIMER); SS_PUSH_TIMER = null;
  POST('/api/session', { key: SS_CLOUD, clear: 1 }).catch(() => { });
}
/* 关页面 / 切后台：用 sendBeacon 把还没发出去的那一份送走 ——
   1.5 秒的定时器在关页面时会被系统直接掐掉，进度就丢了。 */
function sessionBeacon() {
  if (!SS_PUSH_TIMER || !ME || !tok() || VIEWAS) return;
  clearTimeout(SS_PUSH_TIMER); SS_PUSH_TIMER = null;
  const o = sessionSnapshot(); if (!o) return;
  const body = JSON.stringify({ key: SS_CLOUD, data: sessionPortable(o), token: tok() });
  try {
    if (navigator.sendBeacon && navigator.sendBeacon('/api/session', new Blob([body], { type: 'application/json' }))) return;
  } catch (e) { /* 老浏览器没有 sendBeacon：退回普通请求 */ }
  POST('/api/session', { key: SS_CLOUD, data: sessionPortable(o) }).catch(() => { });
}
/* 和账号里的进度对一次：另一台设备做到哪儿，本机总览页就要显示哪儿。
   返回 true 表示云端更新（总览需要重画，「继续上次刷题」才会出现）。 */
async function sessionMergeFromCloud() {
  if (!ME || !tok() || VIEWAS) return false;
  SS_LAST_MERGE = Date.now();
  const local = readSnap(ssKey());
  let remote = null;
  try {
    const r = await API('/api/session?key=' + SS_CLOUD);
    if (r && r.ok && r.data && r.data.kind === 'study') remote = r.data;
  } catch (e) { return false; }
  const localAt = (local && +local.savedAt) || 0;
  const remoteAt = (remote && +remote.savedAt) || 0;
  if (remote && remoteAt > localAt) {
    try { localStorage.setItem(SSC_KEY, JSON.stringify(remote)); } catch (e) { }
    return true;
  }
  if (!remote) {
    // 账号里已经没有进行中的组（在别的设备上做完了 / 清掉了）：本机这份骨架也该作废，
    // 否则会「续」到一组已经交过卷的题，再做一遍就把成绩和记忆曲线重算了。
    try { localStorage.removeItem(SSC_KEY); } catch (e) { }
    if (local) sessionPushSoon();
    return false;
  }
  // 本机更新：说明这台机器上有还没推上去的进度，直接推上去，别的设备才接得上
  if (local && localAt > remoteAt) sessionPushSoon();
  return false;
}
/* 云端骨架只有题号：先把题干按原顺序取回来，再交给 applySession 恢复。 */
async function hydrateSession(o) {
  const ids = (o.qids || []).slice(0, 600);
  if (!ids.length) return null;
  let r;
  try { r = await POST('/api/session/cards', { ids, mode: o.mode || '' }); }
  catch (e) { return null; }
  const all = (r && r.cards) || [];
  if (!all.length) return null;
  // 已被丢弃的题不能回到续做队列：另一台设备 / 详情页丢弃后，旧快照里可能还留着它。
  // 按原 qids 顺序算清「当前题号之前被剔掉几道」，再把题号收进有效范围。
  const origIds = (o.qids && o.qids.length) ? o.qids.map(String) : all.map(c => String(c.id));
  const oldIdx = Math.max(0, +o.idx || 0);
  const before = new Set(origIds.slice(0, oldIdx));
  const cards = all.filter(c => !c.dropped);
  if (!cards.length) return null;
  const droppedBefore = all.filter(c => c.dropped && before.has(String(c.id))).length;
  const n = cards.length;
  const idx = Math.min(Math.max(0, oldIdx - droppedBefore), n - 1);
  return Object.assign({}, o, { queue: cards, qcount: n, idx });
}
/* 本机快照带完整题干，不经过 hydrateSession：恢复前先向账号要一份已丢弃 qid 清单，
   把队列里的丢弃题剔掉（丢弃题在练习里已被排除，留在队列里就是「点开也做不了」）。 */
async function filterDroppedSession(o) {
  if (!o || !o.queue || !o.queue.length || !ME || !tok() || VIEWAS) return o;
  let qids = null;
  try {
    const r = await API('/api/discarded');
    if (r && Array.isArray(r.qids)) qids = new Set(r.qids.map(String));
  } catch (e) { return o; }
  if (!qids || !qids.size) return o;
  const oldIdx = Math.max(0, +o.idx || 0);
  let before = 0, removed = 0;
  const queue = o.queue.filter((c, i) => {
    const bad = c && qids.has(String(c.qid));
    if (bad) { removed++; if (i < oldIdx) before++; }
    return !bad;
  });
  if (!removed) return o;
  if (!queue.length) return Object.assign({}, o, { queue: [], qcount: 0, idx: 0 });
  const idx = Math.min(Math.max(0, oldIdx - before), queue.length - 1);
  return Object.assign({}, o, { queue, qcount: queue.length, idx });
}
async function resumeSession() {
  let o = loadSession();
  if (!o) { clearSession(); return; }
  if (!o.queue || !o.queue.length) {
    loading('恢复上次进度…');
    try { o = await hydrateSession(o); } catch (e) { o = null; }
  } else {
    o = await filterDroppedSession(o);
    if (o && (!o.queue || !o.queue.length)) o = null;
  }
  if (!o) {
    clearSession();
    toast('上次的进度已失效，请重新开始');
    nav().catch(() => { });
    return;
  }
  applySession(o);
}
function applySession(o) {
  // 修复「继续上次刷题」按了没反应：恢复路径必须补齐 session 全部字段，
  // 否则 renderCard 里 S.marked.has() / S.times.push() 抛 TypeError，页面停在原地。
  state.session = {
    mode: o.mode, cfg: o.cfg || {}, revMode: !!o.revMode, queue: o.queue, idx: o.idx,
    phase: 'question', chosen: null, full: null,
    tally: o.tally || { done: 0, right: 0, wrong: 0 },
    marked: new Set(o.marked || []),
    limitOn: !!(o.cfg && o.cfg.limitOn),
    limits: (o.cfg && o.cfg.limits) || loadLimits(),
    ids: (o.cfg && o.cfg.ids) || null,
    cAcc: +o.cAcc || 0, cRun: 0, qAcc: +o.qAcc || 0, qRun: 0, qQid: o.qQid || null, qTimes: o.qTimes || {}, times: [], timeoutN: 0,
    answerMode: o.answerMode === 'deferred' ? 'deferred' : 'instant',
    answers: o.answers || {}, spent: o.spent || {}, fulls: {}, submitted: false,
    rev: o.rev || {},
    gid: o.gid || '',
    examMeta: o.examMeta || null,
    examDeadline: +o.examDeadline || 0,
    examPausedAt: +o.examPausedAt || 0,
    reviewDurationMs: +o.reviewDurationMs || 0, reviewTarget: Math.max(0, Math.floor(+o.reviewTarget || 0)), reviewCount: +o.reviewCount || 0,
    reviewPoolDone: !!o.reviewPoolDone, reviewEnded: !!o.reviewEnded,
    reviewCounted: new Set(o.reviewCounted || []),
  };
  try {
    loadInkStore();                 // 同一标签页刷新后，本次答题已画的笔迹接回来
    loadUlStore();                  // 划线一起接回来
    renderCard();
    ensureGid(state.session);        // 老快照没有组号：补建一组，回溯才接得上
    syncReviewIntervals(state.session);   // 快照里的四档天数可能已经过期，重新算
    saveSession();                  // 恢复到本机后立即落盘：下次这台机器上还是这份进度
  } catch (e) {
    // 快照损坏 / 结构不兼容：清理后回总览，保证按钮永远不会「没反应」
    console.error('恢复练习失败，已清理本地快照', e);
    state.session = null;
    clearSession();
    try { viewDashboard(); } catch (e2) { location.hash = '#/'; }
  }
}

/* ---------- router ---------- */
/* 回到总览（暂时退出 / 收工）。
   练习与复习都是「就地渲染」的，不改地址：#/study 进来时 hash 是 #/study，
   但从总览「继续上次刷题」、今日回溯「重做本组」进来时 hash 本来就是 #/ ——
   这时只设 location.hash = '#/' 不产生任何变化，也就不会触发 hashchange，
   按钮看起来「点了没反应」。所以统一走这里：先落盘，再看 hash 决定交给路由
   还是手动补一遍「离开练习页」的清理、直接渲染总览。 */
async function backToDashboard() {
  try { saveSession(); } catch (e) { }   // 本组进度落盘，总览点「继续上次刷题」能接着做
  const h = (location.hash || '#/').split('?')[0];
  if (h !== '#/') { location.hash = '#/'; return; }   // hash 变了：交给 route() 正常渲染
  // hash 已经是 #/：不会再有 hashchange，手动补 route() 离开练习页那一套
  try { pauseClock(); } catch (e) { }              // 结算并暂停本题计时
  try { captureInk(); } catch (e) { }              // 本题笔迹留存，回来还看得到
  try { flushReportGrades(); } catch (e) { }       // 报告页没自评的题按默认强度补写
  state.gradeCtx = null;
  try {
    await viewDashboard();                         // 内部 stSettle 会把学习时长落库
    stSync();
  } catch (e) {
    console.error('[backToDashboard]', e);
    fatal((e && e.message) || e);
  }
}
/* 任何视图抛错都不能让页面停在"加载中…"：统一兜住并给重试入口。 */
async function nav() {
  try {
    const r = await route();
    stSync();      // 新页面已经渲染完：把「离开学习页」剩下的零头落库（此时答题页/报告页已不在屏幕上）
    return r;
  } catch (e) {
    if (e && e.status === 401) return;          // 已跳登录，无需重复提示
    if (e && e.viewasExpired) return;           // 已清除视角并返回自己的页面
    console.error('[nav]', e);
    fatal((e && e.message) || e);
  }
}
function route() {
  if (state.tpoll) { clearInterval(state.tpoll); state.tpoll = null; }   // 离开陪伴者页：停掉轮询
  let h = (location.hash || '#/').split('?')[0];
  // 旧「老师/陪伴者」链接兼容：统一跳到新的陪伴者模块
  if (h === '#/teacher') { location.hash = '#/coach'; return; }
  if (h === '#/teacher/student') { location.hash = '#/coach/peer' + (location.hash.split('?')[1] ? '?' + location.hash.split('?')[1] : ''); return; }
  if (h === '#/teacher/encourage') { location.hash = '#/coach/encourage'; return; }
  stSync();              // 学习时长：离开学习页立刻停表并把零头落库
  pauseClock();          // 离开练习页：结算并暂停计时，回来时从暂停处继续
  captureInk();          // 离开练习页：本题笔迹留在本次答题里，回来还能看到
  try { flushReportGrades(); } catch (e) { }   // 离开报告：没自评的题按默认强度补写
  state.gradeCtx = null;
  // 代看中不放开答题 / 设置 / 陪伴者本身：这些页面要么注定不能用，要么属于我的私有设置
  if (VIEWAS && VIEWAS_BLOCK.indexOf(h) >= 0) {
    toast('查看视角下只看数据，答题与设置请先退出');
    location.hash = '#/';
    return;
  }
  syncNavActive(h);
  if (h === '#/coach') return viewCoach();
  if (h === '#/coach/peer') {
    const sid = new URLSearchParams(location.hash.split('?')[1] || '').get('uid');
    if (sid && sid === VIEWAS) return viewDashboard();     // 刷新 / 返回时还停在他的视角
    return enterViewAs(sid);
  }
  if (h === '#/coach/encourage') return viewTeacherEncourage();
  if (h === '#/') return viewDashboard();
  if (h === '#/learn' || h === '#/bank') return viewSectionHub(h === '#/learn' ? 'learn' : 'bank');
  if (h === '#/study') return viewStudy();
  if (h === '#/papers') return viewPapers();
  if (h === '#/bank/manage') return viewBankManage();
  if (h === '#/review') return viewReviewSetup();
  if (h === '#/browse') return viewBrowse();
  if (h === '#/kadian') return viewKadian();
  if (h === '#/wrongbook') return viewWrongbook();
  if (h === '#/favorites') return viewFavorites();
  if (h === '#/exam') return viewExam();
  if (h === '#/materials') return viewMaterials();
  if (h === '#/doubts') return viewDoubts();
  if (h === '#/stats') return viewSectionHub('learn', { openStats: true });
  if (h === '#/today') return viewToday();
  if (h === '#/settings') return viewSettings();
  if (h === '#/detail') {
    const qd = new URLSearchParams(location.hash.split('?')[1] || '');
    return viewDetail(+qd.get('id'), qd.get('from') || '');
  }
  viewDashboard();
}
window.addEventListener('hashchange', () => { nav(); });

/* ---------- side stats ---------- */
async function refreshSide() {
  try {
    const s = await API('/api/stats');
    syncDueNav(s.due_review);
    return s;
  } catch (e) { return null; }
}

function loading(t = '加载中…') { app.innerHTML = `<div class="loading">${t}</div>`; }
function fatal(e) { app.innerHTML = `<div class="card" style="border-color:var(--bad)">出错了：${esc(String(e))}
  <div class="row" style="margin-top:14px"><button class="btn ghost" onclick="location.reload()">重试</button></div></div>`; }

function workspaceHead(title, description, backHref = '', backLabel = '', actions = '') {
  return `<header class="work-head workspace-head">
    <div>
      ${backHref ? `<a class="work-text-link workspace-back" href="${backHref}">${uiIcon('arrow')} ${backLabel}</a>` : ''}
      <h1>${esc(title)}</h1>
      ${description ? `<p class="sub">${esc(description)}</p>` : ''}
    </div>
    ${actions ? `<div class="workspace-actions">${actions}</div>` : ''}
  </header>`;
}

/* ---------- dashboard ---------- */
function dashboardLocalDay(offset = 0) {
  const date = new Date();
  date.setDate(date.getDate() + offset);
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
}

const DASH_HEAT_DAYS = 180;
const DASH_HEAT_API = `/api/heatmap?days=${DASH_HEAT_DAYS}`;
/* 各模块正确率趋势：接口一次返回从最早有效作答日到今天的全量日粒度数据（每日已判分题数 counts +
   答对题数 hits），前端本地切片（全部 / 本月 / 自定义日期）与分桶（按日 / 每 N 天合并），切换零请求；
   小数只在 trendPct(c, n) 算一次。 */
const TREND_API = '/api/stats/module-trend';
/* 按题粒度的作答序列接口：只在需要时（首次切到「按题」或偏好就是按题）懒加载一次，
   之后切范围 / 切题数 / 切模块都走本地分桶，零请求。 */
const TREND_SEQ_API = '/api/stats/module-trend-seq';
const TREND_RANGE_KEY = 'kg_trend_range';          // 'all' | 'month' | 'custom'
const TREND_FROM_KEY = 'kg_trend_from';            // 自定义起止（YYYY-MM-DD）
const TREND_TO_KEY = 'kg_trend_to';
const TREND_GRAN_KEY = 'kg_trend_gran';            // '1' | '3' | '7' | 'q' | 'custom'
const TREND_GRAN_N_KEY = 'kg_trend_gran_n';        // 自定义合并天数 2..31
const TREND_GRAN_MIN = 2;
const TREND_GRAN_MAX = 31;
const TREND_QN_KEY = 'kg_trend_qn';                // 按题粒度：每几题一组 5..100
const TREND_QN_DEFAULT = 20;                       // 默认每 20 题一组
const TREND_QN_MIN = 5;
const TREND_QN_MAX = 100;
const TREND_SEQ_MAX = 50000;                       // 单模块题序上限（与服务端截断同一上限）
const TREND_RANGE_NAME = { all: '全部时间', month: '本月', custom: '自定义' };
const TREND_MOD_NAMES = ['判断推理', '言语理解与表达', '数量关系', '资料分析', '常识判断', '政治理论'];
const TREND_PL = 38;                       // Y 轴标签恒为 0%..100%（≤4 字符）→ PL 固定 38，不随数据变
const TREND_DOT_MAX = 45;                  // 桶数 ≤ 45 时逐点画圆点；更多时只标末点与悬停点
const isInt = v => typeof v === 'number' && Number.isInteger(v);

function bindDashboardHeatmap(body, request) {
  const today = dashboardLocalDay();
  const first = dashboardLocalDay(1 - DASH_HEAT_DAYS);
  const padding = (new Date(first + 'T00:00:00').getDay() + 6) % 7;
  const dates = Array.from({ length: DASH_HEAT_DAYS }, (_, i) => dashboardLocalDay(i + 1 - DASH_HEAT_DAYS));
  const labels = dates.flatMap((date, index) => {
    const column = Math.floor((padding + index) / 7) + 1;
    // 月份标注对齐该月第一天所在的周。
    return date.endsWith('-01') && column > 1 ? [{ column, month: Number(date.slice(5, 7)) }] : [];
  });
  async function load(pending) {
    const data = await pending.catch(() => null);
    if (!body.isConnected) return;
    body.setAttribute('aria-busy', 'false');
    if (!Array.isArray(data?.days)) {
      body.innerHTML = '<p class="folio-chart-message">暂时无法加载练习热力图。 <button type="button" class="work-text-link">重试</button></p>';
      body.querySelector('button').onclick = () => {
        body.setAttribute('aria-busy', 'true');
        body.textContent = '正在加载练习热力图…';
        load(API(DASH_HEAT_API));
      };
      return;
    }
    const counts = new Map(data.days.map(({ d, n }) => [d, n]));
    const activeCounts = dates.map(date => counts.get(date) || 0).filter(n => n > 0).sort((a, b) => a - b);
    const cuts = [1];
    // 使用有练习的日期做分位切分，避免少数高题量日期压低其他日期的颜色。
    for (const q of [.15, .30, .43, .55, .68, .80, .92]) {
      const value = activeCounts[Math.round(q * (activeCounts.length - 1))] || 1;
      cuts.push(Math.max(value, cuts[cuts.length - 1] + 1));
    }
    const total = activeCounts.reduce((sum, n) => sum + n, 0);
    body.innerHTML = `<div class="folio-heat-layout" style="--heat-weeks:${Math.ceil((DASH_HEAT_DAYS + padding) / 7)}">
      <div class="folio-heat-months" aria-hidden="true">${labels.map(({ column, month }) => `<span style="grid-column:${column}">${month}月</span>`).join('')}</div>
      <div class="folio-heat-weekdays" aria-hidden="true"><span>一</span><span>三</span><span>五</span><span>日</span></div>
      <div class="folio-heat-grid" role="group" aria-label="近 180 天每日练习题量，使用方向键选日期">
        ${'<span aria-hidden="true"></span>'.repeat(padding)}
        ${dates.map(date => {
          const count = counts.get(date) || 0;
          const level = cuts.filter(cut => count >= cut).length;
          const label = `${date} · 完成 ${count} 题`;
          return `<button type="button" class="heat-cell l${level}" data-date="${date}" tabindex="-1" aria-pressed="false"${date === today ? ' aria-current="date"' : ''} aria-label="${label}" title="${label}"></button>`;
        }).join('')}
      </div>
    </div>
    <div class="folio-heat-caption"><span>${activeCounts.length} 天有练习 · 共 ${total.toLocaleString()} 题</span><span class="folio-heat-scale" aria-label="颜色由浅到深表示练习题数从少到多">少 ${[0, 2, 4, 6, 8].map(level => `<i class="heat-cell l${level}" aria-hidden="true"></i>`).join('')} 多</span></div>
    <div class="folio-heat-caption folio-heat-selection"><span role="status"></span><a class="work-text-link" href="#/today">查看回溯 ${uiIcon('arrow')}</a></div>`;
    const buttons = [...body.querySelectorAll('button[data-date]')];
    const status = body.querySelector('[role="status"]');
    const link = body.querySelector('a');
    let selected;
    const select = button => {
      if (selected) {
        selected.setAttribute('aria-pressed', 'false');
        selected.tabIndex = -1;
      }
      selected = button;
      button.setAttribute('aria-pressed', 'true');
      button.tabIndex = 0;
      const date = button.dataset.date;
      status.textContent = `${date === today ? '今天' : date.slice(5).replace('-', '/')} · 完成 ${(counts.get(date) || 0).toLocaleString()} 题`;
      link.href = date === today ? '#/today' : '#/today?date=' + date;
    };
    buttons.forEach((button, index) => {
      button.onclick = () => select(button);
      button.onkeydown = event => {
        const row = (index + padding) % 7;
        const delta = { ArrowLeft: -7, ArrowRight: 7, ArrowUp: row > 0 ? -1 : 0, ArrowDown: row < 6 ? 1 : 0 }[event.key];
        if (delta === undefined) return;
        event.preventDefault();
        const next = delta && buttons[index + delta];
        if (!next) return;
        select(next);
        next.focus();
      };
    });
    select(buttons[buttons.length - 1]);
  }
  load(request);
}

/* ===== 各模块正确率趋势（总览整行卡：左侧模块排行 + 右侧单模块趋势图） =====
   实现要点（改之前先看这条）：
   - 数据只信响应：/api/stats/module-trend 一次返回从最早有效作答日到今天的日粒度序列
     （dates / modules[].counts 每日已判分题数 / modules[].hits 每日答对题数），前端不 new Date() 推算窗口；
   - 统计范围三档（全部 / 本月 / 自定义日期）与合并粒度（按日 / 3 天 / 7 天 / 自定义每 N 天）全部本地切片、
     本地分桶，切换零请求；范围与粒度记在 localStorage（kg_trend_range / kg_trend_from / kg_trend_to /
     kg_trend_gran / kg_trend_gran_n）；
   - 唯一舍入入口 trendPct(c, n)（1 位小数、整数省 .0、夹 0.1–99.9、n<=0 → null）：
     tooltip 主值 / 排行 / 详情大号正确率 / live 播报 / sr 表 / 摘要全部调它，别处不得再算百分比；
   - null 只由「桶内已判分题数 Σn === 0」判定，0% 是有效值（有线、有点、写 0%）；
   - 桶值 = Σc / Σn（题数加权，不是每日百分比的算术平均）；trendBuckets() 从最新一天往回对齐，
     最旧一桶可能不足 N 天；桶标签用桶末日期，tooltip 标题用整段区间；
   - 坐标 1:1：按 #viz-plot 实测宽度绘制（viewBox 宽高 = 实际像素），Y 轴恒 0–100%、恒 5 条网格
     0/25/50/75/100、PL 恒 38，加载 / 空 / 有数据三态同一副坐标轴；
   - 配色按模块顺序绑定 --viz-cat-1..6（不按排名换色）；当前选中模块色以 viz-cat-N 挂在卡片根节点上，
     曲线 / 面积 / 均值线 / 圆点 / 气泡都吃 var(--c)；
   - DOM：`#viz-range` / `#viz-gran` / `.tr-tip` 常驻不重建，重绘只替换 `.tr-canvas` 的 innerHTML。 */

function isoMD(iso) { return (+iso.slice(5, 7)) + '/' + (+iso.slice(8, 10)); }

/* 正确率显示的唯一入口（排行 / 详情 / tooltip / 播报 / sr 表 / 摘要共用）：
   n<=0 → null（显示 "—"）；c<=0 → "0%"；c>=n → "100%"；其余 1 位小数四舍五入并夹 0.1–99.9。
   整数运算定 1 位小数（Math.round 对 .5 一律进位，无 half-even 歧义）；整数端点省略 .0。 */
function trendPct(c, n) {
  if (!(n > 0)) return null;
  if (!(c > 0)) return '0%';
  if (c >= n) return '100%';
  let v = Math.round(c * 1000 / n) / 10;
  v = Math.max(0.1, Math.min(99.9, v));
  return (v === Math.round(v) ? String(v) : v.toFixed(1)) + '%';
}

/* 连续日期序列（含首尾）：fromISO / toISO 必须是 YYYY-MM-DD；非法、反向或跨度 > 4000 天返回 []。 */
function trendDateList(fromISO, toISO) {
  const out = [];
  const a = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(fromISO || ''));
  const b = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(toISO || ''));
  if (!a || !b) return out;
  let t = Date.UTC(+a[1], +a[2] - 1, +a[3]);
  const end = Date.UTC(+b[1], +b[2] - 1, +b[3]);
  if (!(t <= end) || end - t > 86400000 * 4000) return out;
  while (t <= end) {
    out.push(new Date(t).toISOString().slice(0, 10));
    t += 86400000;
  }
  return out;
}

/* 切片：按 [fromISO, toISO] 逐日重建六模块的 counts / hits；数据之前/之外的日子补 0。
   调用方负责把日期夹进合理范围（trendRangeBounds 已处理；本月允许从 1 日开始补 0 天）。 */
function trendSlice(data, fromISO, toISO) {
  const dates = trendDateList(fromISO, toISO);
  const pos = {};
  data.dates.forEach((d, i) => { pos[d] = i; });
  const modules = data.modules.map(x => {
    const counts = dates.map(d => pos[d] === undefined ? 0 : x.counts[pos[d]]);
    const hits = dates.map(d => pos[d] === undefined ? 0 : x.hits[pos[d]]);
    return {
      m: x.m,
      counts,
      hits,
      n: counts.reduce((a, v) => a + v, 0),
      c: hits.reduce((a, v) => a + v, 0),
    };
  });
  return { from: dates[0] || fromISO, to: dates[dates.length - 1] || toISO, dates, modules };
}

/* 时间范围解析（纯函数）：all = 最早有效作答日..今天；month = 本月 1 日..今天
   （数据首答晚于 1 日时 1 日~首答前补 0 天）；custom = 用户日期夹进 [data.from, data.to]，
   空/非法回退整段，from > to 时收拢到 to（不出现反向空区间）。 */
function trendRangeBounds(data, key, cFrom, cTo) {
  if (key === 'month') {
    const first = data.to.slice(0, 8) + '01';
    return { from: first <= data.to ? first : data.to, to: data.to };
  }
  if (key === 'custom') {
    const isD = s => /^\d{4}-\d{2}-\d{2}$/.test(String(s || ''));
    let from = isD(cFrom) ? String(cFrom) : data.from;
    let to = isD(cTo) ? String(cTo) : data.to;
    if (from < data.from) from = data.from;
    if (from > data.to) from = data.to;
    if (to > data.to) to = data.to;
    if (to < data.from) to = data.from;
    if (from > to) from = to;
    return { from, to };
  }
  return { from: data.from, to: data.to };
}

/* 分桶：桶 j = 0..M-1（由旧到新），从最新一天往回每 g 天一桶，最旧一桶可能不足 g 天。
   桶内分子分母分别累加：Σn === 0 → null（无作答）；Σn > 0 → { c: Σhits, n: Σcounts }（c=0 也是有效 0%）。
   label 用桶末日期（X 轴刻度够短），完整区间由 trendTipTitle 给出。 */
function trendBuckets(mods, dates, g) {
  const step = Math.max(1, Math.round(+g || 1));
  const N = dates.length, M = Math.ceil(N / step), out = [];
  for (let j = 0; j < M; j++) {
    const s = N - (M - j) * step;
    const a = Math.max(0, s), b = Math.min(N - 1, s + step - 1);
    const vals = mods.map(x => {
      let n = 0, c = 0;
      for (let i = a; i <= b; i++) { n += x.counts[i]; c += x.hits[i]; }
      return n > 0 ? { c, n } : null;
    });
    out.push({ a, b, days: b - a + 1, end: dates[b], label: isoMD(dates[b]), vals });
  }
  return out;
}

/* tooltip 标题：单桶写 M/D，聚合桶写区间 + 天数（end / days 都取自桶对象，不重算日期）。 */
function trendTipTitle(bk, dates) {
  return bk.days === 1
    ? isoMD(dates[bk.a])
    : isoMD(dates[bk.a]) + '–' + isoMD(dates[bk.b]) + ' · ' + bk.days + ' 天';
}
function trendSpokenDate(iso) { return (+iso.slice(5, 7)) + '月' + (+iso.slice(8, 10)) + '日'; }

/* ---------- 按题分组（粒度 = 按题时的本地计算，零请求） ---------- */
/* 按题分桶（纯函数）：mods = 六模块题序 [{ m, seq }]（seq 每题 [dayIdx, ok]，dayIdx 相对整段 dates）；
   off / len = 当前切片在整段 dates 里的起点下标与天数（切片是整段的连续子段）。
   先只保留切片窗口内的题（dayIdx 重映射成切片下标），再每 qn 题切一组：第 k 组（1 起始）覆盖
   「第 (k-1)*qn+1 .. min(k*qn, 该模块总数) 题」，最后一组可不足 qn、不产生空尾组；
   组序号区间是「该模块在该范围内的第几题」，组内日期跨度 = 首题日..末题日（days = 跨度天数）。
   无作答的模块返回空数组。返回 [ [{ q0, q1, a, b, days, c, n, label }, ...] × 6 ]，
   a / b 是切片下标（供提示标题、读屏与 X 轴刻度用）。 */
function trendQBuckets(mods, off, len, qn) {
  const step = trendNormQn(qn);
  const from = Math.max(0, Math.round(+off || 0));
  const to = from + Math.max(0, Math.round(+len || 0)) - 1;
  return (mods || []).map(x => {
    const items = [];
    (x.seq || []).forEach(p => {
      if (p[0] >= from && p[0] <= to) items.push([p[0] - from, p[1]]);
    });
    const out = [];
    for (let s = 0; s < items.length; s += step) {
      const end = Math.min(items.length, s + step);
      const a = items[s][0], b = items[end - 1][0];
      let c = 0;
      for (let k = s; k < end; k++) c += items[k][1] ? 1 : 0;
      out.push({
        q0: s + 1, q1: end, a, b, days: b - a + 1, c, n: end - s,
        label: (s + 1) === end ? String(s + 1) : (s + 1) + '–' + end,
      });
    }
    return out;
  });
}

/* 把「按题桶」转成绘图 / 提示通用的桶形状（只填当前选中模块的 vals，其余 null）：
   trendDrawSvg / trendTipHtml / trendLiveText 只读 a / b / days / label / vals[si]，形状与时间桶一致。 */
function trendQBucketsFor(qbs, si) {
  if (!qbs || !qbs[si]) return [];
  return qbs[si].map(bk => {
    const vals = TREND_MOD_NAMES.map(() => null);
    vals[si] = { c: bk.c, n: bk.n };
    return { a: bk.a, b: bk.b, days: bk.days, label: bk.label, q0: bk.q0, q1: bk.q1, vals };
  });
}

/* 按题桶的题号文案：多题为「第 1–20 题」，只有 1 题时写「第 81 题」。 */
function trendQLabel(q0, q1) { return q0 === q1 ? '第 ' + q0 + ' 题' : '第 ' + q0 + '–' + q1 + ' 题'; }

/* 按题 tooltip 标题：题号区间 + 覆盖日期（单日只写一次日期，如「第 1–20 题 · 12/3」）。 */
function trendQTipTitle(bk, dates) {
  const q = trendQLabel(bk.q0, bk.q1);
  return bk.days === 1
    ? q + ' · ' + isoMD(dates[bk.a])
    : q + ' · ' + isoMD(dates[bk.a]) + '–' + isoMD(dates[bk.b]);
}

/* 按题读屏抬头：「第 1 至 20 题（12月3日至12月5日）」（单日只写一次日期）。 */
function trendQLiveHead(bk, dates) {
  const d = bk.days === 1
    ? trendSpokenDate(dates[bk.a])
    : trendSpokenDate(dates[bk.a]) + '至' + trendSpokenDate(dates[bk.b]);
  return '第 ' + bk.q0 + ' 至 ' + bk.q1 + ' 题（' + d + '）';
}

/* sr-only 数据表（按题粒度）：行 = 每 qn 题一组（「第 1–20 题」…，末组的末题取该行实际最长的一组），
   列 = 六模块；某模块没有该组 → 「—」；「合计」行 = 所选时间范围整体（各模块累计 c/n）。
   超过 400 行不生成（与时间模式同一保护）。 */
function trendQTableHtml(qbs, mods, rangeDesc, qn) {
  const step = trendNormQn(qn);
  const rows = (qbs || []).reduce((mx, list) => Math.max(mx, list ? list.length : 0), 0);
  if (rows > 400) return '';
  const cell = v => v == null ? '—' : (trendPct(v.c, v.n) + '（' + v.c + '/' + v.n + '）');
  const head = '<tr><th scope="col">题号</th>' + mods.map(x => '<th scope="col">' + esc(x.m) + '</th>').join('') + '</tr>';
  const body = [];
  for (let k = 0; k < rows; k++) {
    let hi = 0;
    mods.forEach((x, si) => {
      const bk = qbs[si] && qbs[si][k];
      if (bk) hi = Math.max(hi, bk.q1);
    });
    const label = trendQLabel(k * step + 1, hi || (k * step + step));
    body.push('<tr><th scope="row">' + label + '</th>'
      + mods.map((x, si) => '<td>' + cell(qbs[si] && qbs[si][k] ? { c: qbs[si][k].c, n: qbs[si][k].n } : null) + '</td>').join('') + '</tr>');
  }
  const foot = '<tr><th scope="row">合计</th>' + mods.map(x => '<td>' + cell(x.n > 0 ? { c: x.c, n: x.n } : null) + '</td>').join('') + '</tr>';
  return '<table><caption>' + esc(rangeDesc) + '各模块正确率（首答口径；答对/已判分；每 ' + step + ' 题一组）</caption>'
    + '<thead>' + head + '</thead><tbody>' + body.join('') + '</tbody><tfoot>' + foot + '</tfoot></table>';
}

/* ---------- 本地偏好：范围 / 自定义起止 / 合并粒度 ---------- */
function trendReadRange() {
  try { const v = localStorage.getItem(TREND_RANGE_KEY); return v === 'month' || v === 'custom' ? v : 'all'; } catch (e) { return 'all'; }
}
function trendSaveRange(v) { try { localStorage.setItem(TREND_RANGE_KEY, v); } catch (e) { } }
function trendReadDate(key) {
  try { const v = localStorage.getItem(key) || ''; return /^\d{4}-\d{2}-\d{2}$/.test(v) ? v : ''; } catch (e) { return ''; }
}
function trendSaveDate(key, v) { try { if (v) localStorage.setItem(key, v); } catch (e) { } }
function trendReadGranMode() {
  try { const v = localStorage.getItem(TREND_GRAN_KEY); return v === '3' || v === '7' || v === 'q' || v === 'custom' ? v : '1'; } catch (e) { return '1'; }
}
function trendSaveGranMode(v) { try { localStorage.setItem(TREND_GRAN_KEY, v); } catch (e) { } }
function trendReadGranN() {
  try { return Math.max(TREND_GRAN_MIN, Math.min(TREND_GRAN_MAX, Math.round(+localStorage.getItem(TREND_GRAN_N_KEY) || 5))); } catch (e) { return 5; }
}
function trendSaveGranN(n) { try { localStorage.setItem(TREND_GRAN_N_KEY, String(n)); } catch (e) { } }

/* 按题粒度的「每几题一组」：夹到 5..100 的整数（非法输入回落默认 20）。 */
function trendNormQn(n) {
  const v = Number(n);
  if (!isFinite(v)) return TREND_QN_DEFAULT;
  return Math.max(TREND_QN_MIN, Math.min(TREND_QN_MAX, Math.round(v)));
}
function trendReadQn() {
  try {
    const raw = localStorage.getItem(TREND_QN_KEY);
    if (raw == null || raw === '') return TREND_QN_DEFAULT;
    const v = Number(raw);
    return isFinite(v) ? trendNormQn(v) : TREND_QN_DEFAULT;
  } catch (e) { return TREND_QN_DEFAULT; }
}
function trendSaveQn(n) { try { localStorage.setItem(TREND_QN_KEY, String(n)); } catch (e) { } }

/* 合并天数：预设 1 / 3 / 7；custom 用输入的 N，夹在 2..31。 */
function trendGranDays(mode, n) {
  if (mode === 'custom') return Math.max(TREND_GRAN_MIN, Math.min(TREND_GRAN_MAX, Math.round(+n || 5)));
  return mode === '3' || mode === '7' ? +mode : 1;
}

/* 排行：按所选范围整体正确率（Σc/Σn）从高到低；没有作答（n=0）的模块沉底；
   正确率相同按模块原始顺序（= 配色绑定顺序）稳定排列。 */
function trendRank(mods) {
  return mods.map((x, idx) => ({
    idx, m: x.m, n: x.n, c: x.c, rate: x.n > 0 ? x.c / x.n : null,
  })).sort((a, b) => {
    if ((a.rate == null) !== (b.rate == null)) return a.rate == null ? 1 : -1;
    if (a.rate != null && b.rate !== a.rate) return b.rate - a.rate;
    return a.idx - b.idx;
  });
}

/* 所选范围末尾最近 days 天的该模块正确率（不足 days 天就取全部）；Σn === 0 → null。 */
function trendRecent(mod, days) {
  const N = mod.counts.length, from = Math.max(0, N - days);
  let c = 0, n = 0;
  for (let i = from; i < N; i++) { c += mod.hits[i]; n += mod.counts[i]; }
  return n > 0 ? { c, n, pct: trendPct(c, n) } : null;
}

/* 响应校验（严格：坏数据一律走错误态，绝不渲染脏图）。
   契约：{ from, to, dates[连续日 'YYYY-MM-DD'], modules[6] 按 TREND_MOD_NAMES 顺序 { m, n, c, counts[], hits[] }, excluded }；
   每模块 counts[i]/hits[i] 为非负整数且 hits[i] <= counts[i]，n === Σcounts、c === Σhits（都不允许 null）；
   n=0 / c=0 合法（n=0 → 该模块无作答；c=0 且 n>0 → 全 0% 有效态）。 */
function trendValid(d) {
  if (!d || typeof d !== 'object') return false;
  if (!Array.isArray(d.dates) || !d.dates.length || d.dates.length > 4000) return false;
  if (d.from !== d.dates[0] || d.to !== d.dates[d.dates.length - 1]) return false;
  if (!d.dates.every((x, i) => /^\d{4}-\d{2}-\d{2}$/.test(String(x)) && (i === 0 || d.dates[i - 1] < x))) return false;
  for (let i = 1; i < d.dates.length; i++) {
    const a = d.dates[i - 1], b = d.dates[i];
    const ta = Date.UTC(+a.slice(0, 4), +a.slice(5, 7) - 1, +a.slice(8, 10));
    const tb = Date.UTC(+b.slice(0, 4), +b.slice(5, 7) - 1, +b.slice(8, 10));
    if (tb - ta !== 86400000) return false;
  }
  if (!Array.isArray(d.modules) || d.modules.length !== TREND_MOD_NAMES.length) return false;
  if (d.modules.some((x, i) => !x || x.m !== TREND_MOD_NAMES[i])) return false;
  if (!d.modules.every(x => {
    if (!Array.isArray(x.counts) || !Array.isArray(x.hits)) return false;
    if (x.counts.length !== d.dates.length || x.hits.length !== d.dates.length) return false;
    if (!x.counts.every(v => isInt(v) && v >= 0) || !x.hits.every(v => isInt(v) && v >= 0)) return false;
    if (x.hits.some((v, i) => v > x.counts[i])) return false;
    return isInt(x.n) && isInt(x.c) && x.n >= 0 && x.c >= 0
      && x.n === x.counts.reduce((a, v) => a + v, 0) && x.c === x.hits.reduce((a, v) => a + v, 0);
  })) return false;
  return d.excluded == null || isInt(d.excluded);
}

/* 归一化：保留服务端顺序（= 配色绑定顺序），数值原样整数（校验已保证）；不改写、不重排、不丢字段。 */
function trendMods(data) {
  return data.modules.map(x => ({
    m: x.m, n: x.n, c: x.c,
    counts: x.counts.slice(), hits: x.hits.slice(),
  }));
}

/* 按题序列响应校验（严格：坏数据一律走错误态，绝不渲染脏图）：
   { from, to, dates[连续日 'YYYY-MM-DD'], modules[6] 按 TREND_MOD_NAMES 顺序 { m, seq: [[dayIndex, ok], ...] }, excluded }；
   每模块 seq 的 [dayIndex, ok]：dayIndex 为整数且落在 dates 下标内、同一模块非降序，ok 只能是 0 / 1，
   单模块条数不超过 TREND_SEQ_MAX。不强制与主数据的总题数相等（用户可能在另一标签页继续作答），
   只校验序列自身结构自洽。 */
function trendSeqValid(d) {
  if (!d || typeof d !== 'object') return false;
  if (!Array.isArray(d.dates) || !d.dates.length || d.dates.length > 4000) return false;
  if (d.from !== d.dates[0] || d.to !== d.dates[d.dates.length - 1]) return false;
  if (!d.dates.every((x, i) => /^\d{4}-\d{2}-\d{2}$/.test(String(x)) && (i === 0 || d.dates[i - 1] < x))) return false;
  for (let i = 1; i < d.dates.length; i++) {
    const a = d.dates[i - 1], b = d.dates[i];
    const ta = Date.UTC(+a.slice(0, 4), +a.slice(5, 7) - 1, +a.slice(8, 10));
    const tb = Date.UTC(+b.slice(0, 4), +b.slice(5, 7) - 1, +b.slice(8, 10));
    if (tb - ta !== 86400000) return false;
  }
  if (!Array.isArray(d.modules) || d.modules.length !== TREND_MOD_NAMES.length) return false;
  if (d.modules.some((x, i) => !x || x.m !== TREND_MOD_NAMES[i])) return false;
  const last = d.dates.length - 1;
  if (!d.modules.every(x => {
    if (!Array.isArray(x.seq) || x.seq.length > TREND_SEQ_MAX) return false;
    let prev = -1;
    for (let k = 0; k < x.seq.length; k++) {
      const p = x.seq[k];
      if (!Array.isArray(p) || p.length !== 2) return false;
      if (!isInt(p[0]) || p[0] < 0 || p[0] > last) return false;
      if (p[1] !== 0 && p[1] !== 1) return false;
      if (p[0] < prev) return false;
      prev = p[0];
    }
    return true;
  })) return false;
  return d.excluded == null || isInt(d.excluded);
}

/* 归一化序列：保留服务端顺序与结构，只取 m / seq 的副本（不改写响应对象）。 */
function trendSeqMods(data) {
  return data.modules.map(x => ({ m: x.m, seq: x.seq.map(p => [p[0], p[1]]) }));
}

/* 分类色绑定：按模块顺序取 --viz-cat-1..6，不按模块名硬编码、不按正确率排名；第 7 位起循环并叠虚线。 */
function trendCatClass(i) { return 'viz-cat-' + (i % 6 + 1) + (i >= 6 ? ' viz-dash' : ''); }

/* tooltip 定位（纯函数，便于单测）：默认贴竖线右侧、top 恒 8px（不跟鼠标 y 抖）；
   右侧放不下翻到左侧；left 夹在 [4, W − tw − 4]，top 夹在 [4, max(4, y1 − th)]，保证标题行永不被裁。 */
function trendPlaceTip(geo, hi, tw, th) {
  const cx = geo.X(hi);
  let left = cx + 12;
  if (left + tw > geo.W - 4) left = cx - 12 - tw;
  left = Math.max(4, Math.min(left, Math.max(4, geo.W - tw - 4)));
  const top = Math.max(4, Math.min(8, Math.max(4, geo.y1 - th)));
  return { left, top };
}

/* tooltip 内容（单模块）：si = 选中模块下标，m = 模块名；标题 = 该点日期/区间（按题粒度换成
   题号区间 + 覆盖日期）；有数据 → 主值正确率 + `对/总 题`；无数据 → 无作答。 */
function trendTipHtml(bk, si, m, dates) {
  const head = '<div class="tr-tip-h">'
    + (bk.q0 != null ? trendQTipTitle(bk, dates) : trendTipTitle(bk, dates)) + '</div>';
  const v = bk.vals[si];
  if (!v) return head + '<div class="tr-tip-empty">无作答</div>';
  return head + '<div class="tr-tip-v"><b>' + trendPct(v.c, v.n) + '</b><span>' + v.c + ' / ' + v.n + ' 题</span></div>';
}

/* 读屏播报文案（#viz-trend-live）：单点读「12月5日：模块 正确率 66.7%（2/3 题）。」，合并桶读区间与天数，
   按题粒度读「第 1 至 20 题（12月3日至12月5日）：模块 正确率 80%（16/20 题）。」 */
function trendLiveText(bk, si, m, dates) {
  const head = bk.q0 != null ? trendQLiveHead(bk, dates) : (bk.days === 1
    ? trendSpokenDate(dates[bk.a])
    : trendSpokenDate(dates[bk.a]) + '至' + trendSpokenDate(dates[bk.b]) + '（' + bk.days + ' 天）');
  const v = bk.vals[si];
  if (!v) return head + '：' + m + '无作答。';
  return head + '：' + m + '正确率 ' + trendPct(v.c, v.n) + '（' + v.c + '/' + v.n + ' 题）。';
}

/* svg[role=img] 摘要（图像模式等价文本）：范围 + 当前模块 + 所选范围整体正确率。 */
function trendSummary(mod, rangeDesc) {
  const val = trendPct(mod.c, mod.n);
  return rangeDesc + ' ' + mod.m + (val == null ? ' 无作答记录' : ' 正确率 ' + val + '（' + mod.c + '/' + mod.n + ' 题）');
}

/* sr-only 数据表：按当前合并粒度列出所选范围内每个时间段 × 六模块；超过 400 行不生成（sr-only 只在
   极端跨度按日展示时省略，避免 DOM 膨胀）。单元格「66.7%（2/3）」/「—」，合计行 = 所选范围整体。 */
function trendTableHtml(bkts, mods, dates, rangeDesc, gran) {
  if (bkts.length > 400) return '';
  const cell = v => v == null ? '—' : (trendPct(v.c, v.n) + '（' + v.c + '/' + v.n + '）');
  const head = '<tr><th scope="col">时间</th>' + mods.map(x => '<th scope="col">' + esc(x.m) + '</th>').join('') + '</tr>';
  const body = bkts.map(bk => {
    const label = bk.days === 1 ? dates[bk.a] : dates[bk.a] + ' 至 ' + dates[bk.b] + '（' + bk.days + ' 天）';
    return '<tr><th scope="row">' + label + '</th>' + mods.map((x, si) => '<td>' + cell(bk.vals[si]) + '</td>').join('') + '</tr>';
  }).join('');
  const foot = '<tr><th scope="row">合计</th>' + mods.map(x => '<td>' + cell(x.n > 0 ? { c: x.c, n: x.n } : null) + '</td>').join('') + '</tr>';
  return '<table><caption>' + esc(rangeDesc) + '各模块正确率（首答口径；答对/已判分；'
    + (gran > 1 ? gran + ' 天合并' : '按日') + '）</caption>'
    + '<thead>' + head + '</thead><tbody>' + body + '</tbody><tfoot>' + foot + '</tfoot></table>';
}

/* 平滑曲线（Catmull-Rom 近似，t=0.17）：控制点 y 夹在 [y0, y1] 内，避免 0% / 100% 极值处冲出坐标轴；
   单点返回 ''（只画圆点不画线）。 */
function trendSmoothPath(pts, y0, y1) {
  if (pts.length < 2) return '';
  const lo = y0 == null ? -Infinity : y0, hi = y1 == null ? Infinity : y1;
  const cl = v => Math.max(lo, Math.min(hi, v));
  let d = 'M' + pts[0].x.toFixed(1) + ',' + pts[0].y.toFixed(1);
  for (let i = 0; i < pts.length - 1; i++) {
    const p0 = pts[i - 1] || pts[i], p1 = pts[i], p2 = pts[i + 1], p3 = pts[i + 2] || p2;
    const t = 0.17;
    const c1x = p1.x + (p2.x - p0.x) * t, c1y = cl(p1.y + (p2.y - p0.y) * t);
    const c2x = p2.x - (p3.x - p1.x) * t, c2y = cl(p2.y - (p3.y - p1.y) * t);
    d += 'C' + c1x.toFixed(1) + ',' + c1y.toFixed(1) + ' ' + c2x.toFixed(1) + ',' + c2y.toFixed(1) + ' ' + p2.x.toFixed(1) + ',' + p2.y.toFixed(1);
  }
  return d;
}

/* 固定坐标系（加载态 / 空态 / 有数据态共用同一副坐标轴，不随数据动量程）：
   Y 轴恒 0–100%、恒 5 条水平网格（0/25/50/75/100%）、刻度 x = PL − 6，PL 恒 38；宽档 H206 / 窄档 H184。 */
function trendFrameSvg(W) {
  const narrow = W < 620;
  const H = narrow ? 184 : 206, PL = TREND_PL, PR = 14, PT = 16, PB = 28;
  const x0 = PL, x1 = W - PR, y0 = PT, y1 = H - PB;
  let s = '<svg class="tr-svg" viewBox="0 0 ' + W + ' ' + H + '" width="' + W + '" height="' + H + '" aria-hidden="true">';
  for (let t = 0; t <= 4; t++) {
    const y = (y1 - (t / 4) * (y1 - y0)).toFixed(1);
    s += '<line class="tr-grid' + (t === 0 ? ' is-base' : '') + '" x1="' + x0 + '" y1="' + y + '" x2="' + x1 + '" y2="' + y + '"/>';
    s += '<text class="tr-axis" x="' + (PL - 6) + '" y="' + (+y + 3.6).toFixed(1) + '" text-anchor="end">' + (t * 25) + '%</text>';
  }
  return s + '</svg>';
}

/* 单模块趋势图（平滑折线 + 面积 + 均值虚线 + 题量圆点 + 末点气泡）。返回 { empty, svg, geo }；
   Y 轴恒 0–100%（Y(v) = y1 − v/100 × (y1 − y0)）；空不空只看「有没有非空桶」，全 0% 是有线有点的有效态。
   - 跨过无作答的桶连成一条趋势（null 不再断线，圆点只标有作答的桶）；
   - 圆点大小随当期题量 n 增大：r = 2.1 + min(1.8, sqrt(n) × 0.16)，末点再加 0.5 并带外环；
   - 桶数 ≤ TREND_DOT_MAX（45）时逐点画圆点；更多时只标末点与悬停点，避免稠密成串；
   - 末点气泡贴最后一个非空点（最新一段没作答时落在最近一次有作答的点上），不写「今天」假值；
   - 均值虚线 = 所选范围整体正确率（total.c / total.n），total.n === 0 不画；
   - 坐标单位 = CSS px，1:1 绘制（W 由 #viz-plot 实测宽度取整），不做固定 viewBox 缩放。 */
function trendDrawSvg(bkts, si, o) {
  o = o || {};
  const W = Math.round(o.W || 0);
  if (!(W > 0)) return null;
  const narrow = W < 620;
  const H = o.H || (narrow ? 184 : 206);
  const PL = TREND_PL, PR = 14, PT = 16, PB = 28;
  const x0 = PL, x1 = W - PR, y0 = PT, y1 = H - PB;
  const N = bkts.length;
  const Y = v => y1 - (v / 100) * (y1 - y0);
  const pitch = N > 1 ? (x1 - x0) / (N - 1) : 0;
  const X = i => N > 1 ? x0 + i * pitch : (x0 + x1) / 2;
  const hi = o.hi == null ? null : o.hi;
  const total = o.total || null;
  const rate = total && total.n > 0 ? (total.c / total.n) * 100 : null;
  const pts = [];
  for (let i = 0; i < N; i++) {
    const v = bkts[i].vals[si];
    if (v) pts.push({ i, x: X(i), y: Y((v.c / v.n) * 100), c: v.c, n: v.n });
  }
  const lastPt = pts.length ? pts[pts.length - 1] : null;
  const empty = pts.length === 0;
  let s = '<svg class="tr-svg" viewBox="0 0 ' + W + ' ' + H + '" width="' + W + '" height="' + H
    + '" role="img" aria-label="' + esc(o.summary || '各模块正确率趋势') + '">';
  s += '<defs><linearGradient id="tr-grad" x1="0" y1="0" x2="0" y2="1">'
    + '<stop offset="0" style="stop-color:var(--c);stop-opacity:.2"/>'
    + '<stop offset="1" style="stop-color:var(--c);stop-opacity:0"/></linearGradient></defs>';
  for (let t = 0; t <= 4; t++) {
    const v = t * 25, y = Y(v).toFixed(1);
    s += '<line class="tr-grid' + (t === 0 ? ' is-base' : '') + '" x1="' + x0 + '" y1="' + y + '" x2="' + x1 + '" y2="' + y + '"/>';
    s += '<text class="tr-axis" x="' + (PL - 6) + '" y="' + (+y + 3.6).toFixed(1) + '" text-anchor="end">' + v + '%</text>';
  }
  if (rate != null) {
    const ay = Y(rate).toFixed(1);
    const ly = Math.max(10, Math.min(+ay - 5, y1 - 3)).toFixed(1);
    s += '<line class="tr-avg" x1="' + x0 + '" y1="' + ay + '" x2="' + x1 + '" y2="' + ay + '"/>';
    s += '<text class="tr-avg-l" x="' + (x0 + 4) + '" y="' + ly + '" text-anchor="start">均值 ' + trendPct(total.c, total.n) + '</text>';
  }
  if (pts.length > 1) {
    const lineD = trendSmoothPath(pts, y0, y1);
    s += '<path class="tr-area" d="' + lineD + 'L' + lastPt.x.toFixed(1) + ',' + y1 + 'L' + pts[0].x.toFixed(1) + ',' + y1 + 'Z"/>';
    s += '<path class="tr-line" d="' + lineD + '"/>';
  }
  if (hi != null && hi >= 0 && hi < N) {
    const cx = X(hi).toFixed(1);
    s += '<line class="tr-cross" x1="' + cx + '" y1="' + y0 + '" x2="' + cx + '" y2="' + y1 + '"/>';
  }
  const dotAll = N <= TREND_DOT_MAX;
  pts.forEach(p => {
    const isLast = p === lastPt;
    if (!dotAll && !isLast && p.i !== hi) return;
    const r = 2.1 + Math.min(1.8, Math.sqrt(p.n) * 0.16) + (isLast ? 0.5 : 0);
    if (isLast) s += '<circle class="tr-ring" cx="' + p.x.toFixed(1) + '" cy="' + p.y.toFixed(1) + '" r="' + (r + 3.4).toFixed(1) + '"/>';
    s += '<circle class="tr-dot' + (isLast ? ' is-last' : '') + '" cx="' + p.x.toFixed(1) + '" cy="' + p.y.toFixed(1) + '" r="' + r.toFixed(1) + '"/>';
  });
  if (hi != null && hi >= 0 && hi < N) {
    const hp = pts.find(p => p.i === hi);
    if (hp) s += '<circle class="tr-dot is-hi" cx="' + hp.x.toFixed(1) + '" cy="' + hp.y.toFixed(1) + '" r="4.6"/>';
  }
  if (lastPt) {
    const txt = trendPct(lastPt.c, lastPt.n);
    const bw = Math.max(38, txt.length * 6.6 + 14), bh = 19;
    const bx = Math.max(x0, Math.min(x1 - bw, lastPt.x - bw / 2));
    const by = Math.max(1, lastPt.y - bh - 9);
    s += '<rect class="tr-bub" x="' + bx.toFixed(1) + '" y="' + by.toFixed(1) + '" width="' + bw.toFixed(1) + '" height="' + bh + '" rx="6"/>';
    s += '<text class="tr-bub-t" x="' + (bx + bw / 2).toFixed(1) + '" y="' + (by + 13).toFixed(1) + '" text-anchor="middle">' + txt + '</text>';
  }
  // X 标签：宽档 5 个（0、¼、½、¾、末）、窄档 3 个（首、中、末）；永不旋转，多天桶显示桶末日期
  const want = narrow ? 3 : 5;
  let idxs;
  if (N <= want) idxs = bkts.map((_, i) => i);
  else if (narrow) idxs = [0, Math.floor((N - 1) / 2), N - 1];
  else idxs = [0, Math.round((N - 1) / 4), Math.round((N - 1) / 2), Math.round((N - 1) * 3 / 4), N - 1];
  const seen = {};
  idxs.forEach(i => {
    if (seen[i]) return;
    seen[i] = 1;
    const anchor = N > 1 ? (i === 0 ? 'start' : i === N - 1 ? 'end' : 'middle') : 'middle';
    s += '<text class="tr-axis" x="' + X(i).toFixed(1) + '" y="' + (H - 8) + '" text-anchor="' + anchor + '">' + esc(bkts[i].label) + '</text>';
  });
  s += '<rect class="tr-hit" x="' + x0 + '" y="' + y0 + '" width="' + (x1 - x0) + '" height="' + (y1 - y0) + '"/></svg>';
  return { empty, svg: s, geo: { W, H, narrow, x0, x1, y0, y1, pitch, X, Y, hi } };
}

/* 趋势卡控制器：读范围/粒度偏好 → 加载态 → 等请求 → 校验 → 有数据/空/错误三态 →
   绑定排行点选、范围切换、日期输入、粒度切换、自定义天数、按题题数、鼠标/触控/键盘读图与尺寸变化。
   单一状态对象 S；切范围/切粒度/切题数只做本地切片与分桶，不重新请求。
   按题粒度另外懒加载一次 /api/stats/module-trend-seq（S.seq 缓存；之后切范围/题数/模块都零请求）。 */
function bindTrendCard(root, request) {
  if (!root) return;
  const listBox = root.querySelector('#viz-list');
  const topBox = root.querySelector('#viz-top');
  const plot = root.querySelector('#viz-plot');
  const canvas = plot ? plot.querySelector('.tr-canvas') : null;
  const emptyEl = plot ? plot.querySelector('.tr-empty') : null;
  const tip = plot ? plot.querySelector('.tr-tip') : null;
  const rangeBox = root.querySelector('#viz-range');
  const granBox = root.querySelector('#viz-gran');
  const rangeCustom = root.querySelector('#viz-range-custom');
  const granCustom = root.querySelector('#viz-gran-custom');
  const qOpts = root.querySelector('#viz-q-opts');
  const qPresetBox = root.querySelector('#viz-q-presets');
  const qNInput = root.querySelector('#viz-q-n');
  const fromInput = root.querySelector('#viz-from');
  const toInput = root.querySelector('#viz-to');
  const granNInput = root.querySelector('#viz-gran-n');
  const rangeText = root.querySelector('#viz-range-text');
  const footBox = root.querySelector('#viz-foot');
  const live = root.querySelector('#viz-trend-live');
  const tableBox = root.querySelector('#viz-trend-table');
  if (!listBox || !topBox || !plot || !canvas || !tip || !rangeBox || !granBox) return;
  const rangeBtns = [...rangeBox.querySelectorAll('.seg-btn')];
  const granBtns = [...granBox.querySelectorAll('.seg-btn')];
  const qPresetBtns = qPresetBox ? [...qPresetBox.querySelectorAll('.seg-btn')] : [];

  const S = {
    state: 'loading', data: null, view: null, mods: null, dates: [], buckets: [], rank: [],
    range: trendReadRange(), from: trendReadDate(TREND_FROM_KEY), to: trendReadDate(TREND_TO_KEY),
    granMode: trendReadGranMode(), granN: trendReadGranN(), qn: trendReadQn(),
    seq: null, seqOff: 0, qbuckets: [], busy: false,
    sel: 0, touchedSel: false, hi: null, src: '', pinned: false, geo: null, width: 0, lastSpoken: '',
  };
  let drag = false, granTimer = 0, focusAfterRetry = false;

  /* 播报：同一句不重复念（lastSpoken 去重）；force 用于状态切换的固定文案。 */
  function speak(text, force) {
    if (!live || !text) return;
    if (!force && text === S.lastSpoken) return;
    S.lastSpoken = text;
    live.textContent = text;
  }

  function granDays() { return trendGranDays(S.granMode, S.granN); }
  /* 按题粒度（granMode === 'q'）：图表 / 提示 / 读屏都按「每 S.qn 题一组」的题序桶，而不是时间桶。 */
  function qMode() { return S.granMode === 'q'; }
  /* 按题粒度还没拿到序列：只在「按题 + 尚无缓存」时为真 → 触发一次懒加载。 */
  function needSeq() { return qMode() && !S.seq; }
  /* 当前绘图 / 提示用的桶数组：按题粒度取当前模块的题序桶（无序列时为空数组），否则是时间桶。 */
  function chartBuckets() { return qMode() ? trendQBucketsFor(S.qbuckets, S.sel) : S.buckets; }
  function chartCount() { return chartBuckets().length; }
  /* 粒度切换后的读屏文案：按题模式报题数与图点数，时间模式保持原文案不变。 */
  function granSpeak() {
    if (qMode()) return '按题分组：每 ' + S.qn + ' 题一组，共 ' + chartCount() + ' 个图点。';
    return '时间粒度：每 ' + granDays() + ' 天合并，共 ' + S.buckets.length + ' 个时间点。';
  }
  function defaultFrom() {
    const ds = S.data ? S.data.dates : [];
    return ds.length ? ds[Math.max(0, ds.length - 14)] : '';
  }
  function defaultTo() { return S.data ? S.data.to : ''; }

  function rangeTitle() {
    const v = S.view;
    if (!v) return '全部时间';
    if (v.key === 'custom') return '自定义 ' + isoMD(v.from) + '–' + isoMD(v.to);
    return TREND_RANGE_NAME[v.key];
  }
  function rangeLine() {
    const v = S.view;
    if (!v) return '';
    return isoMD(v.from) + ' – ' + isoMD(v.to) + ' · ' + S.dates.length + ' 天';
  }

  function paintControls() {
    rangeBtns.forEach(b => {
      const on = (b.dataset.range || 'all') === S.range;
      b.classList.toggle('on', on);
      b.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
    granBtns.forEach(b => {
      const on = (b.dataset.gran || '1') === S.granMode;
      b.classList.toggle('on', on);
      b.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
    if (rangeCustom) rangeCustom.hidden = S.range !== 'custom';
    if (granCustom) granCustom.hidden = S.granMode !== 'custom';
    if (qOpts) qOpts.hidden = !qMode();
    qPresetBtns.forEach(b => {
      const on = Number(b.dataset.q) === S.qn;
      b.classList.toggle('on', on);
      b.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
    if (qNInput && document.activeElement !== qNInput) qNInput.value = String(S.qn);
    if (granNInput && document.activeElement !== granNInput) granNInput.value = String(S.granN);
    if (fromInput && toInput) {
      const d = S.data;
      if (d) {
        fromInput.min = d.from; fromInput.max = d.to;
        toInput.min = d.from; toInput.max = d.to;
      }
      if (S.range === 'custom') {
        fromInput.value = S.from || (d ? (S.view ? S.view.from : d.from) : '');
        toInput.value = S.to || (d ? (S.view ? S.view.to : d.to) : '');
      }
    }
  }

  /* 只有「有数据」态才让绘图区可聚焦（空态/错误态/加载态无可读内容，不占 tab 顺序）。 */
  function setPlotA11y(interactive, M) {
    if (interactive) {
      plot.setAttribute('role', 'group');
      plot.setAttribute('tabindex', '0');
      plot.setAttribute('aria-label', '各模块正确率趋势图（' + rangeTitle() + '，' + M
        + (qMode() ? ' 个图点，每 ' + S.qn + ' 题一组' : ' 个时间点，每 ' + granDays() + ' 天合并')
        + '）。按左右方向键逐点查看，Esc 收起提示。');
    } else {
      plot.removeAttribute('role');
      plot.removeAttribute('tabindex');
      plot.removeAttribute('aria-label');
      if (document.activeElement === plot) plot.blur();
    }
  }

  function paintEmpty() {
    if (!emptyEl) return;
    if (S.state === 'loading') {
      emptyEl.hidden = false; emptyEl.className = 'tr-empty is-loading';
      emptyEl.textContent = S.busy ? '正在加载按题分组数据…' : '正在统计各模块正确率…';
      return;
    }
    if (S.state === 'error') { emptyEl.hidden = true; return; }
    const mod = S.mods ? S.mods[S.sel] : null;
    if (S.state === 'empty') {
      emptyEl.hidden = false; emptyEl.className = 'tr-empty';
      emptyEl.textContent = '所选时间范围还没有作答记录';
      return;
    }
    // 按题粒度按题序判断「该模块在范围内有没有作答」；时间模式仍按主数据的题数。
    const modEmpty = qMode() ? !(S.qbuckets && S.qbuckets[S.sel] && S.qbuckets[S.sel].length) : (mod && mod.n === 0);
    if (modEmpty) {
      emptyEl.hidden = false; emptyEl.className = 'tr-empty';
      emptyEl.textContent = '该模块在所选时间范围内无作答';
      return;
    }
    emptyEl.hidden = true;
  }

  /* 本地重算桶：按题粒度用题序（按当前切片窗口过滤后每 S.qn 题一组），否则是时间桶。
     两者互斥：按题模式不保留时间桶，时间模式不保留题序桶。 */
  function recomputeBuckets() {
    if (qMode()) {
      S.buckets = [];
      S.qbuckets = S.seq && S.mods ? trendQBuckets(S.seq, S.seqOff, S.dates.length, S.qn) : [];
    } else {
      S.qbuckets = [];
      S.buckets = trendBuckets(S.mods, S.dates, granDays());
    }
  }

  /* 根据当前范围与粒度重算视图：范围解析 → 切片 → 排行 → 分桶；返回是否成功。
     正在拉按题序列（S.busy）时不重算：偏好已记下，等序列到手再按最新偏好重算。 */
  function computeView() {
    if (!S.data || S.busy) return false;
    if (S.range === 'custom') {
      if (!S.from) S.from = defaultFrom();
      if (!S.to) S.to = defaultTo();
      const cb = trendRangeBounds(S.data, 'custom', S.from, S.to);
      S.from = cb.from; S.to = cb.to;
      trendSaveDate(TREND_FROM_KEY, S.from); trendSaveDate(TREND_TO_KEY, S.to);
    }
    const bounds = trendRangeBounds(S.data, S.range, S.from, S.to);
    const sliced = trendSlice(S.data, bounds.from, bounds.to);
    if (!sliced.dates.length) return false;
    S.view = { key: S.range, from: bounds.from, to: bounds.to };
    S.dates = sliced.dates;
    S.mods = trendMods(sliced);
    S.rank = trendRank(S.mods);
    // 按题序列的 dayIndex 相对整段 data.dates；切片是它的连续子段，记下起点即可换算。
    S.seqOff = Math.max(0, S.data.dates.indexOf(bounds.from));
    recomputeBuckets();
    S.state = S.mods.every(x => x.n === 0) ? 'empty' : 'ready';
    if (!S.touchedSel && S.rank.length) S.sel = S.rank[0].idx;
    return true;
  }

  function fillTip(idx) {
    const bk = chartBuckets()[idx];
    if (!bk || !S.mods || !S.dates) return;
    tip.innerHTML = trendTipHtml(bk, S.sel, S.mods[S.sel].m, S.dates);
    tip.hidden = false;
  }

  function placeTip() {
    if (!S.geo || S.hi == null) { tip.hidden = true; return; }
    const pos = trendPlaceTip(S.geo, S.hi, tip.offsetWidth, tip.offsetHeight);
    tip.style.left = pos.left + 'px';
    tip.style.top = pos.top + 'px';
  }

  /* 重绘：只替换 .tr-canvas 的 innerHTML（.tr-tip 是常驻兄弟，不会被冲掉）；保留 hi 并重新定位 tooltip。 */
  function drawPlot() {
    const W = Math.round(plot.clientWidth);
    if (!W) return;
    S.width = W;
    if (S.state === 'loading') { canvas.innerHTML = trendFrameSvg(W); S.geo = null; return; }
    if (S.state === 'error' || !S.mods || !S.view) return;
    const mod = S.mods[S.sel];
    const emptyAll = S.state === 'empty';
    for (let i = 0; i < TREND_MOD_NAMES.length; i++) root.classList.remove(trendCatClass(i));
    root.classList.add(trendCatClass(S.sel));
    const res = trendDrawSvg(chartBuckets(), S.sel, {
      W, H: W < 620 ? 184 : 206,
      hi: emptyAll ? null : S.hi,
      total: { c: mod.c, n: mod.n },
      summary: trendSummary(mod, TREND_RANGE_NAME[S.view.key] + '（' + rangeLine() + '）'),
    });
    if (!res) return;
    canvas.innerHTML = res.svg;
    S.geo = res.geo;
    paintEmpty();
    if (emptyAll) {
      S.geo = null; S.hi = null; S.pinned = false; tip.hidden = true;
      return;
    }
    if (S.hi != null) { fillTip(S.hi); placeTip(); }
  }

  function renderList() {
    listBox.innerHTML = (S.rank || []).map((m, i) => {
      const rate = trendPct(m.c, m.n);
      return '<button type="button" class="tr-item ' + trendCatClass(m.idx) + (m.idx === S.sel ? ' on' : '')
        + (rate == null ? ' is-null' : '') + '" role="option" data-idx="' + m.idx
        + '" aria-selected="' + (m.idx === S.sel ? 'true' : 'false') + '">'
        + '<span class="rk">' + String(i + 1).padStart(2, '0') + '</span>'
        + '<i class="tr-dot"></i><span class="nm">' + esc(m.m) + '</span>'
        + '<span class="vl">' + (rate == null ? '—' : rate) + '</span></button>';
    }).join('');
  }

  function renderTop() {
    if (S.state === 'loading' || S.state === 'error' || !S.mods) { topBox.innerHTML = ''; return; }
    const mod = S.mods[S.sel];
    const rate = trendPct(mod.c, mod.n);
    const r7 = trendRecent(mod, 7);
    topBox.innerHTML =
      '<div><div class="tr-kicker">当前查看 · ' + esc(rangeTitle()) + '</div>'
      + '<div class="tr-title"><h3>' + esc(mod.m) + '</h3><span class="tr-big">'
      + (rate == null ? '—' : esc(rate.replace('%', '')) + '<small>%</small>') + '</span></div></div>'
      + '<div class="tr-meta"><span class="tr-chip">累计 <b>' + mod.c + ' / ' + mod.n + '</b> 题</span>'
      + '<span class="tr-chip">近 7 天 <b>' + (r7 ? r7.pct : '—') + '</b></span></div>';
  }

  function renderFoot() {
    if (!footBox) return;
    if (S.state === 'loading' || S.state === 'error' || !S.mods) { footBox.textContent = ''; return; }
    const mod = S.mods[S.sel];
    // 累计题数仍按所选时间范围口径；按题粒度追加当前分组，方便对照图上的题号刻度。
    footBox.textContent = mod.m + ' · 作答 ' + mod.n + ' 题' + (qMode() ? ' · 每 ' + S.qn + ' 题一组' : '');
  }

  function renderAll() {
    if (S.state === 'error') {
      root.classList.add('is-error');
      root.classList.remove('is-loading');
      listBox.innerHTML = ''; topBox.innerHTML = '';
      if (footBox) footBox.textContent = '';
      if (rangeText) rangeText.textContent = '';
      if (tableBox) tableBox.innerHTML = '';
      return;
    }
    root.classList.remove('is-error');
    paintControls();
    if (S.state === 'loading') {
      root.classList.add('is-loading');
      listBox.innerHTML = ''; topBox.innerHTML = '';
      if (footBox) footBox.textContent = '';
      if (rangeText) rangeText.textContent = '';
      paintEmpty();
      drawPlot();
      return;
    }
    root.classList.remove('is-loading');
    renderList();
    renderTop();
    renderFoot();
    if (rangeText) rangeText.innerHTML = '<b>' + esc(TREND_RANGE_NAME[S.view.key]) + '</b> · ' + esc(rangeLine());
    const emptyAll = S.state === 'empty';
    const rangeDesc = TREND_RANGE_NAME[S.view.key] + '（' + rangeLine() + '），';
    if (tableBox) {
      tableBox.innerHTML = emptyAll ? '' : (qMode()
        ? trendQTableHtml(S.qbuckets, S.mods, rangeDesc, S.qn)
        : trendTableHtml(S.buckets, S.mods, S.dates, rangeDesc, granDays()));
    }
    setPlotA11y(!emptyAll && chartCount() > 0, chartCount());
    drawPlot();
  }

  function setLoadingUi(announce) {
    S.state = 'loading'; S.data = null; S.view = null; S.mods = null; S.dates = []; S.buckets = []; S.rank = [];
    S.busy = false; S.qbuckets = []; S.seqOff = 0;      // S.seq 是缓存：重拉主数据不丢已取回的题序
    S.hi = null; S.src = ''; S.pinned = false; S.geo = null; S.lastSpoken = '';
    plot.classList.remove('is-error');
    plot.setAttribute('aria-busy', 'true');
    setPlotA11y(false);
    tip.hidden = true;
    root.classList.remove('is-error');
    if (tableBox) tableBox.innerHTML = '';
    paintControls();
    renderAll();
    if (announce) speak('正在重新加载正确率趋势。');
  }

  /* 懒加载按题序列时的加载态：只清视图相关字段，保留主数据 S.data（重试不必重拉主数据）。 */
  function setSeqLoading() {
    S.state = 'loading'; S.busy = true;
    S.view = null; S.mods = null; S.dates = []; S.buckets = []; S.qbuckets = []; S.rank = [];
    S.hi = null; S.src = ''; S.pinned = false; S.geo = null; S.lastSpoken = '';
    plot.classList.remove('is-error');
    plot.setAttribute('aria-busy', 'true');
    setPlotA11y(false);
    tip.hidden = true;
    root.classList.remove('is-error');
    if (tableBox) tableBox.innerHTML = '';
    paintControls();
    renderAll();
  }

  function showError() {
    S.state = 'error'; S.busy = false; S.hi = null; S.src = ''; S.pinned = false; S.geo = null;
    S.mods = null; S.buckets = []; S.qbuckets = []; S.rank = [];
    plot.classList.add('is-error');
    plot.setAttribute('aria-busy', 'false');
    setPlotA11y(false);
    tip.hidden = true;
    if (emptyEl) emptyEl.hidden = true;
    renderAll();
    canvas.innerHTML = '<p class="tr-msg" role="status">暂时无法加载正确率趋势。 '
      + '<button type="button" class="tr-retry">重试</button></p>';
    const btn = canvas.querySelector('.tr-retry');
    if (btn) btn.onclick = () => retry();
    if (tableBox) tableBox.innerHTML = '';
    speak('暂时无法加载正确率趋势。', true);
  }

  /* 重试：主数据缺了重拉主数据；主数据还在但按题序列没到，就只重拉序列（不丢主数据）。 */
  function retry() {
    focusAfterRetry = true;
    if (!S.data) reload();
    else if (needSeq()) loadSeq();
    else reload();
  }

  /* 懒加载按题序列（只请求一次，成功后缓存在 S.seq）。 */
  function loadSeq() {
    setSeqLoading();
    API(TREND_SEQ_API).then(data => ({ data }), error => ({ error })).then(onSeq, onSeq);
  }

  function onSeq(res) {
    if (!root.isConnected) return;             // 视图已被替换：结果丢弃
    S.busy = false;
    const err = res && res.error;
    if (err) {
      // 401 / 代看失效：页面马上被转走，不渲染错误、不播报
      if (err.status === 401 || err.viewasExpired) return;
      showError();
      return;
    }
    const data = res && res.data;
    if (!trendSeqValid(data)) { showError(); return; }   // 坏序列一律当失败，不渲染脏图
    S.seq = trendSeqMods(data);
    if (!S.data) { reload(); return; }         // 主数据已不在（异常路径）：兜底重拉主数据
    if (!computeView()) { showError(); return; }
    plot.classList.remove('is-error');
    plot.setAttribute('aria-busy', 'false');
    renderAll();
    if (focusAfterRetry && !S.state.startsWith('empty') && root.isConnected) {
      try { plot.focus({ preventScroll: true }); } catch (e) { }   // 重试成功后焦点不回落到 body
    }
    focusAfterRetry = false;
  }

  /* 视图算完后的收尾：按题粒度还没拿到序列 → 懒加载（进入 loading 态）；否则正常重绘。 */
  function settleView() {
    if (needSeq()) { loadSeq(); return; }
    plot.classList.remove('is-error');
    plot.setAttribute('aria-busy', 'false');
    renderAll();
  }

  function onResult(res) {
    if (!root.isConnected) return;             // 视图已被替换：DOM 丢弃即可
    const err = res && res.error;
    if (err) {
      // 401 / 代看失效：页面马上被 onExpired() / 清视角逻辑转走，不渲染错误、不播报
      if (err.status === 401 || err.viewasExpired) return;
      showError();
      return;
    }
    const data = res && res.data;
    if (!trendValid(data)) { showError(); return; }   // 坏数据一律当失败，不渲染脏图
    S.data = data; S.busy = false;
    if (!computeView()) { showError(); return; }
    plot.classList.remove('is-error');
    plot.setAttribute('aria-busy', 'false');
    if (needSeq()) { loadSeq(); return; }      // 按题粒度（含恢复回来的偏好）：主数据到手后才懒加载序列
    renderAll();
    if (focusAfterRetry && !S.state.startsWith('empty') && root.isConnected) {
      try { plot.focus({ preventScroll: true }); } catch (e) { }   // 重试成功后焦点不回落到 body
    }
    focusAfterRetry = false;
  }

  function reload() {
    setLoadingUi(true);
    API(TREND_API).then(data => ({ data }), error => ({ error })).then(onResult, onResult);
  }

  /* ---------- 时间范围：全部 / 本月 / 自定义（本地切片，零请求） ---------- */
  rangeBox.addEventListener('click', ev => {
    const btn = ev.target && ev.target.closest ? ev.target.closest('.seg-btn') : null;
    if (!btn || !rangeBox.contains(btn)) return;
    const key = btn.dataset.range || 'all';
    if (key !== 'all' && key !== 'month' && key !== 'custom') return;
    if (key === S.range) return;
    S.range = key;
    trendSaveRange(key);
    S.hi = null; S.src = ''; S.pinned = false; S.lastSpoken = '';
    tip.hidden = true;
    if (key === 'custom' && S.data) {
      // 首次用自定义：默认最近 14 天（不超出数据范围）
      if (!S.from || !S.to || S.to < S.data.from || S.from > S.data.to) {
        S.from = defaultFrom(); S.to = defaultTo();
      }
    }
    if (S.data && computeView()) settleView();
    else { paintControls(); paintEmpty(); }
    clearTimeout(granTimer);
    granTimer = setTimeout(() => speak('统计范围：' + TREND_RANGE_NAME[S.range] + '，共 ' + S.dates.length + ' 天。', true), 200);
  });

  function applyCustomDates() {
    if (!S.data) return;
    const b = trendRangeBounds(S.data, 'custom', S.from, S.to);
    S.from = b.from; S.to = b.to;
    trendSaveDate(TREND_FROM_KEY, S.from); trendSaveDate(TREND_TO_KEY, S.to);
    S.hi = null; S.src = ''; S.pinned = false; S.lastSpoken = '';
    tip.hidden = true;
    if (computeView()) settleView();
  }
  if (fromInput) fromInput.addEventListener('change', () => {
    const v = fromInput.value;
    if (!/^\d{4}-\d{2}-\d{2}$/.test(v) || !S.data) { paintControls(); return; }
    S.from = v;
    if (S.to && S.from > S.to) S.to = S.from;
    applyCustomDates();
  });
  if (toInput) toInput.addEventListener('change', () => {
    const v = toInput.value;
    if (!/^\d{4}-\d{2}-\d{2}$/.test(v) || !S.data) { paintControls(); return; }
    S.to = v;
    if (S.from && S.to < S.from) S.from = S.to;
    applyCustomDates();
  });

  /* ---------- 粒度：按日 / 3 天 / 7 天 / 按题 / 自定义每 N 天 ----------
     时间三档与自定义天数仍是本地分桶、零请求；只有「按题」在还没有题序缓存时懒加载一次序列，
     拿到之后切范围 / 切题数 / 切模块都只走本地分桶。 */
  function applyGranChange() {
    S.hi = null; S.src = ''; S.pinned = false; S.lastSpoken = '';
    tip.hidden = true;
    clearTimeout(granTimer);
    if (needSeq()) { loadSeq(); return; }      // 按题且无缓存：进入加载态，拿到序列后自己重算并重绘
    if (S.mods && S.view) {
      recomputeBuckets();
      if (S.state === 'ready') setPlotA11y(chartCount() > 0, chartCount());
      renderAll();
    } else paintControls();
    granTimer = setTimeout(() => speak(granSpeak(), true), 200);
  }
  granBox.addEventListener('click', ev => {
    const btn = ev.target && ev.target.closest ? ev.target.closest('.seg-btn') : null;
    if (!btn || !granBox.contains(btn)) return;
    const mode = btn.dataset.gran || '1';
    if (mode !== '1' && mode !== '3' && mode !== '7' && mode !== 'q' && mode !== 'custom') return;
    if (mode === S.granMode) return;
    S.granMode = mode;
    trendSaveGranMode(mode);
    applyGranChange();
  });
  if (granNInput) granNInput.addEventListener('change', () => {
    const raw = parseInt(granNInput.value, 10);
    if (!isFinite(raw)) { granNInput.value = String(S.granN); return; }
    const n = Math.max(TREND_GRAN_MIN, Math.min(TREND_GRAN_MAX, raw));
    S.granN = n;
    trendSaveGranN(n);
    granNInput.value = String(n);
    if (S.granMode !== 'custom') return;
    applyGranChange();
  });

  /* ---------- 按题粒度：每几题一组（预设 10 / 15 / 20 / 30 + 自定义 5–100，本地重算，零请求） ---------- */
  function applyQnChange() {
    S.hi = null; S.src = ''; S.pinned = false; S.lastSpoken = '';
    tip.hidden = true;
    clearTimeout(granTimer);
    if (needSeq()) { loadSeq(); return; }      // 按题但序列没到手（上次失败等）：重新懒加载
    if (S.mods && S.view) {
      recomputeBuckets();
      if (S.state === 'ready') setPlotA11y(chartCount() > 0, chartCount());
      renderAll();
    } else paintControls();
    granTimer = setTimeout(() => speak(granSpeak(), true), 200);
  }
  if (qPresetBox) qPresetBox.addEventListener('click', ev => {
    const btn = ev.target && ev.target.closest ? ev.target.closest('.seg-btn') : null;
    if (!btn || !qPresetBox.contains(btn)) return;
    const n = Number(btn.dataset.q);
    if (!isFinite(n) || n < TREND_QN_MIN || n > TREND_QN_MAX) return;
    if (n === S.qn) return;
    S.qn = n;
    trendSaveQn(n);
    applyQnChange();
  });
  if (qNInput) qNInput.addEventListener('change', () => {
    const raw = qNInput.value === '' ? NaN : Number(qNInput.value);
    if (!isFinite(raw)) { qNInput.value = String(S.qn); paintControls(); return; }   // 非法输入恢复当前值
    const n = trendNormQn(raw);                                                       // 夹到 5–100 并取整
    qNInput.value = String(n);
    if (n === S.qn) { paintControls(); return; }
    S.qn = n;
    trendSaveQn(n);
    applyQnChange();
  });

  /* ---------- 排行点选 ---------- */
  listBox.addEventListener('click', ev => {
    const btn = ev.target && ev.target.closest ? ev.target.closest('.tr-item') : null;
    if (!btn || !listBox.contains(btn)) return;
    const idx = parseInt(btn.dataset.idx, 10);
    if (!(idx >= 0 && idx < TREND_MOD_NAMES.length) || idx === S.sel) return;
    S.sel = idx; S.touchedSel = true;
    S.hi = null; S.src = ''; S.pinned = false; S.lastSpoken = '';
    tip.hidden = true;
    if (S.mods && S.view) renderAll(); else paintControls();
  });

  function collapse() {
    S.hi = null; S.src = ''; S.pinned = false; S.lastSpoken = '';
    tip.hidden = true;
    if (S.state === 'ready') drawPlot();
  }

  /* ---------- 读图：鼠标 / 触控 / 键盘 三套输入，共用 hi + src + pinned ---------- */
  function bucketAt(clientX) {
    const g = S.geo;
    if (!g) return null;
    const rect = plot.getBoundingClientRect();
    if (!rect.width) return null;
    const x = (clientX - rect.left) * (g.W / rect.width);     // 容差 1px：按实测宽度换算到 SVG 坐标
    if (x < g.x0 - 6 || x > g.x1 + 6) return null;             // 绘图区外 → 视同移出
    if (!g.pitch) return 0;
    return Math.max(0, Math.min(chartCount() - 1, Math.round((x - g.x0) / g.pitch)));
  }

  function setHi(idx, src, pinned) {
    if (S.state !== 'ready' || !S.geo) return;
    if (idx == null || idx < 0 || idx >= chartCount()) return;
    S.hi = idx; S.src = src; S.pinned = !!pinned;
    drawPlot();
    fillTip(idx);
    placeTip();
  }

  function announceBucket(force) {
    if (S.hi == null || !S.mods || !S.dates) return;
    const bk = chartBuckets()[S.hi];
    if (!bk) return;
    speak(trendLiveText(bk, S.sel, S.mods[S.sel].m, S.dates), force);
  }

  plot.addEventListener('pointerdown', ev => {
    if (S.state !== 'ready' || !S.geo) return;
    if (ev.pointerType === 'mouse') return;    // 鼠标点击不产生 tooltip、不跳转（纯只读卡片）
    const idx = bucketAt(ev.clientX);
    if (idx == null) { collapse(); return; }
    if (S.pinned && S.hi === idx) { drag = false; collapse(); return; }   // 再点同一桶 → 收起
    drag = true;
    try { plot.setPointerCapture(ev.pointerId); } catch (e) { }
    setHi(idx, 'touch', true);                 // 触控立即 sticky：抬手不消失
    announceBucket();
  });

  plot.addEventListener('pointermove', ev => {
    if (S.state !== 'ready' || !S.geo) return;
    if (ev.pointerType === 'mouse') {
      if (S.pinned) return;                    // 触控留下的 sticky 不被鼠标路过顶掉
      const idx = bucketAt(ev.clientX);
      if (idx == null) { if (S.hi != null && S.src === 'mouse') collapse(); return; }
      if (S.hi === idx && S.src === 'mouse') { placeTip(); return; }
      setHi(idx, 'mouse', false);              // 鼠标移动不播报（否则读屏会被刷屏）
      return;
    }
    if (!drag || !S.pinned) return;            // 触控：按住横向拖动 scrub
    const idx = bucketAt(ev.clientX);
    if (idx != null && idx !== S.hi) setHi(idx, 'touch', true);
  });

  plot.addEventListener('pointerup', ev => {
    if (ev.pointerType === 'mouse' || !drag) return;
    drag = false;
    announceBucket();                          // 抬手时只播报最终桶
  });
  plot.addEventListener('pointercancel', () => {
    drag = false;
    if (S.pinned) collapse();                  // 页面开始纵向滚动：收起
  });
  plot.addEventListener('pointerleave', ev => {
    if (ev.pointerType !== 'mouse' || S.src !== 'mouse') return;
    collapse();
  });

  /* 文档级捕获：sticky 时点绘图区外任意处收起（视图已替换则自摘监听）。 */
  const onDocDown = ev => {
    if (!root.isConnected) { document.removeEventListener('pointerdown', onDocDown, true); return; }
    if (!S.pinned) return;
    if (plot.contains(ev.target)) return;      // 图内的点按由 plot 自己处理（同桶收起 / 换桶）
    collapse();
  };
  document.addEventListener('pointerdown', onDocDown, true);

  /* 键盘：单 tab stop（#viz-plot），不设 N 个 tab stop；鼠标点出的焦点不自动激活（:focus-visible 判定）。 */
  plot.addEventListener('focusin', () => {
    if (S.state !== 'ready' || S.pinned) return;
    let kb = false;
    try { kb = plot.matches(':focus-visible'); } catch (e) { kb = false; }
    if (!kb) return;
    setHi(chartCount() - 1, 'key', false);     // 键盘进入默认读最新一桶
    announceBucket();
  });

  plot.addEventListener('keydown', ev => {
    if (S.state !== 'ready' || !S.geo) return;
    const M = chartCount();
    const key = ev.key;
    if (key === 'Escape') { if (S.hi != null) collapse(); return; }
    if (key !== 'ArrowLeft' && key !== 'ArrowRight' && key !== 'Home' && key !== 'End') return;
    ev.preventDefault();                       // 防页面横向滚动 / 滚屏
    const cur = S.hi == null ? M - 1 : S.hi;
    let idx = cur;
    if (key === 'ArrowLeft') idx = Math.max(0, cur - 1);
    else if (key === 'ArrowRight') idx = Math.min(M - 1, cur + 1);
    else if (key === 'Home') idx = 0;
    else idx = M - 1;
    if (S.hi === idx && S.src === 'key') { placeTip(); return; }   // 到头不再动（不循环）
    setHi(idx, 'key', false);
    announceBucket();
  });

  plot.addEventListener('focusout', () => {
    if (S.src === 'key' && S.hi != null) collapse();   // 键盘激活的提示随焦点离开收起；触控 sticky 保持
  });

  /* 尺寸变化（旋转屏幕 / 侧栏收起展开 / 字号设置 / 浏览器缩放）：按新宽度重绘，保留 hi 与 pinned。 */
  function onWidthMaybeChanged() {
    if (!root.isConnected) return;
    const W = Math.round(plot.clientWidth);
    if (!W || W === S.width) return;
    drawPlot();
    if (S.state === 'ready') setPlotA11y(chartCount() > 0, chartCount());
  }
  if (typeof ResizeObserver === 'function') {
    const ro = new ResizeObserver(() => {
      if (!root.isConnected) { ro.disconnect(); return; }
      onWidthMaybeChanged();
    });
    ro.observe(plot);
  } else {
    const onWinResize = () => {
      if (!root.isConnected) { window.removeEventListener('resize', onWinResize); return; }
      onWidthMaybeChanged();
    };
    window.addEventListener('resize', onWinResize);   // 仅在 ResizeObserver 不可用时的兜底
  }

  paintControls();
  setLoadingUi(false);
  request.then(onResult, onResult);
}

/* 时长口径（新题 / 作答 / 手动）已停用：卡片改为固定拆出答题、复习、解析三段，
   见 timeStripHtml()。服务端仍保留 mode / minutes 字段，老数据不会报错。 */
let workspacePrefs = null;
let workspaceRequest = null;

function workspaceImageSrc(value) {
  return typeof value === 'string' && /^data:image\/(?:png|jpeg|webp);base64,[A-Za-z0-9+/]+={0,2}$/.test(value) ? value : '';
}

function syncWorkspaceSignature() {
  const profile = document.getElementById('workspace-profile');
  const signature = document.getElementById('workspace-signature');
  profile.disabled = !ME || !!VIEWAS;
  const image = workspaceImageSrc(workspacePrefs?.signature_image);
  const text = workspacePrefs?.signature || '';
  signature.hidden = profile.disabled || !(image || text);
  signature.innerHTML = signature.hidden ? '' : `${image ? `<img src="${image}" alt="">` : ''}${text ? `<span>${esc(text)}</span>` : ''}`;
  const name = ME?.name || ME?.username || '时习之';
  profile.setAttribute('aria-label', profile.disabled ? name : `${name}，编辑昵称和签名`);
  profile.title = profile.disabled ? name : '编辑昵称和签名';
}

function loadWorkspacePrefs() {
  if (VIEWAS || !ME) return Promise.resolve(null);
  if (workspaceRequest) return workspaceRequest;
  const account = ME;
  workspaceRequest = API('/api/workspace').then(result => {
    if (ME !== account) return null;
    workspacePrefs = result.workspace || null;
    syncWorkspaceSignature();
    return workspacePrefs;
  }).catch(() => null).finally(() => { workspaceRequest = null; });
  return workspaceRequest;
}

function heroAccPct(box) {
  return box && box.n ? Math.round(box.acc) : null;
}

/* 今日 / 历史两个整体正确率恒常并排显示（不再提供隐藏开关） */
function heroAccNums(acc) {
  const rows = [['today', '今日'], ['history', '历史']];
  return `<div class="folio-acc-nums">${rows.map(([id, label]) => {
    const box = id === 'today' ? acc.today : acc.history;
    const pct = heroAccPct(box);
    return `<div class="folio-acc-num${pct == null ? ' is-empty' : ''}">
      <span>${label}正确率</span>
      <strong>${pct == null ? '—' : pct + '<small>%</small>'}</strong>
      <em>${box && box.n ? box.n.toLocaleString() + ' 题' : '暂无作答'}</em>
      <i aria-hidden="true"><b style="width:${pct == null ? 0 : pct}%"></b></i>
    </div>`;
  }).join('')}</div>`;
}

function heroAccModuleGrid(box) {
  const rows = new Map(((box && box.by_module) || []).map(x => [x.k, x]));
  return (BOOT.modules || []).map(({ module }) => {
    const row = rows.get(module);
    const pct = row && row.n ? Math.round(row.acc) : null;
    return `<a class="folio-acc-module${pct == null ? ' is-empty' : ''}" href="#/study?mode=new&module=${encodeURIComponent(module)}" aria-label="练习${esc(module)}新题">
      <span>${esc(module)}</span><strong>${pct == null ? '—' : pct + '%'}</strong>
      <i aria-hidden="true"><b style="width:${pct == null ? 0 : pct}%"></b></i>
    </a>`;
  }).join('');
}

/* 今日各模块与历史各模块合并成同一格，靠两个小按钮切口径；两档恒常都在 */
function heroAccModules(acc) {
  const tabs = [['today', '今日'], ['history', '历史']];
  const first = tabs[0][0];
  return `<div class="folio-acc-modules" data-acc-range="${first}">
    <div class="folio-acc-modules-head">
      <span>各模块正确率</span>
      <div class="folio-acc-tabs" role="tablist" aria-label="各模块正确率时间段">
        ${tabs.map(([id, label]) => `<button type="button" role="tab" data-acc-range="${id}" aria-selected="${id === first}"${id === first ? ' class="is-on"' : ''}>${label}</button>`).join('')}
      </div>
    </div>
    <div class="folio-acc-module-grid">${heroAccModuleGrid(first === 'today' ? acc.today : acc.history)}</div>
  </div>`;
}

function heroAccuracyHtml(acc) {
  if (!acc) acc = { today: { n: 0, by_module: [] }, history: { n: 0, by_module: [] } };
  const nums = heroAccNums(acc);
  const mods = heroAccModules(acc);
  return `<div class="folio-acc-pair">${nums}${mods}</div>`;
}

/* 卡片上的「今日 / 历史」切换：只换模块网格，不重绘整张卡片 */
function bindHeroAcc(host, acc) {
  if (!host || host._kgAccBound) return;
  host._kgAccBound = true;
  host.addEventListener('click', event => {
    const btn = event.target.closest('.folio-acc-tabs [data-acc-range]');
    if (!btn || !host.contains(btn) || !acc) return;
    const wrap = btn.closest('.folio-acc-modules');
    const grid = wrap && wrap.querySelector('.folio-acc-module-grid');
    if (!grid) return;
    const range = btn.dataset.accRange;
    wrap.dataset.accRange = range;
    wrap.querySelectorAll('.folio-acc-tabs [data-acc-range]').forEach(item => {
      const on = item === btn;
      item.classList.toggle('is-on', on);
      item.setAttribute('aria-selected', on ? 'true' : 'false');
    });
    grid.innerHTML = heroAccModuleGrid(range === 'today' ? acc.today : acc.history);
  });
}

/* 今日总复习时长作为主信息，答题 / 复习 / 解析统一作为下方小字分项 */
function timeStripHtml(stats) {
  const parts = (stats && stats.today_parts) || {};
  const total = Number(stats && stats.today_ms) || 0;
  return `<span class="folio-time-total"><i>今日总复习</i><b class="folio-time-total-value">${durHtml(total)}</b></span>` +
    `<span class="folio-time-parts">${[['answer', '答题'], ['review', '复习'], ['analysis', '解析']]
      .map(([k, label]) => `<span><i>${label}</i><b>${durHtml(parts[k])}</b></span>`).join('')}</span>`;
}

function renderWorkspaceHero(hero, stats, prefs) {
  if (!hero) return;
  const strip = hero.querySelector('.folio-time-strip');
  if (strip) {
    strip.innerHTML = timeStripHtml(stats);
    strip.title = '今日答题、复习与看解析分别用的时间';
  }
  const badge = hero.querySelector('.folio-time-manual');
  if (badge) badge.hidden = true;
  const ratio = String(prefs?.card_ratio || '16:9').replace(':', '/');
  hero.style.setProperty('--folio-ratio', ratio);
  syncCardMinHeight(hero);
  const acc = hero.querySelector('#folio-accuracy');
  if (acc) {
    acc.innerHTML = heroAccuracyHtml(hero._kgAcc);
    bindHeroAcc(acc, hero._kgAcc);
  }
  const image = hero.querySelector('.folio-custom-cover');
  const source = workspaceImageSrc(prefs?.background);
  if (source) image.src = source;
  else image.removeAttribute('src');
  image.hidden = !source;
  // 蒙版浓度：0 = 背景图原样，100 = 完全被纸色盖住（.folio-study::before 的不透明度）
  const mask = heroMask(prefs);
  hero.style.setProperty('--folio-mask', String(mask / 100));
  hero.classList.toggle('has-cover', Boolean(source));
  hero.classList.toggle('is-sheer', mask < 55);
  hero.dataset.textColor = ['auto', 'dark', 'light'].includes(prefs?.card_text_color) ? prefs.card_text_color : 'auto';
}

function heroMask(prefs) {
  const value = Number(prefs && prefs.card_mask);
  return Number.isFinite(value) ? Math.min(100, Math.max(0, Math.round(value))) : 78;
}

/* 卡片比例只当「最小高度」用。
   以前用 aspect-ratio 写死高度：内容一多（多选了正确率、窄一点的宽屏）就会溢出卡片外，
   而下半截没有背景图、也没有蒙版，看着像蒙版错位。改为按宽度算出目标高度设成 min-height，
   卡片随内容长高时背景与蒙版始终盖满整张卡。 */
function syncCardMinHeight(hero) {
  if (!hero) return;
  const [rw, rh] = String(hero.style.getPropertyValue('--folio-ratio') || '16/9').split('/').map(Number);
  let lastWidth = 0;
  const apply = () => {
    if (!hero.isConnected) return;
    const width = hero.clientWidth;
    const wide = window.innerWidth >= 900;
    if (!wide || !width || !(rw > 0) || !(rh > 0)) {
      hero.style.minHeight = '';
      lastWidth = 0;
      return;
    }
    if (width === lastWidth) return;
    lastWidth = width;
    hero.style.minHeight = Math.round(width * rh / rw) + 'px';
  };
  apply();
  try {
    if (hero._kgRatioRO) hero._kgRatioRO.disconnect();
    const ro = new ResizeObserver(apply);
    ro.observe(hero.parentElement || hero);   // 观察外层，避免改自身高度又触发自己
    hero._kgRatioRO = ro;
  } catch (e) {
    window.addEventListener('resize', apply, { passive: true });
  }
}

async function compressWorkspaceImage(file, kind) {
  if (!['image/png', 'image/jpeg', 'image/webp'].includes(file.type) || file.size > 12 * 1024 * 1024) {
    throw new Error('请选择 12 MB 以内的 PNG、JPEG 或 WebP 图片');
  }
  const image = await createImageBitmap(file);
  try {
    const canvas = document.createElement('canvas');
    const limit = kind === 'signature_image' ? 256 : 1440;
    const scale = Math.min(1, limit / Math.max(image.width, image.height));
    canvas.width = Math.max(1, Math.round(image.width * scale));
    canvas.height = Math.max(1, Math.round(image.height * scale));
    const context = canvas.getContext('2d');
    for (const quality of [.86, .68, .48, .32]) {
      context.clearRect(0, 0, canvas.width, canvas.height);
      context.drawImage(image, 0, 0, canvas.width, canvas.height);
      const data = canvas.toDataURL('image/webp', quality);
      if (data.length <= 320000 && workspaceImageSrc(data)) return data;
      canvas.width = Math.max(1, Math.round(canvas.width * .78));
      canvas.height = Math.max(1, Math.round(canvas.height * .78));
    }
    throw new Error('图片压缩失败，请换一张图片');
  } finally {
    image.close();
  }
}

async function openWorkspaceEditor(section, trigger, hero, stats) {
  if (VIEWAS || !ME || document.getElementById('workspace-editor')) return;
  const account = ME;
  const prefs = await loadWorkspacePrefs();
  if (!trigger.isConnected || VIEWAS || ME !== account || !tok() || document.getElementById('workspace-editor')) return;
  if (!prefs) { toast('暂时无法加载个性化设置，请重试'); return; }
  const signature = section === 'signature';
  const key = signature ? 'signature_image' : 'background';
  const currentName = account.name || account.username || '';
  const title = signature ? '编辑昵称和签名' : '卡片比例与背景';
  const ratio = prefs.card_ratio || '16:9';
  const presets = ['16:9', '4:3', '3:2', '21:9', '1:1'];
  const ratioPick = presets.includes(ratio) ? ratio : 'custom';
  const [ratioW, ratioH] = ratio.split(':');
  const dialog = document.createElement('dialog');
  dialog.id = 'workspace-editor';
  dialog.className = 'workspace-editor';
  dialog.setAttribute('aria-labelledby', 'workspace-editor-title');
  dialog.innerHTML = `<form class="workspace-editor-form">
    <header><h2 id="workspace-editor-title">${title}</h2><button type="button" class="btn ghost" data-close>取消</button></header>
    ${signature ? `<label class="fld">昵称<input name="nickname" required autofocus placeholder="填写昵称"></label>
      <label class="fld">签名<input name="signature" maxlength="80" placeholder="填写一句签名"></label>` : `
      <label class="fld">卡片比例<select name="ratio">
        ${presets.map(x => `<option value="${x}" ${x === ratioPick ? 'selected' : ''}>${x === '16:9' ? '16:9（默认）' : x}</option>`).join('')}
        <option value="custom" ${ratioPick === 'custom' ? 'selected' : ''}>自定义…</option>
      </select></label>
      <div class="fld workspace-ratio-custom" data-ratio-custom hidden>自定义宽高比
        <span class="workspace-ratio-inputs"><input name="rw" type="number" min="1" max="40" step="1" value="${esc(ratioW)}"> : <input name="rh" type="number" min="1" max="40" step="1" value="${esc(ratioH)}"></span>
        <small>每边 1-40，例如 16 : 9、4 : 3。</small>
      </div>`}
    <div class="workspace-editor-image">
      <div class="workspace-cover-preview">
        <img alt="${signature ? '签名图标预览' : '背景图片预览'}" hidden>
        <span class="workspace-cover-veil" aria-hidden="true"${signature ? ' hidden' : ''}></span>
        <span class="workspace-cover-hint" aria-hidden="true"${signature ? ' hidden' : ''}>蒙版预览</span>
      </div>
      <label class="fld">${signature ? '签名图标' : '总览卡片背景'}<input type="file" accept="image/png,image/jpeg,image/webp"></label>
      ${signature ? '' : `<label class="fld workspace-mask-fld">卡片蒙版<output data-mask-out for="wk-mask"></output>
        <input type="range" id="wk-mask" name="mask" min="0" max="100" step="2">
        <small>数值越大，背景图越淡、字越清楚；0 为图片原样，100 为纯纸色。</small></label>
      <label class="fld workspace-text-color-fld">文字颜色
        <select name="text_color"><option value="auto">默认</option><option value="dark">黑色文字</option><option value="light">白色文字</option></select>
        <small>选择总览卡片文字颜色，适配不同背景图。</small></label>`}
      <button type="button" class="btn ghost" data-reset>${signature ? '移除图标' : '恢复默认背景'}</button>
    </div>
    <p class="sub" role="status"></p><button class="btn ok" type="submit">保存</button>
  </form>`;
  const form = dialog.querySelector('form');
  const preview = form.querySelector('img');
  const fileInput = form.querySelector('input[type=file]');
  const reset = form.querySelector('[data-reset]');
  const feedback = form.querySelector('[role=status]');
  const submit = form.querySelector('[type=submit]');
  const renderImage = value => {
    const src = workspaceImageSrc(value);
    if (src) preview.src = src;
    else preview.removeAttribute('src');
    preview.hidden = !src;
    reset.disabled = !src;
    const box = preview.parentElement;
    if (box) box.classList.toggle('is-empty', !src);
  };
  let imageChange;
  let selection = 0;
  renderImage(prefs[key]);
  const veil = form.querySelector('.workspace-cover-veil');
  const maskInput = form.elements.mask;
  const textColorSelect = form.elements.text_color;
  if (textColorSelect) textColorSelect.value = ['auto', 'dark', 'light'].includes(prefs.card_text_color) ? prefs.card_text_color : 'auto';
  const maskOut = form.querySelector('[data-mask-out]');
  const syncMask = () => {
    const value = Number(maskInput.value);
    if (maskOut) maskOut.textContent = value + '%';
    if (veil) veil.style.opacity = String(value / 100);
  };
  if (maskInput) {
    maskInput.value = String(heroMask(prefs));
    maskInput.addEventListener('input', syncMask);
    syncMask();
  }
  if (signature) {
    form.elements.nickname.value = currentName;
    form.elements.signature.value = prefs.signature || '';
  } else {
    const ratioSelect = form.elements.ratio;
    const ratioCustom = form.querySelector('[data-ratio-custom]');
    const syncRatio = () => { ratioCustom.hidden = ratioSelect.value !== 'custom'; };
    ratioSelect.onchange = syncRatio;
    syncRatio();
  }
  form.querySelector('[data-close]').onclick = () => dialog.close();
  dialog.addEventListener('close', () => { dialog.remove(); trigger.focus(); });
  fileInput.onchange = async () => {
    const file = fileInput.files[0];
    if (!file) return;
    const index = ++selection;
    submit.disabled = true;
    feedback.textContent = '正在处理图片…';
    try {
      const converted = await compressWorkspaceImage(file, key);
      if (index !== selection) return;
      imageChange = converted;
      renderImage(converted);
      feedback.textContent = '';
    } catch (error) {
      if (index === selection) feedback.textContent = error.message || '无法打开图片';
    } finally {
      if (index === selection) { fileInput.value = ''; submit.disabled = false; }
    }
  };
  reset.onclick = () => {
    selection++;
    imageChange = '';
    fileInput.value = '';
    feedback.textContent = '';
    submit.disabled = false;
    renderImage('');
  };
  form.onsubmit = async event => {
    event.preventDefault();
    if (submit.disabled || VIEWAS || ME !== account) return;
    const updates = signature ? { signature: form.elements.signature.value } : {};
    if (signature) {
      const name = form.elements.nickname.value.trim();
      if (!name || (name !== currentName && Array.from(name).length > 12)) {
        feedback.textContent = '请填写 1 至 12 个字符的昵称。';
        form.elements.nickname.focus();
        return;
      }
      if (name !== currentName) updates.name = name;
    }
    if (!signature) {
      const pick = form.elements.ratio.value;
      let nextRatio = pick;
      if (pick === 'custom') {
        const w = Math.round(Number(form.elements.rw.value));
        const h = Math.round(Number(form.elements.rh.value));
        if (!(w >= 1 && w <= 40 && h >= 1 && h <= 40)) {
          feedback.textContent = '自定义比例需填写 1 至 40 的整数宽和高。';
          form.elements.rw.focus();
          return;
        }
        nextRatio = `${w}:${h}`;
      }
      updates.card_ratio = nextRatio;
      updates.card_mask = Number(form.elements.mask.value);
      updates.card_text_color = textColorSelect.value;
    }
    if (imageChange !== undefined) updates[key] = imageChange;
    const controls = [...form.elements].filter(control => !control.disabled);
    controls.forEach(control => { control.disabled = true; });
    feedback.textContent = '正在保存…';
    const cancel = event => event.preventDefault();
    dialog.addEventListener('cancel', cancel);
    try {
      const result = await POST('/api/workspace', updates);
      if (!result.ok || !result.workspace) throw new Error('保存失败，请重试');
      if (ME !== account) { dialog.close(); return; }
      workspacePrefs = result.workspace;
      if (typeof result.name === 'string') account.name = result.name;
      syncUserChip();
      renderWorkspaceHero(hero, stats, workspacePrefs);
      dialog.close();
    } catch (error) {
      feedback.textContent = error.status === 409 ? '日期已变更，请关闭后重新打开再填写。' : error.message;
    } finally {
      dialog.removeEventListener('cancel', cancel);
      controls.forEach(control => { control.disabled = false; });
    }
  };
  document.body.append(dialog);
  dialog.showModal();
}

async function viewDashboard() {
  loading();
  const pendingView = app.firstElementChild;
  const dashboardHash = location.hash;
  await stSettle();
  const heatmapRequest = API(DASH_HEAT_API).catch(() => null);
  // 趋势卡单独成 Promise：不 await 进 Promise.all（它挂了不能把整页带进 fatal），
  // 用 .then(ok, err) 吞掉 rejection（视图被替换时提前 return，裸 promise 会成 unhandled rejection）。
  const trendRequest = API(TREND_API).then(data => ({ data }), error => ({ error }));
  const workspace = loadWorkspacePrefs();
  const [s, planD, enc, streak, acc] = await Promise.all([
    API('/api/stats'),
    API('/api/review/plan').catch(() => null),
    VIEWAS ? { items: [] } : API('/api/encourage').catch(() => ({ items: [] })),
    API('/api/streak').catch(() => null),
    API('/api/accuracy/summary').catch(() => null),
  ]);
  if (pendingView !== app.firstElementChild || dashboardHash !== location.hash) return;
  if (planD && planD.review_settings) REVIEW_PREFS = planD.review_settings;
  syncDueNav(s.due_review);
  const saved = VIEWAS ? null : loadSession();
  const due = s.due_review > 0;
  const resumeLabel = saved ? `继续${MODE_LABEL[saved.mode] || '练习'} · 第 ${saved.idx + 1}/${sessionCount(saved)} 题` : '';
  const dueMod = new Map((s.due_by_module || []).map(row => [row.m, row.n]));
  const mastery = s.mastery || {};
  const mkeys = ['学习中', '初记', '短期', '长期', '稳固'];
  const totalMastery = mkeys.reduce((a, k) => a + (mastery[k] || 0), 0);
  // 复习计划：未来逐日到期题数（服务端按 srs.due 统计）
  const PLAN_PACE = { tight: '紧凑 ×0.7', std: '标准 ×1.0', loose: '舒缓 ×1.6' };
  let planCard = '';
  if (planD) {
    const plan = planD.plan || {};
    const days = Array.from({ length: 31 }, (_, i) => dashboardLocalDay(i));
    const future = days.slice(1);
    const sum = dates => dates.reduce((count, day) => count + (plan[day] || 0), 0);
    const wk = sum(future.slice(0, 7));
    const mo = sum(future);
    const rest = Math.max(0, sum(Object.keys(plan)) - mo);
    const maxN = Math.max(1, ...future.map(day => plan[day] || 0));
    planCard = `<div class="folio-chart-total"><strong>${mo.toLocaleString()}<small>道</small></strong><span>前 7 天 ${wk.toLocaleString()} 道</span></div>
    <div class="folio-chart-plot${mo ? '' : ' is-empty'}">
      ${mo ? '' : '<span class="folio-chart-empty">未来 30 天暂无到期题</span>'}
      <div class="chart-wrap" role="img" aria-label="未来 30 天 ${mo} 道到期题，其中明天 ${plan[days[1]] || 0} 道，前 7 天 ${wk} 道">
        <div class="chart">${future.map((day, index) => {
          const count = plan[day] || 0;
          const height = count ? Math.max(3, count / maxN * 100) : 2;
          return `<span class="cbar${count ? ' has-value' : ''}${index < 7 ? ' is-near' : ''}" title="${day}：${count} 道"><i style="height:${height}%"></i></span>`;
        }).join('')}</div>
        <div class="chart-axis"><span>明天</span><span>第 10 天</span><span>第 20 天</span><span>第 30 天</span></div>
      </div>
    </div>
    <p class="plan-note">复习节奏 · ${PLAN_PACE[planD.pacing] || '标准 ×1.0'}${rest ? ` · 30 天后 ${rest} 道` : ''}</p>`;
  }
  const date = new Intl.DateTimeFormat('zh-CN', { month: 'long', day: 'numeric', weekday: 'long' }).format(new Date());
  const reviewSettings = planD?.review_settings || REVIEW_PREFS;
  const goal = streak?.goal || 0;
  // 「今日目标」只算新题：目标填 120 指的是新题 120 道，复习量单独由复习目标衡量。
  const newToday = Math.max(0, Number(s.new_today ?? s.studied_today) || 0);
  const reviewToday = Math.max(0, Number(s.review_today ?? planD?.completed_today) || 0);
  const progress = goal ? Math.min(100, Math.round(newToday / goal * 100)) : 0;
  const reviewGoal = Math.max(0, Number(reviewSettings.daily_limit) || 0);
  const reviewProgress = reviewGoal ? Math.min(100, Math.round(reviewToday / reviewGoal * 100)) : 0;
  app.innerHTML = `
    <div class="dash folio">
      <section class="folio-study${VIEWAS ? ' is-readonly' : ''}" aria-labelledby="dash-start-title">
        <img class="folio-custom-cover" alt="" hidden>
        <header class="folio-study-head">
          <p class="folio-study-date">${date}${VIEWAS ? ` · 正在查看 ${esc(VIEWAS_NAME || '对方')}` : ''}</p>
          <div class="folio-study-links">
            ${VIEWAS ? '' : (saved ? `<button type="button" class="folio-study-link folio-resume-link" id="folio-resume">${uiIcon('play')} ${esc(resumeLabel)}</button>` : '')}
            ${VIEWAS ? '' : `<button type="button" class="folio-study-link folio-personalize-link" id="folio-personalize" aria-label="时长与背景设置" title="时长与背景设置">${uiIcon('settings')}</button>`}
          </div>
        </header>
        <div class="folio-study-metrics">
          <div class="folio-study-main">
            <div class="folio-time-strip" title="今日答题、复习与看解析分别用的时间">${timeStripHtml(s)}</div>
            <div class="folio-study-goals">
              <div class="folio-goal-labels">
                <span>今日目标 <b>${goal ? `${newToday.toLocaleString()} / ${goal.toLocaleString()}` : `${newToday.toLocaleString()} 题`}</b></span>
                <span>复习目标 <b>${reviewGoal === 0 ? '未设置' : `${reviewToday} / ${reviewGoal}`}</b><small> · 待复习 ${s.due_review.toLocaleString()} 题</small></span>
              </div>
              <div class="folio-goal-bars">
                ${goal ? `<div class="folio-goal-bar" role="progressbar" aria-label="今日新题目标进度" aria-valuenow="${progress}" aria-valuetext="${newToday} / ${goal} 题"><i style="width:${progress}%"></i></div>` : '<span></span>'}
                ${reviewGoal ? `<div class="folio-goal-bar" role="progressbar" aria-label="复习目标进度" aria-valuenow="${reviewProgress}" aria-valuetext="${reviewToday} / ${reviewGoal} 题"><i style="width:${reviewProgress}%"></i></div>` : '<span></span>'}
              </div>
            </div>
          </div>
          <div class="folio-study-figures">
            <a class="folio-study-metric is-action" href="#/study?mode=new">
              <span>已学习</span>
              <strong>${newToday.toLocaleString()}<small> 题</small></strong>
              <em class="folio-metric-note">今日 · 累计 ${s.learned.toLocaleString()} 题</em>
            </a>
            <a class="folio-study-metric is-action" href="#/review">
              <span>待复习 · ${s.due_review.toLocaleString()} 题</span>
              <strong>${reviewToday.toLocaleString()}<small> 题</small></strong>
              <em class="folio-metric-note">今日复习 · 累计 ${(s.review_total || 0).toLocaleString()} 次</em>
            </a>
          </div>
        </div>
        <div class="folio-hero-acc" id="folio-accuracy">${heroAccuracyHtml(acc)}</div>
      </section>
      <div class="folio-workgrid">
        <section class="folio-widget folio-heat" aria-labelledby="folio-heat-title">
          <div class="folio-panel-head"><h2 id="folio-heat-title">练习热力图</h2><span>近 180 天${streak?.current ? ` · 连练 ${streak.current} 天` : ''}</span></div>
          <div class="folio-heat-body" aria-busy="true"><p class="folio-chart-message">正在加载练习热力图…</p></div>
        </section>
        <section class="folio-widget dash-plan" aria-labelledby="folio-plan-title">
          <div class="folio-panel-head"><h2 id="folio-plan-title">复习计划</h2><span>未来 30 天</span></div>
          ${planCard || '<p class="folio-chart-message">暂时无法加载复习计划。</p>'}
        </section>
        <section class="folio-widget dash-mastery" aria-labelledby="folio-mastery-title">
          <div class="folio-panel-head"><h2 id="folio-mastery-title">掌握度</h2><span>${totalMastery.toLocaleString()} 道</span></div>
          <div class="mstack" aria-hidden="true">${mkeys.map((name, i) => mastery[name] ? `<span class="mseg s${i + 1}" style="flex-grow:${mastery[name]}"></span>` : '').join('')}</div>
          <ul class="dash-legend">${mkeys.map((name, i) => `<li><i class="mseg s${i + 1}" aria-hidden="true"></i>${name}<strong>${(mastery[name] || 0).toLocaleString()}</strong></li>`).join('')}</ul>
        </section>
        <section class="folio-widget folio-modules" aria-labelledby="folio-modules-title">
          <div class="folio-panel-head"><h2 id="folio-modules-title">模块进度</h2><span>${s.learned.toLocaleString()} 道已纳入复习</span></div>
          <div class="dash-modules">
            ${(s.by_module || []).map(m => {
              const percent = m.total ? Math.round(m.learned / m.total * 100) : 0;
              // 三行结构：模块名一行，数量与待复习一行左右分离，进度条单独一行
              return `<div class="dash-module">
                <strong class="dash-module-name">${esc(m.m)}</strong>
                <div class="dash-module-meta"><span>${m.learned.toLocaleString()} / ${m.total.toLocaleString()}</span><small>待复习 ${dueMod.get(m.m) || 0} 道</small></div>
                <div class="dash-track" role="progressbar" aria-label="${esc(m.m)}学习进度" aria-valuenow="${percent}"><i style="width:${percent}%"></i></div>
              </div>`;
            }).join('') || '<p class="folio-chart-message">暂无模块进度。</p>'}
          </div>
        </section>
        <section class="folio-widget folio-totals" aria-labelledby="folio-totals-title">
          <div class="folio-panel-head"><h2 id="folio-totals-title">累计学习</h2></div>
          <div class="folio-totals-time">
            <div><span>累计时长</span><strong>${durHtml(s.total_ms)}</strong></div>
            ${tpLine(s.total_parts, s.total_ms)}
          </div>
          <div class="dash-library-metrics">
            <div><span>已纳入复习</span><strong>${s.learned.toLocaleString()}</strong></div>
            <a href="#/bank"><span>未学新题 ${uiIcon('arrow')}</span><strong>${s.new.toLocaleString()}</strong></a>
            <a href="#/wrongbook"><span>错题 ${uiIcon('arrow')}</span><strong>${s.wrong.toLocaleString()}</strong></a>
            <a href="#/favorites"><span>收藏 ${uiIcon('arrow')}</span><strong>${s.fav.toLocaleString()}</strong></a>
          </div>
        </section>
        <section class="folio-widget folio-trend tr-card" id="folio-trend" aria-labelledby="folio-trend-title">
          <div class="tr-head">
            <div class="tr-head-l">
              <h2 id="folio-trend-title">各模块正确率趋势</h2>
              <p class="tr-sub">首答口径 · 点击左侧模块切换查看</p>
            </div>
            <div class="tr-tools">
              <div class="seg seg-sm" role="group" aria-label="统计时间范围" id="viz-range">
                <button type="button" class="seg-btn on" aria-pressed="true" data-range="all">全部</button>
                <button type="button" class="seg-btn" aria-pressed="false" data-range="month">本月</button>
                <button type="button" class="seg-btn" aria-pressed="false" data-range="custom">自定义</button>
              </div>
              <div class="seg seg-sm" role="group" aria-label="分组粒度（时间或按题）" id="viz-gran">
                <button type="button" class="seg-btn on" aria-pressed="true" data-gran="1">按日</button>
                <button type="button" class="seg-btn" aria-pressed="false" data-gran="3">3 天</button>
                <button type="button" class="seg-btn" aria-pressed="false" data-gran="7">7 天</button>
                <button type="button" class="seg-btn" aria-pressed="false" data-gran="q">按题</button>
                <button type="button" class="seg-btn" aria-pressed="false" data-gran="custom">自定义</button>
              </div>
            </div>
          </div>
          <div class="tr-options">
            <div class="tr-opt" id="viz-range-custom" hidden>
              <label>从 <input type="date" id="viz-from" aria-label="自定义起始日期"></label>
              <label>到 <input type="date" id="viz-to" aria-label="自定义结束日期"></label>
            </div>
            <div class="tr-opt" id="viz-gran-custom" hidden>
              <label>每 <input type="number" id="viz-gran-n" min="2" max="31" step="1" inputmode="numeric" aria-label="每几天合并为一期"> 天合并</label>
              <span class="tr-opt-hint">2–31 天</span>
            </div>
            <div class="tr-opt" id="viz-q-opts" hidden>
              <div class="seg seg-sm" role="group" aria-label="每几题一组" id="viz-q-presets">
                <button type="button" class="seg-btn" aria-pressed="false" data-q="10">10 题</button>
                <button type="button" class="seg-btn" aria-pressed="false" data-q="15">15 题</button>
                <button type="button" class="seg-btn" aria-pressed="false" data-q="20">20 题</button>
                <button type="button" class="seg-btn" aria-pressed="false" data-q="30">30 题</button>
              </div>
              <label>自定义 每 <input type="number" id="viz-q-n" min="5" max="100" step="1" inputmode="numeric" aria-label="每几题一组"> 题一组</label>
              <span class="tr-opt-hint">5–100 题</span>
            </div>
            <span class="tr-range" id="viz-range-text"></span>
          </div>
          <div class="tr-body">
            <div class="tr-list" id="viz-list" role="listbox" aria-label="模块正确率排行"></div>
            <div class="tr-detail">
              <div class="tr-top" id="viz-top"></div>
              <div class="tr-chart" id="viz-plot" aria-busy="true">
                <div class="tr-canvas"></div>
                <p class="tr-empty is-loading">正在统计各模块正确率…</p>
                <div class="tr-tip" aria-hidden="true" hidden></div>
              </div>
            </div>
          </div>
          <div class="tr-foot">
            <span class="k"><i class="dash"></i>虚线为所选时间范围平均正确率 · 圆点为当期正确率，圆点越大当期题量越多</span>
            <span class="k" id="viz-foot"></span>
          </div>
          <p class="sr-only" id="viz-trend-live" role="status" aria-live="polite"></p>
          <div class="sr-only" id="viz-trend-table"></div>
        </section>
      </div>
      ${encHtml(enc.items)}
      <section class="folio-widget folio-weak" aria-labelledby="folio-weak-title">
        <div class="folio-panel-head"><h2 id="folio-weak-title">薄弱考点</h2></div>
        <div class="folio-weak-list" aria-live="polite"></div>
      </section>
    </div>`;
  const hero = app.querySelector('.folio-study');
  hero._kgAcc = acc;
  workspace.then(prefs => {
    if (hero.isConnected && !VIEWAS) renderWorkspaceHero(hero, s, prefs);
  });
  const personalize = hero.querySelector('#folio-personalize');
  if (personalize) personalize.onclick = () => openWorkspaceEditor('overview', personalize, hero, s);
  const resume = app.querySelector('#folio-resume');
  if (resume) resume.onclick = () => loadSession() ? resumeSession() : nav();
  bindDashboardHeatmap(app.querySelector('.folio-heat-body'), heatmapRequest);
  bindTrendCard(app.querySelector('#folio-trend'), trendRequest);
  hubLoad(app.querySelector('.folio-weak-list'), () => API('/api/weak'), weak =>
    (weak.rows || []).slice(0, 12).map(r => `<a class="folio-weak-item" href="#/browse?kadian=${encodeURIComponent(r.kd)}">
      <div><b>${esc((r.kd || '').split('/').pop())}</b><small>${esc(r.m)} · 做过 ${r.seen} · 对 ${r.c || 0} · 错 ${r.w || 0} · 遗忘 ${r.lp || 0}</small></div>
      <strong aria-label="正确率 ${r.acc}%">${r.acc}%</strong>
    </a>`).join('') || '<p class="folio-chart-message">暂无薄弱考点。</p>');
}

/* ---------- review setup ---------- */
const REVIEW_MINUTES = [5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55, 60];
function viewReviewSetup() {
  const minsOpts = REVIEW_MINUTES.map(m => `<option value="${m}"${m === 10 ? ' selected' : ''}>${m} 分钟</option>`).join('');
  app.innerHTML = `<div class="folio workspace study-work">
    ${workspaceHead('开始复习', '按每日复习目标持续处理到期题，达标后仍可继续。', '#/', '总览')}
    <section class="card review-start-card">
      <h2>复习范围</h2>
      <p class="sub">勾选范围（可多选，不勾选即全部）；资料分析按材料 5 题一组复习。范围同时作用于到期复习与错题复习。</p>
      <div class="seg seg-sm review-scope-mode" role="group" aria-label="选择范围方式" id="review-scope-mode">
        <button type="button" class="seg-btn on" data-scope-mode="module" aria-pressed="true">按模块</button>
        <button type="button" class="seg-btn" data-scope-mode="category" aria-pressed="false">按大类</button>
      </div>
      <div class="scope-checks" id="review-scope-modules" role="group" aria-label="勾选复习模块">
        <label class="scope-check scope-check-all"><input type="checkbox" data-scope-all="1" checked><span>全部模块</span></label>
        ${(BOOT.modules || []).map(m => `<label class="scope-check"><input type="checkbox" value="${esc(m.module)}"><span>${esc(m.module)}</span><em>${m.n}</em></label>`).join('')}
      </div>
      <div class="scope-checks" id="review-scope-categories" role="group" aria-label="勾选复习大类" hidden>
        <label class="scope-check scope-check-all"><input type="checkbox" data-scope-all="1" checked><span>全部大类</span></label>
        ${(BOOT.categories || []).map(c => `<label class="scope-check"><input type="checkbox" value="${esc(c.category)}"><span>${esc(c.category)}<small>${esc(c.module)}</small></span><em>${c.n}</em></label>`).join('')}
      </div>
      <p class="sub review-scope-note" id="review-scope-note">当前范围：全部模块</p>
    </section>
    <section class="card review-start-card">
      <h2>复习方式</h2>
      <p class="sub">完整复习会持续加载今天到期的题，直到全部处理完。按时长复习会在时间结束时停止（5 分钟起、最长 60 分钟）；按今日目标复习会处理每日目标尚未完成的题量。两种方式结束时，未处理的到期题仍保留在复习计划中。</p>
      <div class="review-start-actions">
        <button class="btn ok" id="review-full-start">完整复习到期题 ${uiIcon('arrow')}</button>
        <label class="fld review-duration-field">按时长复习
          <select id="review-duration">${minsOpts}</select>
        </label>
        <button class="btn" id="review-timed-start">开始计时复习 ${uiIcon('arrow')}</button>
        <button class="btn" id="review-target-start">按今日目标复习 ${uiIcon('arrow')}</button>
      </div>
      <p class="sub" id="review-plan-note">每日复习目标与四档间隔可在设置页调整。</p>
      <p class="sub">「按今日目标」仅处理每日目标尚未完成的数量；如今日已达标，请选完整复习继续处理。</p>
    </section>
    <section class="card review-start-card">
      <h2>错题复习</h2>
      <p class="sub">把<strong>所有做错过的题</strong>（含已掌握的题）当作复习池重新过一遍，一次 15 题，做完即止。结果同样记入今日复习与复习间隔：做对拉长间隔，做错缩短间隔，没做则间隔不变。</p>
      <div class="review-start-actions">
        <button class="btn" id="review-wrong-start">错题复习（15 题一组）${uiIcon('arrow')}</button>
      </div>
      <p class="sub" id="review-wrong-note">可先在上方勾选范围，再开始。</p>
    </section>
  </div>`;
  /* 复习范围：按模块 / 按大类两种方式，各自多选勾选（空 = 全部） */
  const scopeState = { mode: 'module', module: new Set(), category: new Set() };
  const scopeSet = () => scopeState[scopeState.mode];
  const scopeLabel = () => {
    const arr = [...scopeSet()];
    return arr.length ? arr.join('、') : (scopeState.mode === 'module' ? '全部模块' : '全部大类');
  };
  const scopeParams = () => scopeState.mode === 'module'
    ? { module: [...scopeState.module].join(','), category: '' }
    : { module: '', category: [...scopeState.category].join(',') };
  const scopeBox = () => document.getElementById(scopeState.mode === 'module' ? 'review-scope-modules' : 'review-scope-categories');
  const syncScope = () => {
    document.querySelectorAll('#review-scope-mode .seg-btn').forEach(b => {
      const on = b.dataset.scopeMode === scopeState.mode;
      b.classList.toggle('on', on); b.setAttribute('aria-pressed', String(on));
    });
    const bm = document.getElementById('review-scope-modules'), bc = document.getElementById('review-scope-categories');
    if (bm) bm.hidden = scopeState.mode !== 'module';
    if (bc) bc.hidden = scopeState.mode !== 'category';
    const box = scopeBox();
    if (box) box.querySelectorAll('input[type=checkbox]').forEach(inp => {
      if (inp.dataset.scopeAll) inp.checked = scopeSet().size === 0;
      else inp.checked = scopeSet().has(inp.value);
    });
    const note = document.getElementById('review-scope-note');
    if (note) note.textContent = '当前范围：' + scopeLabel();
  };
  [['module', 'review-scope-modules'], ['category', 'review-scope-categories']].forEach(([mode, id]) => {
    const box = document.getElementById(id); if (!box) return;
    box.addEventListener('change', e => {
      const inp = e.target.closest('input[type=checkbox]'); if (!inp) return;
      const set = scopeState[mode];
      if (inp.dataset.scopeAll) { if (inp.checked) set.clear(); }
      else if (inp.checked) set.add(inp.value);
      else set.delete(inp.value);
      syncScope(); refreshPlan();
    });
  });
  document.querySelectorAll('#review-scope-mode .seg-btn').forEach(b => b.onclick = () => {
    scopeState.mode = b.dataset.scopeMode; syncScope(); refreshPlan();
  });
  syncScope();
  const begin = options => startSession(Object.assign({ mode: 'review', size: 500 }, scopeParams(), options || {}));
  document.getElementById('review-full-start').onclick = () => begin();
  document.getElementById('review-timed-start').onclick = () => {
    const raw = Math.round(+document.getElementById('review-duration').value || 10);
    const mins = Math.min(60, Math.max(5, raw));
    begin({ reviewMinutes: mins });
  };
  document.getElementById('review-target-start').onclick = async () => {
    try {
      const plan = await API('/api/review/plan');
      REVIEW_PREFS = plan.review_settings || REVIEW_PREFS;
      const dailyTarget = Math.max(0, Number(REVIEW_PREFS.daily_limit) || 0);
      const completed = Math.max(0, Number(plan.completed_today) || 0);
      const target = Math.max(0, dailyTarget - completed);
      if (!dailyTarget) { toast('每日复习目标为 0，请先到设置页调整目标'); return; }
      if (!target) { toast('今日复习目标已完成；可选择完整复习继续处理到期题'); return; }
      begin({ reviewTarget: target });
    } catch (error) { toast('读取每日复习目标失败：' + (error.message || error)); }
  };
  // 错题复习：所有做错过的题（含已掌握）当复习池，15 题一组，做完即止。
  //   组 mode 由 startSession/ensureGid 落 'review'，因此今日复习完成数、复习进度、学习时长一律按复习统计。
  document.getElementById('review-wrong-start').onclick = async () => {
    const btn = document.getElementById('review-wrong-start');
    if (btn.dataset.busy) return;
    btn.dataset.busy = '1';
    btn.disabled = true;
    try {
      await startSession(Object.assign({
        mode: 'wrongreview',
        size: 15,
        title: '错题复习',
      }, scopeParams()));
    } finally {
      btn.dataset.busy = '';
      btn.disabled = false;
    }
  };
  // 读复习计划：带上当前范围，今日待复习与错题池都按范围统计。范围一变就重读。
  const refreshPlan = () => {
    const qs = new URLSearchParams();
    const sp = scopeParams();
    if (sp.module) qs.set('module', sp.module);
    if (sp.category) qs.set('category', sp.category);
    const suffix = qs.toString() ? '?' + qs : '';
    API('/api/review/plan' + suffix).then(plan => {
      reviewPrefsFromPlan(plan);
      const note = document.getElementById('review-plan-note');
      if (note) note.textContent = `当前范围今日待复习 ${Number(plan.today || 0).toLocaleString()} 题 · 今日目标 ${Number(plan.completed_today || 0).toLocaleString()} / ${Number((plan.review_settings || REVIEW_PREFS).daily_limit).toLocaleString()} 题（达标后仍可继续）`;
      const wrongNote = document.getElementById('review-wrong-note');
      if (wrongNote) {
        const pool = Number(plan.wrong_pool || 0);
        wrongNote.textContent = `当前范围：${scopeLabel()} · 错题池 ${pool.toLocaleString()} 题${pool ? '（每组抽 15 题，资料分析按材料 5 题整组带出）' : '，该范围内暂无做错过的题'}`;
      }
    }).catch(() => {});
  };
  refreshPlan();
}
/* 复习设置从 /api/review/plan 回填（错题池数量同时回填） */
function reviewPrefsFromPlan(plan) {
  const settings = plan.review_settings || REVIEW_PREFS;
  REVIEW_PREFS = settings;
  return settings;
}

/* ---------- study setup ---------- */
function viewStudy() {
  const q = new URLSearchParams(location.hash.split('?')[1] || '');
  const practiceMode = q.get('mode') === 'new' ? 'new' : 'mix';
  const msel = q.get('module') || '';
  const csel = q.get('category') || '';
  const ksel = q.get('kadian') || '';
  const banksel = q.get('bank') || '';
  const bankInfo = (BOOT.qbanks || []).find(b => b.id === banksel);
  const moduleLabel = msel ? (BOOT.modules.find(m=>m.module===msel)?.module || msel) : '全部';
  const categoryLabel = csel || '全部大类';
  app.innerHTML = `
  <div class="folio workspace study-work">
  ${workspaceHead(practiceMode === 'new' ? '练习新题' : '开始练习', practiceMode === 'new' ? '本组只抽取未学的新题。' : '按模块、大类或考点选题。', practiceMode === 'new' ? '#/' : '#/learn', practiceMode === 'new' ? '总览' : '学习')}
  ${ksel ? `<div class="askmodel" style="margin-bottom:14px">锁定考点：<b>${esc(ksel.split('/').pop())}</b> · <a class="linkback" href="${practiceMode === 'new' ? '#/study?mode=new' : '#/study'}">清除筛选</a></div>` : ''}
  ${banksel ? `<div class="askmodel" style="margin-bottom:14px">题库范围：<b>${esc(bankInfo ? bankInfo.name : banksel)}</b> · <a class="linkback" href="#/study?mode=new">改回全部题库</a></div>` : ''}
  <div class="study-work-grid">
  <section class="card study-config">
    <h2>练习设置</h2>
    <div class="filters">
      ${practiceMode === 'new' ? `<label class="fld">题库范围<select id="s-bank">
        <option value="">全部题库</option>
        ${(BOOT.qbanks || []).map(b => `<option value="${esc(b.id)}" ${b.id === banksel ? 'selected' : ''}>${esc(b.name)}（${b.total}）</option>`).join('')}
      </select></label>` : ''}
      <div class="fld">模块<div class="study-picker" id="module-picker">
        <button class="study-picker-trigger" type="button" aria-expanded="false">${esc(moduleLabel)} <span>▾</span></button>
        <div class="study-picker-menu" role="listbox"><button type="button" class="study-picker-option ${!msel?'selected':''}" data-value="">全部</button>${BOOT.modules.map(m=>`<button type="button" class="study-picker-option ${m.module===msel?'selected':''}" data-value="${esc(m.module)}">${esc(m.module)} (${m.n})</button>`).join('')}</div>
      </div></div>
      <div class="fld">大类<div class="study-picker" id="category-picker">
        <button class="study-picker-trigger" type="button" aria-expanded="false">${esc(categoryLabel)} <span>▾</span></button>
        <div class="study-picker-menu" role="listbox"></div>
      </div></div>
      <label class="fld">考点关键字<input id="s-kd" placeholder="如 增长率 / 图形推理" size="18" value="${esc(ksel)}"></label>
    </div>
    <div class="fld" style="margin-bottom:14px">答题模式
      <div class="seg" id="s-amode" role="radiogroup" aria-label="答题模式">
        <button type="button" class="seg-btn ${getAnswerMode() === 'instant' ? 'on' : ''}" data-m="instant" role="radio" aria-checked="${getAnswerMode() === 'instant'}">边答边对</button>
        <button type="button" class="seg-btn ${getAnswerMode() === 'deferred' ? 'on' : ''}" data-m="deferred" role="radio" aria-checked="${getAnswerMode() === 'deferred'}">先答后对</button>
      </div>
      <span class="sub" id="s-amode-tip" style="margin:4px 0 0">${ANSWER_MODE_TIP[getAnswerMode()]}</span>
    </div>
    <div class="fld" style="margin-bottom:14px">本次做题数
      <div class="row" style="align-items:center;gap:10px">
        <input id="s-size" type="number" min="1" max="200" value="${loadSessionSize()}" style="width:110px">
        <span class="sub" style="margin:0">题 · 每组抽题数量，与「每日目标」分开设置；资料分析按同一材料 5 题一组（题量自动取 5 的倍数）</span>
      </div>
    </div>
    <div class="study-start"><button class="btn big ok" id="s-go">开始练习 ${uiIcon('arrow')}</button></div>
  </section>
  <section class="card study-limit">
    <div class="study-limit-head"><h2>单题限时</h2>
      <label class="switch"><input type="checkbox" id="s-limit" aria-label="开启单题限时" ${LIMIT_ON ? 'checked' : ''}><span class="slider"></span></label>
    </div>
    <p class="sub">开启后每题倒计时，超时按答错记录。</p>
    <div id="s-limit-box" style="${LIMIT_ON ? '' : 'display:none'}">
      <div class="grid g3">
        ${Object.entries(loadLimits()).map(([m, sec]) => `<label class="fld">${esc(m)}<input type="number" min="5" max="600" value="${sec}" data-mod="${esc(m)}" class="s-lim"></label>`).join('')}
      </div>
      <p class="sub" style="margin:10px 0 0">每题用时，单位为秒。</p>
    </div>
  </section>
  </div></div>`;
  let selectedModule = msel, selectedCategory = csel;
  const renderCategoryPicker = () => {
    const picker=document.getElementById('category-picker');
    const menu=picker.querySelector('.study-picker-menu');
    const options=catsFor(selectedModule);
    menu.innerHTML='<button type="button" class="study-picker-option '+(!selectedCategory?'selected':'')+'" data-value="">全部大类</button>'+options.map(x=>`<button type="button" class="study-picker-option ${x.category===selectedCategory?'selected':''}" data-value="${esc(x.category)}">${esc(x.category)} (${x.n})</button>`).join('');
    picker.querySelector('.study-picker-trigger').innerHTML=`${esc(selectedCategory||'全部大类')} <span>▾</span>`;
    menu.querySelectorAll('.study-picker-option').forEach(b=>b.onclick=()=>{selectedCategory=b.dataset.value;renderCategoryPicker();picker.classList.remove('open');picker.querySelector('.study-picker-trigger').setAttribute('aria-expanded','false');});
  };
  const catsFor = module => BOOT.categories.filter(x=>!module||x.module===module);
  const modulePicker=document.getElementById('module-picker');
  modulePicker.querySelectorAll('.study-picker-option').forEach(b=>b.onclick=()=>{
    selectedModule=b.dataset.value;selectedCategory='';
    modulePicker.querySelector('.study-picker-trigger').innerHTML=`${esc(selectedModule||'全部')} <span>▾</span>`;
    modulePicker.classList.remove('open');modulePicker.querySelector('.study-picker-trigger').setAttribute('aria-expanded','false');
    renderCategoryPicker();
  });
  renderCategoryPicker();
  document.querySelectorAll('.study-picker').forEach(picker=>{
    const trigger=picker.querySelector('.study-picker-trigger');
    trigger.onclick=()=>{const open=!picker.classList.contains('open');document.querySelectorAll('.study-picker.open').forEach(x=>{x.classList.remove('open');x.querySelector('.study-picker-trigger').setAttribute('aria-expanded','false');});picker.classList.toggle('open',open);trigger.setAttribute('aria-expanded',String(open));};
  });
  document.querySelectorAll('.study-picker-trigger').forEach(btn=>btn.onkeydown=e=>{if(e.key==='Escape'){const p=btn.closest('.study-picker');p.classList.remove('open');btn.setAttribute('aria-expanded','false');btn.focus();}});
  if (!window.__kgPickerOutside) {
    window.__kgPickerOutside = true;
    document.addEventListener('click', e => {
      if (e.target.closest('.study-picker')) return;
      document.querySelectorAll('.study-picker.open').forEach(x => { x.classList.remove('open'); x.querySelector('.study-picker-trigger').setAttribute('aria-expanded','false'); });
    });
  }
  document.querySelectorAll('#s-amode .seg-btn').forEach(b => b.onclick = () => {
    setAnswerMode(b.dataset.m);
    document.querySelectorAll('#s-amode .seg-btn').forEach(x => { const on = x === b; x.classList.toggle('on', on); x.setAttribute('aria-checked', String(on)); });
    const tip = document.getElementById('s-amode-tip'); if (tip) tip.textContent = ANSWER_MODE_TIP[getAnswerMode()];
  });
  const sLimit = document.getElementById('s-limit');
  if (sLimit) sLimit.onchange = () => {
    const box = document.getElementById('s-limit-box');
    if (box) box.style.display = sLimit.checked ? '' : 'none';
  };
  document.getElementById('s-go').onclick = () => {
    if (practiceMode === 'new' && loadSession() && !confirm('开始新一组后，将替换当前可续做的进度。继续吗？')) return;
    const on = sLimit ? sLimit.checked : false;
    const limits = {};
    document.querySelectorAll('.s-lim').forEach(i => { limits[i.dataset.mod] = Math.max(5, +i.value || 30); });
    saveLimits(limits); LIMIT_ON = on;
    try { localStorage.setItem('kg_limit_on', on ? '1' : '0'); } catch (e) { }
    const sizeEl = document.getElementById('s-size');
    const bankSel = practiceMode === 'new' ? (document.getElementById('s-bank')?.value || '') : '';
    let size = Math.max(1, Math.round(+((sizeEl ? sizeEl.value : '') || loadSessionSize())));
    const zlfxScope = (selectedModule || '').indexOf('资料分析') >= 0 || bankSel === 'sihai-zlfx-600-2026';
    if (zlfxScope) size = Math.max(5, Math.ceil(size / 5) * 5);   // 资料分析整组 5 题抽取
    size = saveSessionSize(size);
    if (sizeEl) sizeEl.value = size;
    startSession({
      mode: practiceMode, module: selectedModule, category: selectedCategory,
      bank: bankSel,
      kadian: document.getElementById('s-kd').value.trim(),
      limitOn: on, limits, answerMode: getAnswerMode(), size,
    });
  };
}

/* ---------- 今日回溯：一组 = 一次 startSession ----------
   建组只写「组 + 题目骨架」，作答状态在每题对答案时补写。
   先答后对的选择一直是本地暂存，直到交卷判分才写入，所以回溯里存的正是「对答案那一刻」的状态。 */
function practiceScope(cfg) {
  cfg = cfg || {};
  // 模拟考试的范围就是卷子本身：整卷记卷名，混合记模式 + 卷别
  if (cfg.mode === 'exam') return cfg.paper ? ('整卷 · ' + String(cfg.paper).slice(0, 60)) : (cfg.title || '混合模拟');
  const parts = [];
  if (cfg.kadian) parts.push(String(cfg.kadian).split('/').pop());
  else {
    // 复习范围支持多选：逗号分隔的模块 / 大类在回溯里用顿号展示
    if (cfg.module) parts.push(String(cfg.module).split(',').filter(Boolean).join('、'));
    if (cfg.category) parts.push(String(cfg.category).split(',').filter(Boolean).join('、'));
  }
  if (cfg.ref) parts.push('材料组题');
  if (cfg.bank) parts.push((BOOT.qbanks || []).find(b => b.id === cfg.bank)?.name || cfg.bank);
  return parts.join(' / ') || '全部模块';
}
function ensureGid(S) {
  if (!S) return Promise.resolve('');
  if (S.gid) return Promise.resolve(S.gid);
  if (S.gidPending) return S.gidPending;
  S.gidPending = (async () => {
    try {
      const r = await POST('/api/practice/start', {
        // 错题复习也是一次「复习作答」：组 mode 统一记 review，
        // 这样今日复习完成数 / 复习进度 / 学习时长（review_ms）/ 正确率 / 孤儿清理全部自动命中，不用改统计口径。
        mode: S.mode === 'wrongreview' ? 'review' : (S.mode === 'exam' ? 'exam' : S.mode),
        answer_mode: isDeferred(S) ? 'deferred' : 'instant',
        title: (S.cfg && S.cfg.title) || PRACTICE_TITLE[S.mode] || MODE_LABEL[S.mode] || '练习',
        scope: practiceScope(S.cfg),
        qids: (S.queue || []).map(c => c.qid).filter(Boolean),
      });
      if (r && r.gid) { S.gid = r.gid; try { saveSession(); } catch (e) { } }
      return S.gid || '';
    } catch (e) {
      S.gidPending = null;          // 网络问题：下次对答案时再试
      return '';
    }
  })();
  return S.gidPending;
}
function markPractice(S, items, opt) {
  if (!S || !items || !items.length) return Promise.resolve();
  return ensureGid(S).then(gid => {
    if (!gid) return;
    return POST('/api/practice/mark', Object.assign({ gid, items }, opt || {}));
  }).catch(() => { });
}
function endPractice(S) {
  if (!S || !S.gid) return Promise.resolve();
  return POST('/api/practice/end', { gid: S.gid, total_ms: Math.round(allElapsed(S) || 0) }).catch(() => { });
}

/* ---------- session ---------- */
// 仅这些模式需要「别抽刚做过的题」；其余（错题重练/复习到期/收藏/材料）必须允许重复
const EXCL_MODES = new Set(['new', 'study', 'mix']);
// 空池兜底：今天已经复习/做错过的题，愿意的话可以立刻再过一遍（不做就等记忆曲线）
const TODAY_REDO = {
  review: ['today_review', '↻ 再复习今天做过的题'],
  wrong: ['today_wrong', '↻ 再练今天答错的题'],
  wrongredo: ['today_wrong', '↻ 再练今天答错的题'],
  // 错题复习（15 题一组）没抽到题时，给个「今天答错的题」的下手处
  wrongreview: ['today_wrong', '↻ 再练今天答错的题'],
};
async function startSession(cfg) {
  // 全站唯一的答题入口：代看时在这里一刀切住，错题本「只练错题」、收藏「只练收藏」、
  // 今日回溯「重做本组」、考点导航、材料组题都不会漏。
  if (VIEWAS) { toast('查看视角下不能答题，请先退出查看'); return; }
  loading('拉取题目…');
  const p = new URLSearchParams();
  p.set('mode', cfg.mode); p.set('size', String(cfg.size || (cfg.mode === 'review' ? 500 : loadSessionSize())));
  if (cfg.mode === 'review') p.set('timed', cfg.reviewMinutes ? '1' : '0');
  // 「已做过的题」这个缓存只用来避免新题重复；错题重练 / 复习到期 / 收藏练习本来就是「再做一遍」，
  // 带上它会把刚练过的题全部排除掉，表现为「今天做过的错题/复习一题都抽不到」。
  // 且只发最近 500 个（服务端上限也是 500）：本地缓存最多 800 条，全塞进 query string 会让请求行
  // 越过网关 8KB 上限，练习新题直接失败（页面上只看到「网络连接失败」）。
  if (EXCL_MODES.has(cfg.mode)) p.set('exclude', loadSeen().slice(-500).join(','));
  if (cfg.module) p.set('module', cfg.module);
  if (cfg.category) p.set('category', cfg.category);
  if (cfg.kadian) p.set('kadian', cfg.kadian);
  if (cfg.year) p.set('year', cfg.year);
  if (cfg.bank) p.set('bank', cfg.bank);
  if (cfg.ref) p.set('ref', cfg.ref);
  if (cfg.ids && cfg.ids.length) p.set('ids', cfg.ids.slice(0, 200).join(','));   // 服务端同样只取 200
  // 模拟考试：卷子由服务端组（整卷 / 按国考省考规则混合），题量不受 size 限制
  if (cfg.mode === 'exam') {
    p.delete('size');
    p.set('exam', cfg.examType || 'guokao');
    if (cfg.variant) p.set('variant', cfg.variant);
    if (cfg.paper) p.set('paper', cfg.paper);
  }
  let res;
  try { res = await API('/api/next?' + p); }
  catch (e) {
    // 弱网瞬断、或请求行仍被网关掐断（414）时，去掉去重列表再试一次：
    // 最坏结果只是这组可能抽到做过的题，比整页「出错了」好得多。
    let retried = null;
    if (p.has('exclude')) {
      p.delete('exclude');
      try { retried = await API('/api/next?' + p); } catch (e2) { retried = null; }
    }
    if (!retried) return fatal(e);
    res = retried;
  }
  if (res.review_settings) REVIEW_PREFS = res.review_settings;
  if (!res.cards.length) {
    const emptyMsg = {
      review: ['没有到期需要复习的题目', '今天到期的题都已经处理完了，明天再来的题会按记忆曲线排好。可以先练新题。'],
      wrong: ['错题本里没有待重练的题', '答错或自评「忘记/困难」的题会回到待重练；也可以把今天答错的再练一遍。'],
      wrongredo: ['错题本里没有待重练的题', '答错或自评「忘记/困难」的题会回到待重练；都掌握了的题不再重复。'],
      wrongreview: ['这个范围里还没有做错过的题', '做错、跳过或自评「忘记/困难」的题都会进入错题复习；换个模块或先练新题吧。'],
      fav: ['还没有收藏任何题目', '练习时在答案页点「⭐ 收藏」即可加入。'],
      material: ['这组材料没有更多题目了', '回到材料组题页选别的材料。'],
      exam: ['这份卷子暂时没有可用的题', '换一份试卷，或改做「混合模拟」。'],
    }[cfg.mode] || ['这个范围的题都学过啦', '换个模块/大类试试。'];
    app.innerHTML = `<div class="empty"><div class="big">🎉</div>
      <h2>${emptyMsg[0]}</h2><p>${emptyMsg[1]}</p>
      <div class="row">
        ${TODAY_REDO[cfg.mode] ? `<button class="btn ok" id="redo-today" data-kind="${TODAY_REDO[cfg.mode][0]}">${TODAY_REDO[cfg.mode][1]}</button>` : ''}
        <a class="btn ${TODAY_REDO[cfg.mode] ? 'ghost' : ''}" href="#/study?mode=new">先练新题</a>
        <a class="btn ghost" href="#/">返回总览</a>
      </div>
      <p class="sub" id="redo-today-tip" style="margin:14px 0 0"></p></div>`;
    const rt = document.getElementById('redo-today');
    if (rt) rt.onclick = async () => {
      rt.disabled = true;
      try {
        const sq = await API('/api/idseq?only=' + rt.dataset.kind);
        const ids = sq.ids || [];
        if (!ids.length) { document.getElementById('redo-today-tip').textContent = '今天还没有这类记录。'; rt.disabled = false; return; }
        startSession({ mode: 'ids', ids, size: ids.length, revMode: rt.dataset.kind === 'today_review', title: rt.dataset.kind === 'today_review' ? '再复习今天做过的题' : '再练今天答错的题' });
      } catch (e) { rt.disabled = false; alert('加载失败：' + (e.message || e)); }
    };
    return;
  }
  clearInkStore();                    // 新开一组：上一组的笔迹到此为止
  clearUlStore();                     // 划线同理
  const examMeta = (cfg.mode === 'exam') ? (res.exam || {}) : null;
  if (examMeta && !cfg.title) cfg.title = examMeta.title || '模拟考试';
  state.session = {
    mode: cfg.mode, cfg, queue: res.cards, idx: 0,
    revMode: !!cfg.revMode,
    phase: 'question', chosen: null, full: null,
    tally: { done: 0, right: 0, wrong: 0 },
    marked: new Set(), limitOn: !!cfg.limitOn, limits: cfg.limits || loadLimits(),
    ids: cfg.ids || null, cAcc: 0, cRun: Date.now(), qAcc: 0, qRun: Date.now(), qTimes: {}, qQid: null, times: [], timeoutN: 0,
    // 模拟考试只有「先答后对」：不读设置里的答题模式，交卷才判分
    // 错题复习同理恒为「边答边判」：它要的是当场看答案 + 自评掌握程度，不能攒到最后一起判
    answerMode: (cfg.mode === 'exam') ? 'deferred'
      : (cfg.mode === 'wrongreview' ? 'instant' : (cfg.answerMode || getAnswerMode())),
    answers: {}, spent: {}, fulls: {}, submitted: false,
    rev: {},
    gid: cfg.gid || '',
    examMeta,
    examDeadline: examMeta ? Date.now() + Math.max(5, +examMeta.minutes || 120) * 60000 : 0,
    examPausedAt: 0,
    reviewDurationMs: cfg.mode === 'review' && cfg.reviewMinutes ? Math.min(60, Math.max(5, Math.round(+cfg.reviewMinutes || 10))) * 60000 : 0,
    reviewTarget: cfg.mode === 'review' ? Math.max(0, Math.floor(+cfg.reviewTarget || 0)) : 0,
    reviewCount: 0, reviewPoolDone: false, reviewEnded: false,
    reviewCounted: new Set(),
  };
  state.revDeckOpen = false;       // 新开一组时答题卡恢复单行滑动（与模考解析题号条一致）
  addSeen(res.cards.map(c => c.qid));
  renderCard();
  saveSession();
  ensureGid(state.session);        // 后台建组（失败只是这组不进回溯，不影响答题）
}

/* 计时复习顶栏只有「已复习 / 目标」两个数字，完整口径走 title 与读屏文案 */
function ppReviewHint(S) {
  const n = Math.max(0, +S.reviewCount || 0);
  return `已复习 ${n} 题${S.reviewTarget ? ` / 目标 ${S.reviewTarget} 题` : ''}`;
}

function renderCard() {
  captureInk();                       // 换题前先把上一题的笔迹收进本次答题的笔迹表
  const S = state.session; const c = S.queue[S.idx];
  if (!c) { clearSession(); return finishSession(); }
  S.phase = 'question'; S.chosen = null; S.full = null; S.graded = 0; S.ansShown = false;
  // 复习：回到做过的题（点「上一题」或刷新后接着练）时，把当时的选项、解析状态和已记档位恢复回来，
  // 这样「跳回去改掌握程度」看到的就是当时的样子，而不是一张空白题。
  let revNeedFull = null;
  if (isRev(S)) {
    S.revAnaOpen = false;                    // 解析默认收起，作答后再展开
    const rv = (S.rev || {})[c.id];
    if (rv) {
      if (rv.chosen) S.chosen = rv.chosen;
      if (rv.g) S.graded = rv.g;
      // 看过解析或已经评过档位，都算「已作答」：跳回来要显示答案，而不是一张空白题
      if (rv.rev || rv.g) {
        S.revAnaOpen = !!rv.rev;             // 看过解析的跳回来保持展开
        if (S.fulls && S.fulls[c.id]) { S.full = S.fulls[c.id]; S.phase = 'answer'; }
        else revNeedFull = c;
      }
    }
  }
  // 只有真的换了题才把「本题用时」归零；同一题重渲染 / 从快照恢复都保留已用时间
  if (S.qQid !== c.id) clockStartQ(S, c.id);
  const hasMat = !!c.material; window.__curMatRaw = c.material;
  const deferred = isDeferred(S);
  // 复习可以来回跳题，进度看「已评几题」而不是「走到第几题」，否则跳回上一题进度条会倒退
  const revN = isRev(S) ? S.queue.filter(x => { const r = (S.rev || {})[x.id]; return r && r.g; }).length : 0;
  const doneN = deferred ? S.queue.filter(x => S.answers[x.id]).length : (isRev(S) ? revN : S.idx);
  // 顶栏只留数字：位置看「3/20」，练习的「对 · 错」靠绿红区分；全部文字口径挪进 title / aria-label，
  // 这样窄屏不会把题号挤成两行，右边计时胶囊也让得出宽度。
  const ppStat = deferred
    ? `<b>${doneN}</b>/${S.queue.length}`
    : `<b style="color:var(--ok)">${S.tally.right}</b> · <b style="color:var(--bad)">${S.tally.wrong}</b>`;
  const isExam = S.mode === 'exam';
  const examTitle = String((S.examMeta || {}).title || '');
  const ppHint = isRev(S)
    ? (S.reviewDurationMs || S.reviewTarget
      ? ppReviewHint(S)
      : `第 ${S.idx + 1} 题 / 共 ${S.queue.length} 题 · 已评 ${revN} / ${S.queue.length} 题`)
    : `第 ${S.idx + 1} 题 / 共 ${S.queue.length} 题 · ${isExam ? `模拟考试${examTitle ? ' · ' + examTitle : ''}` : (deferred ? '先答后对' : '边答边对')}${deferred ? ` · 已答 ${doneN} / ${S.queue.length} 题` : ` · 本次对 ${S.tally.right} 错 ${S.tally.wrong}`}${S.timeoutN ? ` · 超时 ${S.timeoutN}` : ''}`;
  const ppTxt = isRev(S)
    ? (S.reviewDurationMs || S.reviewTarget ? `<span id="pp-stat">${Math.max(0, +S.reviewCount || 0)}/${S.reviewTarget || S.queue.length}</span>` : `${S.idx + 1}/${S.queue.length} &nbsp;·&nbsp; <span id="pp-stat">${revN}/${S.queue.length}</span>`)
    : `${S.idx + 1}/${S.queue.length} &nbsp;·&nbsp; <span id="pp-stat">${ppStat}</span>`;
  const answerChanged = app.querySelector('#answer-viewport')?.dataset.qid !== String(c.id);
  app.innerHTML = `
  <div class="progress session-progress${isRev(S) ? ' rev-progress' : ''}${S.reviewDurationMs || S.reviewTarget ? ' timed-review' : ''}"><div class="pp-main"><span id="pp-txt" title="${esc(ppHint)}"><span aria-hidden="true">${ppTxt}</span><span class="sr-only" id="pp-sr">${esc(ppHint)}</span></span>
    ${S.reviewDurationMs || S.reviewTarget ? '' : `<div class="pbar"><i id="pp-bar" style="width:${doneN / S.queue.length * 100}%"></i></div>`}</div>
    <div class="pp-side">
      ${isRev(S) ? `<div class="rev-nav">
        <button class="pp-home" id="rev-prev" type="button" title="上一题（←）：回到做过的题，可改掌握程度" ${S.idx === 0 ? 'disabled' : ''}>←<span class="pp-lbl"> 上一题</span></button>
        <button class="pp-home rev-next" id="rev-next" type="button" title="下一题（→）：没选掌握程度的题会留着，回来还能评">→<span class="pp-lbl"> 下一题</span></button>
      </div>` : ''}
      <button class="pp-home" id="pp-back" type="button" title="暂时退出：本组进度已保存，回总览点「继续上次刷题」可接着做">⏸<span class="pp-lbl"> 暂时退出</span></button>
      <button class="pp-home pp-quit" id="pp-quit" type="button" title="放弃本组：结束练习，回溯保留已放弃记录">✕<span class="pp-lbl"> 放弃</span></button>
      ${isExam ? `<button class="exam-left" id="exam-left-box" type="button" title="模考剩余时间：到时自动交卷"><b id="exam-left">--:--</b><small>剩余</small></button>` : ''}
      ${isRev(S) && S.reviewDurationMs ? `<button class="exam-left" id="review-left-box" type="button" title="复习计时：到时结束本轮"><b id="review-left">--:--</b><small>剩余</small></button>` : ''}
      <button class="qtimer" id="qtimer" type="button" title="左键单击这里可暂停计时"><span id="qt-icon" aria-hidden="true">⏱</span><b id="qt-now">0:00</b><small>/ <span id="qt-all">0:00</span></small><span class="qt-hint" id="qt-hint"></span>${!VIEWAS && !isExam ? '<small class="qt-today" id="qt-today" hidden><span aria-hidden="true">· <span class="qt-today-label">已学 </span><span id="qt-today-value"></span></span><span class="sr-only" id="qt-today-text"></span></small>' : ''}</button>
      <div id="ctime-box"></div>
    </div></div>
  ${isRev(S) ? revSheetHtml() : ''}
  <div class="draw-toolbar" id="draw-toolbar" aria-label="答题画笔工具">
    <button class="btn sm ghost" id="draw-toggle" type="button" aria-pressed="false">✎ 画笔</button>
    <label class="draw-setting" title="画笔粗细：6 档，最细 1px、最粗 4px">粗细<input id="draw-size" type="range" min="1" max="6" step="1" value="3"><output id="draw-size-value">3 档</output></label>
    <span class="draw-setting">颜色</span><div class="draw-colors" role="group" aria-label="画笔颜色">
      ${INK_COLORS.map(([c, n]) => `<button class="draw-color-swatch${c.toLowerCase() === loadInk().c.toLowerCase() ? ' selected' : ''}" type="button" data-color="${c}" style="background:${c}" aria-label="${n}" title="${n}"></button>`).join('')}
    </div>
    <button class="btn sm ghost" id="draw-eraser" type="button" aria-pressed="false">橡皮</button>
    <label class="draw-setting" title="橡皮大小（与画笔粗细分开记录）">橡皮大小<input id="draw-erase-size" type="range" min="8" max="72" step="2" value="24"><output id="draw-erase-size-value">24</output></label>
    <button class="btn sm ghost" id="draw-text" type="button" aria-pressed="false" title="文字标注：点按开启后单击落点；或直接双击答题区">T 文字</button>
    <button class="btn sm ghost" id="draw-undo" type="button" title="撤销">↶</button>
    <button class="btn sm ghost" id="draw-redo" type="button" title="恢复">↷</button>
    <span class="draw-zoom" id="draw-zoom">100%</span>
    <label class="draw-mini" title="PC 端答题区宽度">宽度<select id="draw-width">
      ${READW_ORDER.map(w => `<option value="${w}"${getReadW() === w ? ' selected' : ''}>${READW_LABEL[w]}</option>`).join('')}
    </select></label>
    <span class="draw-hint" id="draw-hint">框选文字自动划线 · 双击写文字 · 右键 画笔/鼠标 · 滚轮 调大小</span>
  </div>
  <div class="draw-fab" id="draw-fab" aria-label="答题画笔">
    <div class="fab-panel" id="fab-panel" hidden></div>
    <button class="fab-btn" id="fab-pen" type="button" aria-pressed="false" aria-label="画笔：点按切换，长按调整颜色和粗细">
      <svg viewBox="0 0 24 24" width="21" height="21" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 20l4.6-1.1 9.8-9.8a2.4 2.4 0 0 0-3.4-3.4L5.2 15.5 4 20z"/><path d="M14.2 6.4l3.4 3.4"/></svg>
    </button>
    <button class="fab-btn" id="fab-eraser" type="button" aria-pressed="false" aria-label="橡皮：点按切换，长按撤销和回退">
      <svg viewBox="0 0 24 24" width="21" height="21" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M7.5 19.5H20"/><path d="M13.8 4.5l5.7 5.7a1.6 1.6 0 0 1 0 2.3l-5.1 5.1a1.6 1.6 0 0 1-2.3 0L6.4 11.9a1.6 1.6 0 0 1 0-2.3l5.1-5.1a1.6 1.6 0 0 1 2.3 0z"/><path d="M9.6 8.7l5.7 5.7"/></svg>
    </button>
    <button class="fab-btn" id="fab-text" type="button" aria-pressed="false" aria-label="文字：点按切换，长按调整字号">
      <svg viewBox="0 0 24 24" width="21" height="21" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 5.6h14"/><path d="M12 5.6v13"/><path d="M9 18.6h6"/></svg>
    </button>
  </div>
  <div class="answer-viewport" id="answer-viewport" data-qid="${esc(String(c.id))}"><div class="answer-sheet" id="answer-sheet">
  <div class="qhead">
    <span class="tag">${esc(c.module)}/${esc(c.category)}</span>
    <span class="tag">${esc(srcLabel(c))}</span>
    <span class="tag" title="${esc(c.kadian || c.bank_label || '')}">${esc(((c.kadian || c.bank_label || '')).split('/').pop().slice(0, 22))}</span>
    <button class="qtool ${c.fav ? 'on' : ''}" id="t-mark" title="收藏后可在个人收藏中查看">${c.fav ? '★ 已收藏' : '☆ 收藏'}</button>
    <button class="qtool qtool-drop" id="t-drop" title="丢弃本题：不再出现在练习中，可在「真题浏览 → 已丢弃」里找回">🚫 丢弃</button>
    <a class="linkback" href="#/detail?id=${c.id}">查看完整标注</a>
    ${c.verified ? `<span class="tag vbadge" title="该题答案已经过联网权威来源核实，可信">✅ 已联网复核</span>` : ''}
  </div>
  ${c.module === '资料分析' && !hasMat ? `<div class="material-wrap mat-missing">⚠️ 本题材料缺失（原始数据未收录），可到「材料组题」模式换其他材料组练习</div>` : ''}
  ${hasMat ? `<details class="material-wrap" open><summary style="cursor:pointer;color:var(--brand);margin-bottom:8px">📄 给定材料 <span class="m-hint">（疑点提示将在作答后显示）</span></summary><div class="material" id="mat-stripped">${stripCallouts(c.material)}</div></details>` : ''}
  ${c.ask_model ? `<div class="askmodel">💡 问法模型：${esc(c.ask_model)}</div>` : ''}
  <div class="answer-sheet-content">
    <div class="stem">${c.stem || '<i>（题干为图片，见下方选项）</i>'}</div>
    <div id="opts"></div>
    <div id="act"></div>
  </div>
  <canvas class="answer-ink" id="answer-ink" aria-label="答题手写标注"></canvas>
  </div></div>`;
  const qb = document.getElementById('qtimer');
  if (qb) qb.onclick = (e) => { e.preventDefault(); e.stopPropagation(); toggleClockPause(); };
  // 暂时退出：本组进度已随 saveSession 落盘，总览页可「继续上次刷题」
  const backB = document.getElementById('pp-back');
  if (backB) backB.onclick = () => backToDashboard();
  // 复习：上一题 / 下一题（离开前把「答对但没自评」的题按默认档记上）
  const prevB = document.getElementById('rev-prev');
  if (prevB) prevB.onclick = () => revNav(-1);
  const nextB = document.getElementById('rev-next');
  if (nextB) nextB.onclick = () => revNav(1);
  // 放弃：结束本组并删掉这组记录（不再继续，也不占着今日回溯）
  const quitB = document.getElementById('pp-quit');
  if (quitB) quitB.onclick = () => abandonPractice();
  // 功能：丢弃本题
  const dropB = document.getElementById('t-drop');
  if (dropB) dropB.onclick = () => dropCurrent();
  initAnswerDrawing();
  initUnderline();                    // 框选划线：容器就位后把本次答题里的划线复原
  renderOptions();
  if (isRev(S)) bindRevSheet(document.getElementById('rev-deck'));   // 顶部答题卡：点题号跳题
  // 原临时标记入口统一作为收藏，所有练习页面使用同一份收藏数据。
  const mb = document.getElementById('t-mark');
  if (mb) mb.onclick = async (event) => {
    const btn = event.currentTarget;
    if (btn.dataset.busy) return;
    btn.dataset.busy = '1'; btn.disabled = true;
    try {
      const d = await POST('/api/fav', { id: c.id, on: !c.fav });
      c.fav = (d && (d.fav || d.on)) ? 1 : 0;
      btn.classList.toggle('on', !!c.fav);
      btn.textContent = c.fav ? '★ 已收藏' : '☆ 收藏';
      refreshSide();
    } catch (error) { toast('收藏失败：' + (error.message || error)); }
    finally { delete btn.dataset.busy; btn.disabled = false; }
  };
  // 功能2：单题限时倒计时
  const answerable = !isRev(S);
  // 先答后对：已作答的题回看时不再倒计时
  if (S.limitOn && answerable && S.phase === 'question' && !(deferred && S.answers[c.id])) {
    const sec = (S.limits && S.limits[c.module]) || LIMIT_DEFAULT[c.module] || 45;
    startLimitTimer(sec, c.id);
  } else {
    const cb = document.getElementById('ctime-box'); if (cb) cb.innerHTML = '';
    stopLimitTimer();
  }
  startClock();
  if (isExam) startExamCountdown();
  if (isRev(S) && S.reviewDurationMs) startReviewCountdown();
  if (revNeedFull) revFetchFull(S, revNeedFull);
  if (answerChanged) window.scrollTo(0, 0);
}

/* ---------- 模拟考试倒计时：到点提示，允许完成后手动交卷 ----------
   用「绝对截止时间」算剩余，切到别的页面 / 锁屏再回来时间照样走；
   但暂停（点计时胶囊、切后台、离开答题页）与本题/累计计时共用同一个开关：
   暂停时记下 examPausedAt、剩余冻结，继续时把暂停时长补回 examDeadline。
   两套计时就这样合并成同一套暂停语义，不会出现「计时停了、剩余还在跑」。 */
let EXAM_TIMER = null;
function examLeftMs(S) {
  if (!S || !S.examDeadline) return 0;
  return Math.max(0, S.examDeadline - (S.examPausedAt || Date.now()));
}
function startExamCountdown() {
  if (EXAM_TIMER) { clearInterval(EXAM_TIMER); EXAM_TIMER = null; }
  const S = state.session;
  if (!S || S.mode !== 'exam' || !S.examDeadline || S.submitted) return;
  const tick = () => {
    if (state.session !== S || S.submitted) { clearInterval(EXAM_TIMER); EXAM_TIMER = null; return; }
    const el = document.getElementById('exam-left');
    if (!el) { clearInterval(EXAM_TIMER); EXAM_TIMER = null; return; }   // 已经不在答题页：停掉，回来再续
    const paused = isClockPaused(S);
    const left = examLeftMs(S);
    el.textContent = fmt(Math.floor(left / 1000));
    el.parentElement.classList.toggle('low', !paused && left <= 5 * 60000);
    el.parentElement.title = paused ? '模考计时已暂停，点击计时胶囊继续' : '模考剩余时间：到时提示，可继续作答并手动交卷';
    if (left <= 0 && !paused && !S.examTimeUpNotified) {
      S.examTimeUpNotified = true;
      el.textContent = '00:00';
      el.parentElement.classList.add('time-up');
      toast('模考时间到，可继续完成答题，准备好后手动交卷');
      try { saveSession(); } catch (e) { }
      clearInterval(EXAM_TIMER); EXAM_TIMER = null;
    }
  };
  tick();
  EXAM_TIMER = setInterval(tick, 1000);
}
function stopExamCountdown() {
  if (EXAM_TIMER) { clearInterval(EXAM_TIMER); EXAM_TIMER = null; }
}
let REVIEW_TIMER = null;
function startReviewCountdown() {
  if (REVIEW_TIMER) { clearInterval(REVIEW_TIMER); REVIEW_TIMER = null; }
  const S = state.session;
  if (!S || !isRev(S) || !S.reviewDurationMs || S.reviewEnded) return;
  if (!S.reviewStartedAt) S.reviewStartedAt = Date.now();
  const tick = () => {
    if (state.session !== S || S.reviewEnded) { clearInterval(REVIEW_TIMER); REVIEW_TIMER = null; return; }
    const el = document.getElementById('review-left');
    if (!el) { clearInterval(REVIEW_TIMER); REVIEW_TIMER = null; return; }
    if (S._grading || S._revPicking) { el.textContent = fmtClock(Math.max(0, S.reviewDurationMs - allElapsed(S))); return; }
    const left = Math.max(0, S.reviewDurationMs - allElapsed(S));
    el.textContent = fmtClock(left);
    el.parentElement.classList.toggle('low', left <= 5 * 60000);
    if (left <= 0) {
      clearInterval(REVIEW_TIMER); REVIEW_TIMER = null;
      if (S._grading || S._revPicking) { REVIEW_TIMER = setInterval(tick, 250); return; }
      finishTimedReview(S);
    }
  };
  tick();
  REVIEW_TIMER = setInterval(tick, 1000);
}
function stopReviewCountdown() {
  if (REVIEW_TIMER) { clearInterval(REVIEW_TIMER); REVIEW_TIMER = null; }
}
async function finishTimedReview(S, poolDone) {
  if (!S || state.session !== S || S.reviewEnded) return;
  if (S._grading || S._revPicking) { setTimeout(() => finishTimedReview(S, poolDone), 250); return; }
  S.reviewEnded = true;
  stopReviewCountdown();
  await revSettleCurrent();
  await endPractice(S);
  app.innerHTML = `<div class="empty" id="session-done"><div class="big">⏱</div>
    <h2>${poolDone ? '今日到期题已复习完' : '本轮计时复习结束'}</h2><p>已复习 ${Math.max(0, +S.reviewCount || 0)} 题（已评分）。${poolDone ? '今天没有剩余的到期题。' : '尚未处理的到期题仍保留在复习计划中。'}</p>
    <div class="row"><a class="btn ok" href="#/review">继续复习</a><a class="btn ghost" href="#/">返回总览</a></div></div>`;
  clockPause(S); stopClock();
  if (poolDone) clearSession(); else saveSession();
}
async function finishTargetReview(S) {
  if (!S || state.session !== S || S.reviewEnded) return;
  if (S._grading || S._revPicking) { setTimeout(() => finishTargetReview(S), 250); return; }
  S.reviewEnded = true;
  stopReviewCountdown();
  await revSettleCurrent();
  await endPractice(S);
  app.innerHTML = `<div class="empty" id="session-done"><div class="big">✓</div>
    <h2>本轮目标复习完成</h2><p>已完成 ${Math.max(0, +S.reviewCount || 0)} 题，达到本次设定的复习目标。剩余到期题仍保留在复习计划中。</p>
    <div class="row"><a class="btn ok" href="#/review">继续复习</a><a class="btn ghost" href="#/">返回总览</a></div></div>`;
  clockPause(S); stopClock();
  clearSession();
}

/* 复习跳回一道已展开解析的题：本地没有完整卡片（刷新过 / 快照里不存解析）就补取一次再渲染。
   取不到就停在「回忆阶段」，用户仍可照常自评。 */
async function revFetchFull(S, c) {
  if (!S || S._revFetch === c.id) return;
  S._revFetch = c.id;
  try {
    const d = await API('/api/question?id=' + c.id);
    if (d && d.card) S.fulls[c.id] = d.card;
  } catch (e) { }
  S._revFetch = 0;
  if (state.session === S && S.queue[S.idx] === c && S.phase === 'question') {
    S.full = (S.fulls || {})[c.id] || null;
    if (S.full) { S.phase = 'answer'; renderCard(); }
  }
}

/* 放弃本组：不再继续，但已经作答的记录留在「今日回溯」里（标为已放弃）。
   不删记录是刻意的——删掉会让「今日已练习」「今日完成题数」凭空倒退，看起来像白做了；
   想彻底清掉这条记录，去回溯里点组头的「删除」。 */
async function abandonPractice() {
  const S = state.session;
  if (!S) return;
  const n = (S.queue || []).length;
  const answered = isDeferred(S)
    ? (S.queue || []).filter(c => S.answers && S.answers[c.id]).length
    : Math.min(S.idx + (S.phase === 'answer' ? 1 : 0), n);
  const msg = `放弃本组练习？\n\n· 本组还剩 ${Math.max(0, n - S.idx)} 题没做，已作答 ${answered} 题\n`
    + '· 放弃后本组记录会被删除，已作答的题退回未作答\n'
    + '· 这些题不计入今日练习、正确率和复习计划，之后仍会作为新题出现';
  if (!confirm(msg)) return;
  const gid = S.gid || '';
  stopClock(); stopLimitTimer();
  try { captureInk(); } catch (e) { }
  clearSession();                 // 总览不再提供「继续上次刷题」
  clearInkStore(); clearUlStore();
  state.session = null;
  if (gid) {
    try { await POST('/api/practice/abort', { gid, total_ms: Math.round(allElapsed(S) || 0) }); }
    catch (e) { /* 组还没建好：本来就没有记录 */ }
  }
  if ((location.hash || '') === '#/' || location.hash === '') { try { await viewDashboard(); } catch (e) { } }
  else location.hash = '#/';
}

/* ---------- 答题画笔：颜色可调 / 大号橡皮 / 撤销回退 / 移动端悬浮钮 ---------- */
const INK_KEY = 'kg_ink';
const INK_COLORS = [['#d73535', '红色'], ['#2563eb', '蓝色'], ['#198754', '绿色']];
/* 画笔粗细：共 6 档，每档实际线宽 1.0 / 1.6 / 2.2 / 2.8 / 3.4 / 4.0 px。
   最细仍是原来的 1 号，最粗是原来的 4 号；1-4 之间再细分，细笔不再只有 1 和 2 两个跳档。 */
const PEN_LEVELS = 6;
const PEN_WIDTHS = [1, 1.6, 2.2, 2.8, 3.4, 4];
const PEN_DEFAULT = 3;                                      // 默认第 3 档 = 2.2px，接近旧版粗细
const clampPen = v => Math.min(PEN_LEVELS, Math.max(1, Math.round(+v || PEN_DEFAULT)));
const penW = lv => PEN_WIDTHS[clampPen(lv) - 1];             // 档位 → 实际线宽（px）
const ERASE_MIN = 8, ERASE_MAX = 72, ERASE_DEFAULT = 24;   // 橡皮默认 24px ≈ 旧版的 3 倍
const TEXT_MIN = 10, TEXT_MAX = 72, TEXT_DEFAULT = 15;     // 标注文字字号（px，画布坐标；默认贴近正文大小）
const clampErase = v => Math.min(ERASE_MAX, Math.max(ERASE_MIN, Math.round((+v || ERASE_DEFAULT) / 2) * 2));
const clampText = v => Math.min(TEXT_MAX, Math.max(TEXT_MIN, Math.round(+v || TEXT_DEFAULT)));
function loadInk() {
  try {
    const o = JSON.parse(localStorage.getItem(INK_KEY) || '{}');
    const c = String(o.c || '').toLowerCase();
    return {
      // 已下线的黑色会自动回落到红色
      c: INK_COLORS.some(x => x[0].toLowerCase() === c) ? o.c : '#d73535',
      s: clampPen(o.s),
      e: clampErase(o.e),
      t: clampText(o.t),          // 上次用过的字号：下次双击写字直接沿用它
    };
  } catch (e) { return { c: '#d73535', s: PEN_DEFAULT, e: ERASE_DEFAULT, t: TEXT_DEFAULT }; }
}
function saveInk(o) { try { localStorage.setItem(INK_KEY, JSON.stringify(o)); } catch (e) { } }

/* ---------- 笔迹保留：本次答题内按题目保存 ----------
   以前每换一题就重绘整个答题页，画布被整体丢弃，回看上一题/答题卡跳题时笔迹全没了。
   现在每题的笔迹按题目 id 存一份（本次答题期间有效），回看或刷新回来都能原样复原，
   本组结束（交卷 / 完成 / 清空数据 / 开新一组）时统一清除，不占长期存储。 */
const INK_SS_KEY = 'kg_ink_sess';
function inkSig() {
  const S = state.session;
  if (!S || !S.queue || !S.queue.length) return '';
  return [S.mode, S.queue.length, S.queue[0].id, S.queue[S.queue.length - 1].id].join(':');
}
function inkStore() {
  if (!state.ink) state.ink = Object.create(null);
  return state.ink;
}
/* 文字标注按「对象」而不是位图保存：每条 {id,t,x,y,s,c}，
   x/y/字号都是画布坐标（= 答题纸 CSS 像素），所以能随时重新定位、重新编辑、单独删除，
   删除一条不影响底下的手写笔迹。 */
function textStore() {
  if (!state.inkTxt) state.inkTxt = Object.create(null);
  return state.inkTxt;
}
function clearInkStore() {
  state.ink = Object.create(null);
  state.inkTxt = Object.create(null);
  try { sessionStorage.removeItem(INK_SS_KEY); } catch (e) { }
}
/* 刷新页面后「继续上次刷题」：把这次答题已画的笔迹接回来 */
function loadInkStore() {
  const sig = inkSig();
  if (!sig) return;
  try {
    const o = JSON.parse(sessionStorage.getItem(INK_SS_KEY) || 'null');
    if (o && o.sig === sig) {
      if (o.map && typeof o.map === 'object') {
        const m = Object.create(null);
        Object.keys(o.map).forEach(k => { if (typeof o.map[k] === 'string') m[k] = o.map[k]; });
        state.ink = m;
      }
      if (o.txt && typeof o.txt === 'object') {
        const t = Object.create(null);
        Object.keys(o.txt).forEach(k => { if (Array.isArray(o.txt[k]) && o.txt[k].length) t[k] = o.txt[k]; });
        state.inkTxt = t;
      }
    }
  } catch (e) { }
}
function saveInkStore() {
  const sig = inkSig();
  if (!sig) return;
  try {
    const map = inkStore(), txt = textStore();
    const keys = Object.keys(map).concat(Object.keys(txt).filter(k => !(k in map)));
    const keep = Object.create(null), keepTxt = Object.create(null);
    let total = 0, n = 0;
    // 体积保护：最多保留 24 题 / 约 3.2M 字符，超出丢最早的
    for (let i = keys.length - 1; i >= 0 && n < 24; i--) {
      const k = keys[i];
      const img = typeof map[k] === 'string' ? map[k] : '';
      const items = Array.isArray(txt[k]) && txt[k].length ? txt[k] : null;
      if (!img && !items) continue;
      const size = img.length + (items ? JSON.stringify(items).length : 0);
      if (total + size > 3.2e6) break;
      if (img) keep[k] = img;
      if (items) keepTxt[k] = items;
      total += size; n++;
    }
    sessionStorage.setItem(INK_SS_KEY, JSON.stringify({ sig, map: keep, txt: keepTxt }));
  } catch (e) { }
}
/* 把当前画布存进本题的笔迹位（题目切换 / 离开答题页 / 刷新前调用） */
function captureInk() {
  const ref = state.inkRef, cv = document.getElementById('answer-ink');
  if (!ref || !cv || ref.canvas !== cv || !ref.qid) return;
  if (ref.S !== state.session) return;      // 已经换了一组，旧画布不要再写进新一组
  try {
    const m = inkStore();
    if (!ref.hasInk()) delete m[ref.qid];
    else m[ref.qid] = cv.toDataURL('image/png');
    saveInkStore();
  } catch (e) { }
}

/* ---------- 框选划线：左键拖选文字 → 自动划线（颜色/粗细跟随画笔），双击划线处清除 ----------
   划线不是画在画布上，而是用 <span> 直接包住选中的文字，所以它天生「附着在文字上」：
   材料窗口内部滚动、窗口缩放、换设备宽度都不会错位，文字滚到哪线就跟到哪。
   本次答题内按容器保存（材料按材料 id、题干按题目 id），切题回来仍在。 */
const UL_SS_KEY = 'kg_ul_sess';
const UL_HOSTS = '.material, .stem';          // 允许框选划线的区域
function ulHash(s) { let h = 5381; for (let i = 0; i < s.length; i++) h = ((h * 33) ^ s.charCodeAt(i)) >>> 0; return h.toString(36) + '-' + s.length; }
function ulStore() { if (!state.ul) state.ul = Object.create(null); return state.ul; }
function clearUlStore() { state.ul = Object.create(null); try { sessionStorage.removeItem(UL_SS_KEY); } catch (e) { } }
function saveUlStore() {
  const sig = inkSig(); if (!sig) return;
  try {
    const map = ulStore(), keep = Object.create(null);
    let total = 0;
    Object.keys(map).forEach(k => {
      const a = map[k];
      if (!Array.isArray(a) || !a.length || total >= 800) return;
      keep[k] = a; total += a.length;
    });
    sessionStorage.setItem(UL_SS_KEY, JSON.stringify({ sig, map: keep }));
  } catch (e) { }
}
function loadUlStore() {
  const sig = inkSig(); if (!sig) return;
  try {
    const o = JSON.parse(sessionStorage.getItem(UL_SS_KEY) || 'null');
    if (!o || o.sig !== sig || !o.map || typeof o.map !== 'object') return;
    const m = Object.create(null);
    Object.keys(o.map).forEach(k => {
      if (!Array.isArray(o.map[k])) return;
      const ok = o.map[k].filter(x => x && typeof x.s === 'number' && typeof x.e === 'number' && x.e > x.s);
      if (ok.length) m[k] = ok;
    });
    state.ul = m;
  } catch (e) { }
}
/* 容器内字符偏移 ⇄ Range（只用文本节点，避免 HTML 结构干扰） */
function ulPos(host, container, offset) {
  try {
    const r = document.createRange();
    r.selectNodeContents(host);
    r.setEnd(container, offset);
    return r.toString().length;
  } catch (e) { return -1; }
}
function ulRange(host, s, e) {
  const w = document.createTreeWalker(host, NodeFilter.SHOW_TEXT);
  let pos = 0, t, sn = null, so = 0, en = null, eo = 0;
  while ((t = w.nextNode())) {
    const len = t.nodeValue.length;
    if (!sn && len && pos + len > s) { sn = t; so = s - pos; }
    if (en === null && len && pos + len >= e) { en = t; eo = e - pos; break; }
    pos += len;
  }
  if (!sn || !en) return null;
  if (so < 0) so = 0; if (eo > en.nodeValue.length) eo = en.nodeValue.length;
  const r = document.createRange(); r.setStart(sn, so); r.setEnd(en, eo);
  return r;
}
function ulStrip(host) {
  host.querySelectorAll('span.kg-ul').forEach(el => {
    const p = el.parentNode; if (!p) return;
    while (el.firstChild) p.insertBefore(el.firstChild, el);
    p.removeChild(el);
  });
  try { host.normalize(); } catch (e) { }
}
function ulPaint(host, marks) {
  ulStrip(host);
  (marks || []).forEach((m, i) => {
    const r = ulRange(host, m.s, m.e);
    if (r) ulWrapRange(r, m, i);
  });
}
function ulWrapRange(range, m, idx) {
  const parts = [];
  const w = document.createTreeWalker(range.commonAncestorContainer.nodeType === 3
    ? range.commonAncestorContainer.parentNode : range.commonAncestorContainer, NodeFilter.SHOW_TEXT);
  let t, started = false;
  const sc = range.startContainer, ec = range.endContainer;
  while ((t = w.nextNode())) {
    const len = t.nodeValue.length;
    if (!started) {
      if (t !== sc) continue;
      started = true;
      parts.push([t, range.startOffset, t === ec ? range.endOffset : len]);
      if (t === ec) break;
      continue;
    }
    if (t === ec) { parts.push([t, 0, range.endOffset]); break; }
    parts.push([t, 0, len]);
  }
  parts.forEach(([node, a, b]) => {
    if (!node || !node.isConnected || !node.nodeValue || b <= a) return;
    let t = node;
    if (a > 0) t = t.splitText(Math.min(a, t.nodeValue.length));
    const rest = b - a;
    if (rest < t.nodeValue.length) t.splitText(rest);
    if (!t.nodeValue) return;
    const sp = document.createElement('span');
    sp.className = 'kg-ul';
    sp.dataset.i = String(idx);
    sp.style.setProperty('--ulc', m.c || '#d73535');
    sp.style.setProperty('--ulw', Math.max(1, +m.w || 2) + 'px');
    t.parentNode.insertBefore(sp, t);
    sp.appendChild(t);
  });
}
let UL_TOAST_T = null;
function ulToast(msg) {
  let el = document.getElementById('ul-toast');
  if (!el) { el = document.createElement('div'); el.id = 'ul-toast'; el.className = 'ul-toast'; document.body.appendChild(el); }
  el.textContent = msg; el.classList.add('show');
  clearTimeout(UL_TOAST_T);
  UL_TOAST_T = setTimeout(() => el.classList.remove('show'), 1500);
}
function ulAdd(host, s, e) {
  const ink = loadInk();
  kgMarkInk();                           // 划线刚结束：紧随其后的点击不当作答
  const key = host.dataset.ulkey, store = ulStore();
  const arr = store[key] || (store[key] = []);
  const next = [];
  let ns = s, ne = e, hit = false;
  arr.forEach(m => {                     // 与已有划线重叠/相邻就合并，避免层层嵌套
    if (m.e >= ns - 2 && m.s <= ne + 2) { ns = Math.min(ns, m.s); ne = Math.max(ne, m.e); hit = true; }
    else next.push(m);
  });
  next.push({ s: ns, e: ne, c: ink.c, w: ink.s });
  next.sort((a, b) => a.s - b.s);
  store[key] = next;
  ulPaint(host, next);
  saveUlStore();
  if (!hit) ulToast('已划线 · 双击划线处可清除');
}
function ulDel(host, i) {
  const key = host.dataset.ulkey, store = ulStore();
  kgMarkInk();                           // 双击清除划线也算一次划线动作
  const arr = store[key] || [];
  if (!(i >= 0 && i < arr.length)) return;
  arr.splice(i, 1);
  if (arr.length) store[key] = arr; else delete store[key];
  ulPaint(host, arr);
  saveUlStore();
}
function initUnderline() {
  const sheet = document.getElementById('answer-sheet');
  const S = state.session;
  if (!sheet || !S) return;
  const card = S.queue[S.idx]; if (!card) return;
  const store = ulStore();
  const hosts = [];
  const mat = sheet.querySelector('.material');
  if (mat) {
    // 材料按材料 id 记账：同一材料组下换题，材料上的划线不会丢
    mat.dataset.ulkey = 'm:' + (card.material_ref ? String(card.material_ref) : ulHash(mat.textContent || ''));
    hosts.push(mat);
  }
  const stem = sheet.querySelector('.stem');
  if (stem) { stem.dataset.ulkey = 'q:' + String(card.id); hosts.push(stem); }
  hosts.forEach(h => ulPaint(h, store[h.dataset.ulkey] || []));

  let dx = 0, dy = 0;
  sheet.addEventListener('pointerdown', e => { dx = e.clientX; dy = e.clientY; }, true);
  sheet.addEventListener('pointerup', e => {
    const vp = document.getElementById('answer-viewport');
    if (vp && vp.classList.contains('drawing')) return;              // 画笔/橡皮模式不抢框选
    if (e.target && e.target.closest && e.target.closest('.ink-text-editor, .ink-text-item')) return;   // 文字框里的拖选不划线
    if (Math.hypot(e.clientX - dx, e.clientY - dy) < 8) return;      // 单击 / 双击不算框选
    const sel = window.getSelection();
    if (!sel || sel.isCollapsed || !sel.rangeCount) return;
    if (!String(sel).trim()) return;
    const range = sel.getRangeAt(0);
    const node = range.commonAncestorContainer;
    const el = node.nodeType === 3 ? node.parentNode : node;
    const host = el && el.closest ? el.closest(UL_HOSTS) : null;
    if (!host || !sheet.contains(host) || !host.dataset.ulkey) return;
    let s = ulPos(host, range.startContainer, range.startOffset);
    let t = ulPos(host, range.endContainer, range.endOffset);
    if (s < 0 || t <= s) return;
    const all = host.textContent || '';
    while (s < t && /\s/.test(all[s] || ' ')) s++;
    while (t > s && /\s/.test(all[t - 1] || ' ')) t--;
    if (t - s < 1) return;
    ulAdd(host, s, t);
    // 划线成功后由程序清掉选区：这一次「选字」已经被划线消费掉了，
    // 紧随其后的点击应当正常作答（而不是被当成"选字后的误触"拦掉）
    KG_GEST.selClearedTs = Date.now(); KG_GEST.selTs = 0;
    try { sel.removeAllRanges(); } catch (x) { }
  });
  sheet.addEventListener('dblclick', e => {
    const sp = e.target && e.target.closest ? e.target.closest('span.kg-ul') : null;
    if (!sp) return;                                                 // 双击空白处仍是选词
    const host = sp.closest(UL_HOSTS);
    if (!host || !host.dataset.ulkey) return;
    e.preventDefault(); e.stopPropagation();
    ulDel(host, +sp.dataset.i);
    KG_GEST.selClearedTs = Date.now(); KG_GEST.selTs = 0;
    const sel = window.getSelection(); if (sel) { try { sel.removeAllRanges(); } catch (x) { } }
  });
}

function initAnswerDrawing() {
  const viewport = document.getElementById('answer-viewport');
  const sheet = document.getElementById('answer-sheet');
  const canvas = document.getElementById('answer-ink');
  if (!viewport || !sheet || !canvas) return;
  const ctx = canvas.getContext('2d');
  const undo = [], redo = [], pointers = new Map();
  let scale = 1, drawing = false, pinch = null, panPoint = null;
  let textEdit = null;                                 // 正在编辑的文字标注（同一时刻只允许一个）
  const toggle = document.getElementById('draw-toggle');
  const eraser = document.getElementById('draw-eraser');
  const size = document.getElementById('draw-size');
  const sizeVal = document.getElementById('draw-size-value');
  const esize = document.getElementById('draw-erase-size');
  const esizeVal = document.getElementById('draw-erase-size-value');
  const undoBtn = document.getElementById('draw-undo');
  const redoBtn = document.getElementById('draw-redo');
  const zoomLabel = document.getElementById('draw-zoom');
  const widthSel = document.getElementById('draw-width');
  const fabPen = document.getElementById('fab-pen');
  const fabEraser = document.getElementById('fab-eraser');
  const fabText = document.getElementById('fab-text');
  const textBtn = document.getElementById('draw-text');
  const panel = document.getElementById('fab-panel');

  // 画笔状态：颜色 / 粗细 / 当前工具（persist 到本地，下次打开保持）
  const ink = loadInk();
  let penColor = ink.c, penSize = ink.s, eraseSize = ink.e, textSize = ink.t, tool = 'pen';
  const eraseW = () => eraseSize;                      // 橡皮尺寸独立记录，与画笔粗细互不影响
  const strokeW = () => (tool === 'eraser' ? eraseW() : penW(penSize));   // 画笔按档位换算实际线宽
  const sizeText = () => `${penSize} 档`;
  const saveInkState = () => saveInk({ c: penColor, s: penSize, e: eraseSize, t: textSize });

  const setPressed = (el, on) => { if (el) el.setAttribute('aria-pressed', String(!!on)); };
  const syncUi = () => {
    const on = viewport.classList.contains('drawing');
    if (toggle) { setPressed(toggle, on && tool === 'pen'); toggle.textContent = on && tool === 'pen' ? '✓ 绘制中' : '✎ 画笔'; }
    setPressed(eraser, on && tool === 'eraser');
    setPressed(fabPen, on && tool === 'pen');
    setPressed(fabEraser, on && tool === 'eraser');
    setPressed(textBtn, on && tool === 'text');
    setPressed(fabText, on && tool === 'text');
    viewport.classList.toggle('tool-text', on && tool === 'text');
    if (textSel && !(on && tool === 'text')) selectText(null);   // 切出文字模式就取消选中
    if (size && +size.value !== penSize) size.value = penSize;
    if (sizeVal) sizeVal.value = sizeText();
    if (esize && +esize.value !== eraseSize) esize.value = eraseSize;
    if (esizeVal) esizeVal.value = eraseSize;
  };
  const setDrawing = (on, nextTool) => {
    if (nextTool) tool = nextTool;
    if (!on) closeTextEditor(false);                   // 收起画笔顺带把正在写的文字落笔
    viewport.classList.toggle('drawing', on);
    viewport.classList.toggle('zoom-enabled', on);
    if (!on) { pointers.clear(); drawing = false; pinch = null; panPoint = null; ctx.globalCompositeOperation = 'source-over'; }
    syncUi();
  };

  const setZoom = (next, x, y) => {
    const old = scale; scale = Math.min(3, Math.max(.5, next));
    viewport.classList.toggle('ink-zoomed', scale > 1);
    sheet.style.transform = scale === 1 ? '' : `scale(${scale})`;
    if (zoomLabel) zoomLabel.textContent = Math.round(scale * 100) + '%';
    if (x != null && scale > 1) { viewport.scrollLeft = (viewport.scrollLeft + x) * scale / old - x; viewport.scrollTop = (viewport.scrollTop + y) * scale / old - y; }
  };
  const resize = () => {
    const w = Math.max(1, sheet.clientWidth), h = Math.max(1, sheet.scrollHeight);
    if (canvas.width === w && canvas.height === h) return;
    const old = document.createElement('canvas'); old.width = canvas.width; old.height = canvas.height;
    old.getContext('2d').drawImage(canvas, 0, 0);
    canvas.width = w; canvas.height = h; ctx.drawImage(old, 0, 0);
  };
  const observer = new ResizeObserver(resize); observer.observe(sheet); resize();

  /* 本题笔迹：先登记当前题目，再把本次答题里已画的内容复原 */
  const S0 = state.session;
  const card0 = S0 && S0.queue ? S0.queue[S0.idx] : null;
  const qid0 = card0 ? String(card0.id) : '';
  let inked = false;
  state.inkRef = { S: S0, qid: qid0, canvas, hasInk: () => inked };
  const restoreInk = () => {
    const data = qid0 ? inkStore()[qid0] : null;
    if (!data) return;
    const img = new Image();
    img.onload = () => {
      if (!canvas.isConnected) return;
      const k = img.width ? Math.min(1, canvas.width / img.width) : 1;
      ctx.save(); ctx.globalCompositeOperation = 'source-over';
      ctx.drawImage(img, 0, 0, img.width * k, img.height * k);
      ctx.restore();
      inked = true;
    };
    img.src = data;
  };
  restoreInk();

  /* 主工具条（PC） */
  if (toggle) toggle.onclick = () => {
    if (!viewport.classList.contains('drawing')) setDrawing(true, 'pen');
    else if (tool === 'eraser') setDrawing(true, 'pen');   // 从橡皮切回画笔
    else setDrawing(false);
  };
  if (eraser) eraser.onclick = () => {
    if (viewport.classList.contains('drawing') && tool === 'eraser') setDrawing(false);
    else setDrawing(true, 'eraser');
  };
  if (textBtn) textBtn.onclick = () => {
    if (viewport.classList.contains('drawing') && tool === 'text') setDrawing(false);
    else { setDrawing(true, 'text'); flashHint(`文字 ${textSize}px · 单击落点写字 · 点已写的字可改可删`); }
  };
  if (widthSel) {
    widthSel.value = getReadW();
    widthSel.onchange = () => setReadW(widthSel.value);
  }

  const paintSwatches = () => {
    document.querySelectorAll('.draw-color-swatch').forEach(b => {
      b.classList.toggle('selected', String(b.dataset.color).toLowerCase() === penColor.toLowerCase());
    });
  };
  const bindSwatches = root => {
    (root || document).querySelectorAll('.draw-color-swatch').forEach(btn => {
      // 正在写文字时点颜色：不要把输入框「点丢」，直接换掉文字颜色（落笔时同色）
      btn.addEventListener('mousedown', e => { if (textEdit) e.preventDefault(); });
      btn.onclick = () => {
        penColor = btn.dataset.color; saveInkState();
        paintSwatches();
        if (textEdit) { textEdit.el.style.color = penColor; return; }
        if (textSel) { repaintSelectedText(); return; }   // 选中某条文字时换颜色，只改这一条
        if (!viewport.classList.contains('drawing') || tool === 'eraser' || tool === 'text') setDrawing(true, 'pen');
      };
    });
  };
  bindSwatches(document);
  paintSwatches();

  const applySize = v => {
    penSize = clampPen(v);
    if (size) size.value = penSize;
    if (sizeVal) sizeVal.value = sizeText();
    saveInkState();
  };
  const applyErase = v => {
    eraseSize = clampErase(v);
    if (esize) esize.value = eraseSize;
    if (esizeVal) esizeVal.value = eraseSize;
    saveInkState();
  };
  const applyTextSize = v => {
    textSize = clampText(v);
    saveInkState();
    if (textEdit) textEdit.el.style.fontSize = textSize + 'px';
    else resizeSelectedText();          // 选中某条文字时，调字号直接改这一条
    syncUi();
  };
  if (size) size.oninput = () => { applySize(size.value); syncUi(); };
  if (esize) esize.oninput = () => { applyErase(esize.value); syncUi(); };

  /* 撤销 / 回退 */
  const doUndo = () => {
    if (!undo.length) return;
    redo.push(ctx.getImageData(0, 0, canvas.width, canvas.height));
    ctx.putImageData(undo.pop(), 0, 0); inked = true; refreshUndoBtns();
  };
  const doRedo = () => {
    if (!redo.length) return;
    undo.push(ctx.getImageData(0, 0, canvas.width, canvas.height));
    ctx.putImageData(redo.pop(), 0, 0); inked = true; refreshUndoBtns();
  };
  const refreshUndoBtns = () => {
    if (undoBtn) undoBtn.disabled = !undo.length;
    if (redoBtn) redoBtn.disabled = !redo.length;
    const u = document.getElementById('fab-undo'), r = document.getElementById('fab-redo');
    if (u) u.disabled = !undo.length;
    if (r) r.disabled = !redo.length;
  };
  if (undoBtn) undoBtn.onclick = doUndo;
  if (redoBtn) redoBtn.onclick = doRedo;
  refreshUndoBtns();

  /* 移动端长按浮层：画笔 → 颜色/粗细；橡皮 → 撤销/回退；文字 → 字号 */
  let panelKind = '';
  const panelHtml = kind => kind === 'pen'
    ? `<div class="fab-title">画笔 · 颜色与粗细</div>
       <div class="draw-colors" role="group" aria-label="画笔颜色">
         ${INK_COLORS.map(([c, n]) => `<button class="draw-color-swatch${c.toLowerCase() === penColor.toLowerCase() ? ' selected' : ''}" type="button" data-color="${c}" style="background:${c}" aria-label="${n}" title="${n}"></button>`).join('')}
       </div>
       <label class="draw-setting">粗细<input id="fab-size" type="range" min="1" max="${PEN_LEVELS}" step="1" value="${penSize}"><output id="fab-size-v">${sizeText()}</output></label>`
    : kind === 'text'
    ? `<div class="fab-title">文字 · 字号</div>
       <label class="draw-setting">字号<input id="fab-text-size" type="range" min="${TEXT_MIN}" max="${TEXT_MAX}" step="2" value="${textSize}"><output id="fab-text-size-v">${textSize}</output></label>
       <div class="draw-colors" role="group" aria-label="文字颜色（与画笔同色）">
         ${INK_COLORS.map(([c, n]) => `<button class="draw-color-swatch${c.toLowerCase() === penColor.toLowerCase() ? ' selected' : ''}" type="button" data-color="${c}" style="background:${c}" aria-label="${n}" title="${n}"></button>`).join('')}
       </div>
       <p class="sub" style="margin:0">点按答题区落点写字，颜色与画笔一致，字号默认沿用上一次</p>`
    : `<div class="fab-title">橡皮 · 大小与笔迹操作</div>
       <label class="draw-setting">橡皮大小<input id="fab-erase" type="range" min="${ERASE_MIN}" max="${ERASE_MAX}" step="2" value="${eraseSize}"><output id="fab-erase-v">${eraseSize}</output></label>
       <div class="fab-row">
         <button class="btn sm ghost" id="fab-undo" type="button">↶ 撤销</button>
         <button class="btn sm ghost" id="fab-redo" type="button">↷ 回退</button>
       </div>
       <p class="sub" style="margin:0">橡皮与画笔尺寸分开记录，互不影响</p>`;
  const closePanel = () => {
    if (!panel) return;
    panel.hidden = true; panel.innerHTML = ''; panelKind = '';
    if (window.__kgFabOutside) { document.removeEventListener('pointerdown', window.__kgFabOutside, true); window.__kgFabOutside = null; }
  };
  const openPanel = kind => {
    if (!panel) return;
    if (panelKind === kind && !panel.hidden) { closePanel(); return; }
    if (window.__kgFabOutside) { document.removeEventListener('pointerdown', window.__kgFabOutside, true); window.__kgFabOutside = null; }
    panelKind = kind;
    panel.innerHTML = panelHtml(kind);
    panel.hidden = false;
    if (kind === 'pen') {
      bindSwatches(panel); paintSwatches();
      const fs = document.getElementById('fab-size'), fv = document.getElementById('fab-size-v');
      if (fs) fs.oninput = () => { applySize(fs.value); if (fv) fv.value = sizeText(); };
    } else if (kind === 'text') {
      bindSwatches(panel); paintSwatches();
      const ts = document.getElementById('fab-text-size'), tv = document.getElementById('fab-text-size-v');
      if (ts) ts.oninput = () => { applyTextSize(ts.value); if (tv) tv.value = textSize; };
    } else {
      const u = document.getElementById('fab-undo'), r = document.getElementById('fab-redo');
      if (u) u.onclick = doUndo;
      if (r) r.onclick = doRedo;
      const fe = document.getElementById('fab-erase'), fv = document.getElementById('fab-erase-v');
      if (fe) fe.oninput = () => { applyErase(fe.value); if (fv) fv.value = eraseSize; };
      refreshUndoBtns();
    }
    setTimeout(() => {
      const h = e => { if (e.target && e.target.closest && e.target.closest('#draw-fab')) return; closePanel(); };
      window.__kgFabOutside = h;
      document.addEventListener('pointerdown', h, true);
    }, 0);
  };
  const bindHold = (btn, onTap, onHold) => {
    if (!btn) return;
    let timer = null, fired = false;
    const cancel = () => { if (timer) { clearTimeout(timer); timer = null; } };
    btn.addEventListener('pointerdown', e => {
      e.preventDefault(); fired = false;
      try { btn.setPointerCapture(e.pointerId); } catch (x) { }
      timer = setTimeout(() => {
        timer = null; fired = true;
        try { if (navigator.vibrate) navigator.vibrate(15); } catch (x) { }
        onHold();
      }, 360);
    });
    btn.addEventListener('pointerup', () => { cancel(); if (!fired) onTap(); });
    btn.addEventListener('pointercancel', cancel);
    btn.addEventListener('contextmenu', e => e.preventDefault());
  };
  bindHold(fabPen,
    () => { if (viewport.classList.contains('drawing') && tool === 'pen') setDrawing(false); else setDrawing(true, 'pen'); },
    () => { setDrawing(true, 'pen'); openPanel('pen'); });
  bindHold(fabEraser,
    () => { if (viewport.classList.contains('drawing') && tool === 'eraser') setDrawing(false); else setDrawing(true, 'eraser'); },
    () => { setDrawing(true, 'eraser'); openPanel('eraser'); });
  bindHold(fabText,
    () => { if (viewport.classList.contains('drawing') && tool === 'text') setDrawing(false); else setDrawing(true, 'text'); },
    () => { setDrawing(true, 'text'); openPanel('text'); });

  /* 绘制 */
  const point = e => { const r = canvas.getBoundingClientRect(); return { x: (e.clientX - r.left) * canvas.width / r.width, y: (e.clientY - r.top) * canvas.height / r.height }; };
  const snapshot = () => {
    undo.push(ctx.getImageData(0, 0, canvas.width, canvas.height));
    if (undo.length > 30) undo.shift();
    redo.length = 0; refreshUndoBtns();
  };
  let lastStrokeTs = 0, strokeLive = false, penPrev = null;
  /* 平滑落笔：以上一点当控制点、两点中点当终点画二次曲线，每段画完立刻重开路径。
     既消掉了快速划动时的折线感，也不会反复重描同一条路径把笔画边缘越描越毛。 */
  const paint = p => {
    if (!penPrev) {
      penPrev = p; ctx.lineTo(p.x, p.y); ctx.stroke();
      lastStrokeTs = Date.now(); return;
    }
    const mx = (penPrev.x + p.x) / 2, my = (penPrev.y + p.y) / 2;
    ctx.quadraticCurveTo(penPrev.x, penPrev.y, mx, my);
    ctx.stroke();
    ctx.beginPath(); ctx.moveTo(mx, my);
    penPrev = p; lastStrokeTs = Date.now();
  };

  /* ---------- 文字标注（可再编辑 / 单独删除） ----------
     文字不再烧进画布位图：每条文字是一份独立记录（内容 / 位置 / 字号 / 颜色），
     以纸张上的 DOM 浮层呈现。所以「T 文字」模式下点一下旧文字就能选中：
     再点一次改内容，Delete / Backspace 或右上角 × 删掉这一条，删掉不伤底下的手写笔迹。
     字号与颜色记在本地，下次落笔沿用上一次；编辑时滚轮直接调字号。 */
  const textEls = new Map();            // id -> DOM（仅用于命中与样式，数据以 qidTexts 为准）
  let textSel = null;                   // 当前选中的文字 id
  const qidTexts = () => {
    const s = textStore();
    if (!Array.isArray(s[qid0])) s[qid0] = [];
    return s[qid0];
  };
  const textById = id => qidTexts().find(x => x.id === id) || null;
  const textNewId = () => 't' + Date.now().toString(36) + Math.random().toString(36).slice(2, 6);

  const layoutTextEl = (el, it) => {
    el.style.left = it.x + 'px';
    el.style.top = it.y + 'px';
    el.style.fontSize = it.s + 'px';
    el.style.color = it.c;
    el.style.maxWidth = Math.max(48, sheet.clientWidth - it.x - 8) + 'px';   // 写到纸边自动折行
  };
  const paintSelection = () => textEls.forEach((el, id) => el.classList.toggle('selected', id === textSel));
  const selectText = id => {
    const next = id || null;
    if (textSel === next) { paintSelection(); return; }
    textSel = next; paintSelection();
    if (textSel) flashHint('已选中文字 · Delete 删除 · 再点一次重新编辑');
  };
  function resizeSelectedText() {
    if (!textSel) return;
    const it = textById(textSel), el = textEls.get(textSel);
    if (!it || !el) return;
    it.s = textSize; layoutTextEl(el, it); saveInkStore();
  }
  function repaintSelectedText() {
    if (!textSel) return;
    const it = textById(textSel), el = textEls.get(textSel);
    if (!it || !el) return;
    it.c = penColor; el.style.color = penColor; saveInkStore();
  }
  function removeText(id) {
    const arr = qidTexts();
    const i = arr.findIndex(x => x.id === id);
    if (i < 0) return false;
    arr.splice(i, 1);
    const el = textEls.get(id);
    if (el) el.remove();
    textEls.delete(id);
    if (textSel === id) textSel = null;
    paintSelection(); saveInkStore(); kgMarkInk();
    flashHint('已删除这条文字标注');
    return true;
  }
  const textBodyOf = el => el && el.querySelector('.ink-text-body');
  const mountText = it => {
    const el = document.createElement('div');
    el.className = 'ink-text-item';
    el.dataset.inkId = it.id;
    const body = document.createElement('span');
    body.className = 'ink-text-body';
    body.textContent = it.t;
    el.appendChild(body);
    const del = document.createElement('button');       // 触屏没有 Delete 键，给一个 × 兜底
    del.className = 'ink-text-del';
    del.type = 'button';
    del.textContent = '×';
    del.setAttribute('aria-label', '删除这条文字标注');
    del.addEventListener('pointerdown', e => { e.preventDefault(); e.stopPropagation(); removeText(it.id); });
    el.appendChild(del);
    layoutTextEl(el, it);
    el.addEventListener('pointerdown', e => {          // 文字模式下点选旧文字：别穿到画布上另起一段
      if (!viewport.classList.contains('drawing') || tool !== 'text') return;
      e.preventDefault(); e.stopPropagation();
      if (textSel === it.id) openTextEditor({ x: it.x, y: it.y }, it);   // 再点一次 → 改内容
      else selectText(it.id);                                            // 先选中
    });
    el.addEventListener('dblclick', e => e.stopPropagation());
    el.addEventListener('contextmenu', e => { if (tool === 'text') e.preventDefault(); });
    sheet.appendChild(el);
    textEls.set(it.id, el);
    return el;
  };
  const renderTexts = () => {
    textEls.forEach(el => { try { el.remove(); } catch (e) { } });
    textEls.clear(); textSel = null;
    (textStore()[qid0] || []).forEach(mountText);
  };

  /* 纸张宽度变化（换阅读宽度 / 窗口缩放）时重排文字折行宽度，别让字跑出纸外 */
  if (window.__kgTextRO) { try { window.__kgTextRO.disconnect(); } catch (e) { } }
  try {
    window.__kgTextRO = new ResizeObserver(() => {
      textEls.forEach((el, id) => { const it = textById(id); if (it) layoutTextEl(el, it); });
    });
    window.__kgTextRO.observe(sheet);
  } catch (e) { }

  function closeTextEditor(cancel) {
    const cur = textEdit;
    if (!cur) return;
    textEdit = null;
    const raw = String(cur.el.innerText || '').replace(/\u200b/g, '').replace(/\r/g, '');
    const txt = raw.split('\n').map(s => s.replace(/[ \t]+$/g, '')).join('\n').replace(/^\n+|\n+$/g, '');
    try { cur.el.remove(); } catch (e) { }
    viewport.classList.remove('text-editing');
    const host = cur.item ? textEls.get(cur.item.id) : null;
    if (host) host.style.visibility = '';          // 编辑期间临时藏起来的原文字放回来
    if (cancel) return;
    if (cur.item) {                                // 改已有文字
      if (!txt.trim()) { removeText(cur.item.id); return; }   // 内容清空 = 删掉这条
      cur.item.t = txt; cur.item.s = textSize; cur.item.c = penColor;
      if (host) { const b = textBodyOf(host); if (b) b.textContent = txt; layoutTextEl(host, cur.item); }
      saveInkStore(); kgMarkInk();
      return;
    }
    if (!txt.trim()) return;
    const it = { id: textNewId(), t: txt, x: cur.x, y: cur.y, s: textSize, c: penColor };
    qidTexts().push(it);
    mountText(it);
    saveInkStore(); kgMarkInk();                   // 立刻落盘，切题 / 刷新都不丢
  }

  function openTextEditor(p, item) {
    if (!p) return;
    closeTextEditor(false);              // 上一个框先落笔，别把两段文字叠在一起
    if (item) {                          // 改旧文字：字号/颜色跟着这条走
      selectText(null);
      textSize = item.s; penColor = item.c; saveInkState(); syncUi();
    }
    const el = document.createElement('div');
    el.className = 'ink-text-editor';
    el.contentEditable = 'true';
    el.spellcheck = false;
    el.setAttribute('role', 'textbox');
    el.setAttribute('aria-label', '文字标注：输入内容，回车确认，Esc 取消，滚轮调字号');
    el.style.left = p.x + 'px';
    el.style.top = p.y + 'px';
    el.style.maxWidth = Math.max(48, sheet.clientWidth - p.x - 8) + 'px';
    el.style.fontSize = textSize + 'px';
    el.style.color = penColor;
    if (item) el.textContent = item.t;
    sheet.appendChild(el);
    textEdit = { el, x: p.x, y: p.y, item: item || null };
    if (item) { const host = textEls.get(item.id); if (host) host.style.visibility = 'hidden'; }
    viewport.classList.add('text-editing');
    try { el.focus({ preventScroll: true }); } catch (x) { el.focus(); }
    if (item) {
      try {                                        // 光标放到末尾，方便直接接着改
        const r = document.createRange(); r.selectNodeContents(el); r.collapse(false);
        const s = window.getSelection(); s.removeAllRanges(); s.addRange(r);
      } catch (x) { }
    }
    el.addEventListener('keydown', e => {
      e.stopPropagation();
      if (e.key === 'Escape') { e.preventDefault(); closeTextEditor(true); }
      else if (e.key === 'Delete' && item && !String(el.innerText || '').replace(/\u200b/g, '').trim()) {
        e.preventDefault(); closeTextEditor(true); removeText(item.id);   // 编辑空框按 Delete = 删掉整条
      }
      else if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); closeTextEditor(false); }
    });
    el.addEventListener('wheel', e => {          // 滚轮调字号：不缩放页面，记进本地
      e.preventDefault(); e.stopPropagation();
      applyTextSize(textSize + (e.deltaY < 0 ? 2 : -2));
      flashHint(`字号 ${textSize}px · Enter 确认`);
    }, { passive: false });
    el.addEventListener('blur', () => closeTextEditor(false));
    el.addEventListener('paste', e => {          // 只收纯文本，别把外部样式带进画布
      e.preventDefault();
      const t = (e.clipboardData && e.clipboardData.getData('text/plain')) || '';
      if (t) { try { document.execCommand('insertText', false, t.replace(/\r/g, '')); } catch (x) { } }
    });
    flashHint(item ? '修改文字 · Enter 确认 · Esc 取消 · 清空内容即删除'
      : `字号 ${textSize}px · Enter 确认 · Esc 取消 · 滚轮 调字号`);
  }

  /* 选中文字后：Delete / Backspace 删掉整条，其余按键不再透给「按 A/B/C/D 作答」；
     正在输入框里打字时全部交给输入框自己处理。 */
  const onTextKey = e => {
    if (!textSel) return;
    if (e.ctrlKey || e.metaKey || e.altKey || e.isComposing || e.keyCode === 229) return;
    const t = e.target;
    if (t && (t.isContentEditable || t.tagName === 'INPUT' || t.tagName === 'TEXTAREA')) return;
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); selectText(null); return; }
    if (e.key === 'Delete' || e.key === 'Backspace') {
      if (!textById(textSel)) { textSel = null; paintSelection(); return; }
      e.preventDefault(); e.stopPropagation();
      removeText(textSel);
      return;
    }
    e.stopPropagation();                 // 选中状态下的普通按键不再当作答快捷键
  };
  if (window.__kgTextKey) { try { document.removeEventListener('keydown', window.__kgTextKey, true); } catch (e) { } }
  window.__kgTextKey = onTextKey;
  document.addEventListener('keydown', onTextKey, true);

  renderTexts();                          // 切回本题 / 刷新后把已写的文字接回来

  /* 左键双击画布落点写字（刚画完一笔时不抢，避免连笔误触） */
  canvas.addEventListener('dblclick', e => {
    if (!viewport.classList.contains('drawing')) return;
    if (Date.now() - lastStrokeTs < 600) return;
    e.preventDefault();
    openTextEditor(point(e));
  });
  /* 鼠标模式（没开画笔）下双击答题纸空白处也能写字；双击正文/材料仍按浏览器选词处理 */
  sheet.addEventListener('dblclick', e => {
    if (viewport.classList.contains('drawing')) return;              // 画笔模式交给画布
    const t = e.target;
    if (!t || !t.closest) return;
    if (t.closest('.ink-text-editor') || t.closest('.ink-text-item') || t.closest('span.kg-ul')) return;
    if (t.closest('button, a, input, select, textarea, .opt, .grade, .rev-rate, .qtool')) return;
    if (t.closest('.stem, .material, .askmodel, .qhead')) return;    // 正文里的双击 = 选词
    if (!t.closest('.answer-sheet')) return;
    e.preventDefault();
    const sel = window.getSelection();
    if (sel) { try { sel.removeAllRanges(); } catch (x) { } }
    openTextEditor(point(e));
  });

  /* 工具条提示条：右键快捷操作后短暂反馈 */
  const hintEl = document.getElementById('draw-hint');
  const HINT_DEFAULT = '框选自动划线 · 双击写文字 · 文字模式下点已写的字可改可删';
  let hintTimer = null;
  const flashHint = txt => {
    if (!hintEl) return;
    hintEl.textContent = txt; hintEl.classList.add('flash');
    clearTimeout(hintTimer);
    hintTimer = setTimeout(() => { hintEl.textContent = HINT_DEFAULT; hintEl.classList.remove('flash'); }, 1600);
  };

  viewport.addEventListener('wheel', e => {
    if (!viewport.classList.contains('zoom-enabled')) return;
    e.preventDefault();
    // 右键快捷开启时，滚轮用于调整当前工具尺寸；按住 Ctrl/⌘ 才缩放画布
    if (getRmouse() && !e.ctrlKey && !e.metaKey) {
      if (tool === 'eraser') { applyErase(eraseSize + (e.deltaY < 0 ? 4 : -4)); flashHint(`橡皮 ${eraseSize}px`); }
      else { applySize(penSize + (e.deltaY < 0 ? 1 : -1)); flashHint(`画笔 ${sizeText()} · ${penW(penSize)}px`); }
      syncUi(); return;
    }
    const r = viewport.getBoundingClientRect(); setZoom(scale * (e.deltaY < 0 ? 1.1 : .9), e.clientX - r.left, e.clientY - r.top);
  }, { passive: false });

  /* PC 右键快捷：单击 画笔↔鼠标，双击 橡皮，滚轮 调粗细 */
  let rTimer = null, rLastDown = 0;
  const rmouseOn = () => getRmouse() && window.matchMedia('(pointer: fine)').matches;
  viewport.addEventListener('contextmenu', e => { if (rmouseOn()) e.preventDefault(); });
  viewport.addEventListener('pointerdown', e => {
    if (e.button !== 2 || !rmouseOn()) return;
    e.preventDefault();
    const now = Date.now();
    if (rTimer && now - rLastDown < 340) {              // 右键双击 → 切到橡皮
      clearTimeout(rTimer); rTimer = null; rLastDown = 0;
      setDrawing(true, 'eraser'); flashHint(`橡皮 ${eraseSize}px · 滚轮调大小`);
      return;
    }
    rLastDown = now;
    if (rTimer) clearTimeout(rTimer);
    rTimer = setTimeout(() => {                          // 右键单击 → 画笔 / 鼠标 来回切
      rTimer = null; rLastDown = 0;
      if (viewport.classList.contains('drawing') && tool === 'pen') { setDrawing(false); flashHint('已切回鼠标（可正常选字）'); }
      else { setDrawing(true, 'pen'); flashHint(`画笔 ${sizeText()} · 滚轮调粗细`); }
    }, 300);
  });

  viewport.addEventListener('pointerdown', e => {
    if (!viewport.classList.contains('zoom-enabled')) return;
    if (e.button !== 0 && e.pointerType === 'mouse') return;   // 右键/中键不落笔
    if (e.target && e.target.closest && e.target.closest('.ink-text-editor, .ink-text-item')) return;   // 文字框内点选/挪光标
    if (panel && !panel.hidden) closePanel();
    if (textEdit) closeTextEditor(false);                      // 点画布别处：先把上一段文字落笔
    pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (pointers.size === 2) { drawing = false; const a = [...pointers.values()]; pinch = { dist: Math.hypot(a[1].x - a[0].x, a[1].y - a[0].y), scale }; return; }
    // 鼠标在非画笔模式下拖动 = 框选文字（用于自动划线），不要顺带滚动页面
    if (!viewport.classList.contains('drawing')) { if (e.pointerType !== 'mouse') panPoint = { x: e.clientX, y: e.clientY, left: viewport.scrollLeft, top: viewport.scrollTop }; return; }
    if (tool === 'text') { e.preventDefault(); selectText(null); openTextEditor(point(e)); return; }   // 文字模式：空白处单击落点写字
    e.preventDefault(); const p = point(e); strokeLive = false; penPrev = null; ctx.beginPath(); ctx.moveTo(p.x, p.y);
    ctx.lineWidth = strokeW(); ctx.lineCap = 'round'; ctx.lineJoin = 'round';
    ctx.globalCompositeOperation = tool === 'eraser' ? 'destination-out' : 'source-over';
    ctx.strokeStyle = penColor;
    drawing = true; inked = true;
    kgMarkInk();                          // 落笔 / 擦除也是一次划线动作，随后的点击不当作答
  });
  viewport.addEventListener('pointermove', e => {
    if (!viewport.classList.contains('zoom-enabled') || !pointers.has(e.pointerId)) return;
    pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (pointers.size === 2) { const a = [...pointers.values()], d = Math.hypot(a[1].x - a[0].x, a[1].y - a[0].y); if (pinch) { const r = viewport.getBoundingClientRect(); setZoom(pinch.scale * d / pinch.dist, (a[0].x + a[1].x) / 2 - r.left, (a[0].y + a[1].y) / 2 - r.top); } return; }
    if (panPoint && !drawing) { viewport.scrollLeft = panPoint.left - (e.clientX - panPoint.x); viewport.scrollTop = panPoint.top - (e.clientY - panPoint.y); return; }
    if (drawing) {
      e.preventDefault();
      if (!strokeLive) { snapshot(); strokeLive = true; }     // 真正落墨时才记撤销点，双击写字不污染撤销栈
      paint(point(e));
    }
  });
  const end = e => {
    pointers.delete(e.pointerId);
    if (drawing) {
      if (penPrev) { ctx.lineTo(penPrev.x, penPrev.y); ctx.stroke(); }   // 补上收笔的最后一小段
      ctx.beginPath();                                                   // 结束这一笔，别接到下一笔的起点
      ctx.globalCompositeOperation = 'source-over';
      drawing = false; strokeLive = false; penPrev = null; kgMarkInk();
    }
    if (!pointers.size) panPoint = null;
    if (pointers.size < 2) pinch = null;
  };
  viewport.addEventListener('pointerup', end);
  viewport.addEventListener('pointercancel', end);

  syncUi();
}

/* ---------- 作答手势守卫 ----------
   划线（框选自动划线 / 画笔 / 双击清除）本质都是「拖拽或选中文字」。只有干净的一次点按
   才允许作答：否则先答后对模式会在 220ms 后自动跳到下一题，看起来就像程序自己选了答案。
   判定放在 document 捕获阶段，并用 pointer + touch 双轨记录，
   避免个别浏览器在拖动选字时不派发 pointermove 而漏判。 */
const KG_GEST = { x: 0, y: 0, downTs: 0, maxDist: 0, inked: false, selTs: 0, selClearedTs: 0, upTs: 0, active: false, hadSel: false };
window.__kgGest = KG_GEST;

/* 划线动作统一打点：划线、清除划线、画笔落笔/抬笔都算 */
function kgMarkInk() {
  KG_GEST.inked = true;
  window.__kgInkTs = Date.now();
}

/* 当前选中的文字是否落在输入框 / 笔记框里：那里的选字是编辑行为，
   不能算「划线」，否则选一段笔记再点选项会被当成误触吞掉。 */
function kgSelInField() {
  const sel = window.getSelection();
  if (!sel || !sel.anchorNode) return false;
  const n = sel.anchorNode;
  const el = n.nodeType === 3 ? n.parentNode : n;
  return !!(el && el.closest && el.closest('textarea, input, [contenteditable="true"], .ink-text-editor'));
}

/* 本次手势是否「不可信」（拖拽过 / 选过字 / 划过线） */
function kgSuspect() {
  const g = KG_GEST;
  if (g.maxDist > 6) return true;                      // 拖拽过，含拖出去又拖回原位
  if (g.inked) return true;                             // 本次按下期间划过线
  if (g.hadSel) return true;                            // 按下时页面上还端着选区：这一下只是把选区收掉
  if (g.selTs && g.selTs >= g.downTs) return true;       // 本次按下期间选过字（划线失败也拦）
  // 手机长按选字后点别处关闭选择浮层：这次点击会先把选区折叠掉，
  // 看着像「没选中文字的正常点击」，实则是选字手势的收尾，拦一次。
  if (g.selTs > (g.selClearedTs || 0) && Date.now() - g.selTs < 900) return true;
  const sel = window.getSelection();
  if (sel && !sel.isCollapsed && String(sel).trim() && !kgSelInField()) return true;   // 选区还端着
  return false;
}

let _kgGestStartTs = 0;
function initGestureGuard() {
  if (window.__kgGestReady) return;
  window.__kgGestReady = true;
  const start = (x, y) => {
    const now = Date.now();
    // 同一次按下会先后派发 pointerdown / touchstart，别把中间打好的划线标记冲掉
    if (KG_GEST.active && now - _kgGestStartTs < 60) return;
    _kgGestStartTs = now;
    KG_GEST.x = x; KG_GEST.y = y; KG_GEST.downTs = now;
    KG_GEST.maxDist = 0; KG_GEST.inked = false; KG_GEST.active = true;
    // 按下瞬间先看一眼选区：浏览器会在 mousedown 的默认动作里把选区折叠掉，
    // 等 click 阶段再查就查不到了，于是「划完线点一下选项」会被误当成作答。
    const s0 = window.getSelection();
    KG_GEST.hadSel = !!(s0 && !s0.isCollapsed && String(s0).trim()) && !kgSelInField();
  };
  const move = (x, y) => {
    if (!KG_GEST.active) return;
    const d = Math.hypot(x - KG_GEST.x, y - KG_GEST.y);
    if (d > KG_GEST.maxDist) KG_GEST.maxDist = d;
  };
  const end = () => { KG_GEST.active = false; KG_GEST.upTs = Date.now(); };
  document.addEventListener('pointerdown', e => start(e.clientX, e.clientY), true);
  document.addEventListener('pointermove', e => move(e.clientX, e.clientY), true);
  document.addEventListener('pointerup', end, true);
  document.addEventListener('pointercancel', end, true);
  document.addEventListener('touchstart', e => { if (e.touches.length === 1) start(e.touches[0].clientX, e.touches[0].clientY); }, true);
  document.addEventListener('touchmove', e => { if (e.touches.length === 1) move(e.touches[0].clientX, e.touches[0].clientY); }, true);
  // 选区一旦变成「非空」，立刻记时间：这是划线的第一信号，比划线上屏更早
  document.addEventListener('selectionchange', () => {
    const sel = window.getSelection();
    if (!sel || sel.isCollapsed || !String(sel).trim()) return;
    if (kgSelInField()) return;          // 备注框 / 输入框里的选字是编辑，不是划线
    KG_GEST.selTs = Date.now();
  });
}

/* 选项点击守卫：拖拽选字 / 划线之后的「点击」都不触发作答，避免误选答案 */
function bindPick(el, fn) {
  el.addEventListener('click', e => {
    // 以前 detail===0 直接放行（为了保住键盘 Enter/Space 作答），
    // 但个别环境下拖拽选字后补发的 click 也是 detail=0，等于给误选留了后门；
    // 键盘触发时手势字段都是干净的，kgSuspect 自然返回 false，无障碍操作不受影响。
    if (kgSuspect()) { e.preventDefault(); e.stopPropagation(); return; }
    fn(e);
  });
  el.addEventListener('keydown', e => {
    if (e.target !== el || document.activeElement !== el || !el.matches('[role="button"][tabindex="0"]')) return;
    if (e.key !== 'Enter' && e.key !== ' ' && e.key !== 'Spacebar') return;
    if (e.isComposing || e.keyCode === 229 || e.altKey || e.ctrlKey || e.metaKey) return;
    e.stopPropagation();
    if (e.shiftKey) return;
    e.preventDefault();
    if (!e.repeat) fn(e);
  });
}

/* 正确选项判定：优先用选项上的 is_answer；部分新卷该标记缺失/错位时按标准答案字母兜底 */
function optIsAnswer(o, answer) {
  if (o && o.is_answer) return true;
  const a = String(answer || '').trim().toUpperCase();
  return /^[A-F]$/.test(a) && String((o && o.key) || '').trim().toUpperCase() === a;
}

function renderOptions() {
  const S = state.session, c = S.queue[S.idx], box = document.getElementById('opts');
  const rev = S.full;
  const opts = rev ? rev.options : c.options;
  const ansKey = (rev && rev.answer) || (c && c.answer) || '';
  const answerable = !isRev(S);
  if (isDeferred(S)) {
    // 先答后对：只标记所选项，不显示对错；可随时改选
    const picked = S.answers[c.id] || '';
    box.innerHTML = (c.options && c.options.length) ? `<div class="opts">` + c.options.map(o => `
      <div class="opt ${picked === o.key ? 'sel' : ''}" data-key="${o.key}" role="button" tabindex="0" aria-pressed="${picked === o.key}">
        <span class="k">${o.key}</span><span class="body">${optBody(o)}</span>
        ${picked === o.key ? '<span class="opt-picked">已选</span>' : ''}
      </div>`).join('') + `</div>` : '';
    box.querySelectorAll('.opt').forEach(el => bindPick(el, () => deferredChoose(el.dataset.key)));
    renderDeferredAct();
    return;
  }
  if (!opts || !opts.length) { box.innerHTML = ''; }
  else if (!answerable && S.phase === 'question') {
    // 复习：选项直接展开（2026-11-25 用户要求去掉折叠，默认为展开），点选项或按 A-D 作答
    box.innerHTML = `
      <div class="opts rev-opts">` + opts.map(o => `
        <div class="opt" data-key="${o.key}" role="button" tabindex="0" aria-pressed="false">
          <span class="k">${o.key}</span><span class="body">${optBody(o)}</span>
        </div>`).join('') + `</div>
      <p class="sub rev-pick-tip">按 1 / 2 / 3 / 4 选 A / B / C / D · 作答后再按 1 / 2 / 3 / 4 选掌握程度，选完自动下一题</p>`;
    box.querySelectorAll('.opt').forEach(el => bindPick(el, () => revPick(el.dataset.key)));
  } else if (!answerable && S.phase === 'answer') {
    // 复习：正确项直接点亮；点过选项的，把选错的那一项也标红，一眼看出错在哪
    box.innerHTML = `<div class="opts">` + opts.map(o => {
      let cls = 'opt';
      if (optIsAnswer(o, ansKey)) cls += ' ans-key' + (S.chosen === o.key ? ' correct' : '');
      else if (S.chosen === o.key) cls += ' wrong';
      return `<div class="${cls}">
        <span class="k">${o.key}</span><span class="body">${optBody(o)}</span>
        ${optIsAnswer(o, ansKey) ? '<span class="ans-badge" style="color:var(--ok);font-weight:800">✔ 正确</span>'
          : (S.chosen === o.key ? '<span style="color:var(--bad);font-weight:800">✗ 你选</span>' : '')}
      </div>`;
    }).join('') + `</div>`;
  } else {
    box.innerHTML = `<div class="opts">` + opts.map(o => {
      let cls = 'opt';
      const ok = optIsAnswer(o, ansKey);
      if (S.phase === 'answer') {
        if (ok) cls += ' show-ans';
        if (S.chosen === o.key && !ok) cls += ' wrong';
        if (S.chosen === o.key && ok) cls += ' correct';
      }
      const clickable = (answerable && S.phase === 'question');
      return `<div class="${cls}" ${clickable ? `data-key="${o.key}"` : ''}>
        <span class="k">${o.key}</span><span class="body">${optBody(o)}</span>
        ${S.phase === 'answer' && ok ? '<span style="color:var(--ok);font-weight:800">✔ 正确</span>' : ''}
      </div>`;
    }).join('') + `</div>`;
    if (answerable && S.phase === 'question') {
      box.querySelectorAll('.opt').forEach(el => bindPick(el, () => { S.chosen = el.dataset.key; doReveal(); }));
    }
  }
  renderAct();
}

function renderAct() {
  const S = state.session; const act = document.getElementById('act'); if (!act) return;
  const c = S.queue[S.idx];
  const answerable = !isRev(S);
  if (!answerable) { renderRevAct(act, c); return; }   // 复习页有自己的作答流程，见 renderRevAct
  if (S.phase === 'question') {
    // 收藏是所有练习环节共用的长期标记。
    act.innerHTML = `<div class="qtools"><button class="qtool ${c.fav ? 'on' : ''}" id="t-fav">${c.fav ? '★ 已收藏' : '☆ 收藏'}</button></div><p class="sub" style="margin-top:14px">👆 点击上方选项作答</p>${noteBox(c)}`;
    bindNoteBox(act, c);
    bindQtools(act, c, c);
    return;
  }
  const f = S.full;
  const isRight = String(S.chosen || '').toUpperCase() === String(f.answer || '').toUpperCase();
  if (S._tallyId !== c.id) {   // 同一题重渲染不重复计数
    S._tallyId = c.id;
    S.tally.done++; if (isRight) S.tally.right++; else S.tally.wrong++;
  }
  act.innerHTML = `
    <div class="qtools">
      <button class="qtool ${f.fav ? 'on' : ''}" id="t-fav">${f.fav ? '★ 已收藏' : '☆ 收藏'}</button>
      <button class="qtool" id="t-detail">🔍 完整标注</button>
      <button class="qtool" id="t-push">📤 推题</button>
    </div>
    <div class="answer-line ${isRight ? 'right' : 'wrong'}">${isRight ? '✓ 答对了，正确答案 ' + esc(f.answer) : '✗ 答错了，正确答案是 ' + esc(f.answer) + '，你选了 ' + esc(S.chosen || '—')}${ansHistHtml(f, S.gid)}</div>
    ${noteBox(f)}
    ${revealHtml(f)}
    <div class="grade" id="grade-bar">
      <button class="g-again" data-g="1">忘记<small>1 · 完全没印象 · ${gradeDueLabel(1, c)}</small></button>
      <button class="g-hard" data-g="3">困难<small>2 · 想起来一点 · ${gradeDueLabel(3, c)}</small></button>
      <button class="g-good" data-g="4">一般<small>3 · 基本记得 · ${gradeDueLabel(4, c)}</small></button>
      <button class="g-easy" data-g="5">熟悉<small>4 · 很稳 · ${gradeDueLabel(5, c)}</small></button>
    </div>
    <p class="sub" id="rev-tip" style="margin-top:10px">按你的真实记忆强度自评（直接按键盘 1 / 2 / 3 / 4）。系统将据此计算下次复习间隔。</p>`;
  act.querySelectorAll('.grade button').forEach(b => b.onclick = () => doGrade(+b.dataset.g));
  bindNoteBox(act, f);
  bindQtools(act, c, f);
}

/* 复习页作答区。流程按用户 2026-11-25 的要求重排：
   题目 → 选项（可折叠）→ 选答案 → 答案 → 掌握程度 ① → 解析（可折叠）→ 掌握程度 ②
   · 选完选项不再自动定档，等用户自己选；选完档位即自动进入下一题
   · 解析只在作答后出现，且与选项各自折叠、互不影响
   · 掌握程度出现两次：不想看解析时用上面那条，看完长解析不用往回滚，用下面那条 */
function revRateBtns(card) {
  return `<button class="g-again" data-g="1">忘记<small>1 · 完全没印象 · <span class="due" data-due="1">${gradeDueLabel(1, card)}</span></small></button>
    <button class="g-hard" data-g="3">困难<small>2 · 想起来一点 · <span class="due" data-due="3">${gradeDueLabel(3, card)}</span></small></button>
    <button class="g-good" data-g="4">一般<small>3 · 基本记得 · <span class="due" data-due="4">${gradeDueLabel(4, card)}</span></small></button>
    <button class="g-easy" data-g="5">熟悉<small>4 · 很稳 · <span class="due" data-due="5">${gradeDueLabel(5, card)}</span></small></button>`;
}
function revRateHtml(slot, graded, card) {
  const tip = graded
    ? `已记为「${gradeLabel(graded)}」· 点其它档位可直接改`
    : (slot === 1 ? '按 1 / 2 / 3 / 4 选档位 · 选完自动进入下一题'
      : '看完解析再评 · 按 1 / 2 / 3 / 4 选档位后自动进入下一题');
  return `<div class="rev-rate-slot" data-slot="${slot}">
    <div class="rev-rate-head"><b>掌握程度</b><span class="sub" style="margin:0">${tip}</span></div>
    <div class="grade" id="grade-bar${slot === 2 ? '-2' : ''}">${revRateBtns(card)}</div>
  </div>`;
}
function renderRevAct(act, c) {
  const S = state.session;
  if (S.phase === 'question') {
    // 还没作答：只留一条「凭回忆直接自评」的快路；选项固定展开在题干下方
    act.innerHTML = `<div class="rev-rate">
        <div class="rev-rate-head">
          <b>这道题现在掌握得怎么样？</b>
          <span class="sub" style="margin:0">点上面的选项作答也行，凭回忆直接评也行</span>
        </div>
        <div class="grade" id="grade-bar">${revRateBtns(c)}</div>
        <p class="sub rev-rate-tip">不想看选项就点上面的档位直接评，评完自动进入下一题；键盘 1 / 2 / 3 / 4 现在用来选 A / B / C / D。想先核对答案，点下面的按钮或直接按 0。</p>
        <div class="row" style="margin-top:10px"><button class="btn ghost sm" id="btn-reveal" type="button">🙈 直接看答案与解析（按 0）</button></div>
      </div>${noteBox(c)}`;
    act.querySelectorAll('.grade button').forEach(b => b.onclick = () => doGrade(+b.dataset.g));
    const rv = document.getElementById('btn-reveal');
    if (rv) rv.onclick = doReveal;
    bindNoteBox(act, c);
    return;
  }
  // 已作答：选了选项，或者直接揭晓了答案
  const f = S.full || {};
  const picked = !!S.chosen;
  const rec = (S.rev || {})[c.id] || {};
  const graded = +rec.g || 0;
  const isRight = picked ? revAnsweredRight(S) : null;
  const ansLine = picked
    ? `<div class="answer-line ${isRight ? 'right' : 'wrong'}">${isRight
      ? '✓ 答对了，正确答案 ' + esc(f.answer)
      : '✗ 答错了，正确答案是 ' + esc(f.answer) + '，你选了 ' + esc(S.chosen)}${ansHistHtml(f, S.gid)}</div>`
    : `<div class="ans-open">
        <div class="answer-line ans-line" id="ans-line" title="悬停核对答案 · 点击揭晓">
          <span>正确答案：</span><b class="ans-secret">${esc(f.answer)}</b>${ansHistHtml(f, S.gid)}
          <span class="ans-peek-tip"><span class="tip-hover">🙈 悬停核对 · 按 0 揭晓</span><span class="tip-touch">🙈 点这一行揭晓答案</span></span>
        </div>
      </div>`;
  const anaOpen = !!S.revAnaOpen;
  act.innerHTML = `
    <div class="qtools">
      <button class="qtool ${f.fav ? 'on' : ''}" id="t-fav">${f.fav ? '★ 已收藏' : '☆ 收藏'}</button>
      <button class="qtool" id="t-detail">🔍 完整标注</button>
      <button class="qtool" id="t-push">📤 推题</button>
    </div>
    ${ansLine}
    ${revRateHtml(1, graded, c)}
    <div class="rev-ana">
      <button class="rev-fold" id="rev-ana-toggle" type="button" aria-expanded="${anaOpen}">
        <span class="rev-fold-ico">${anaOpen ? '▾' : '▸'}</span><b>解析</b>
        <small>${anaOpen ? '点这里收起' : '按 0 / 点这里展开'}</small>
      </button>
      <div class="rev-fold-body" id="rev-ana-body" ${anaOpen ? '' : 'hidden'}>
        ${revealHtml(f)}
        ${revRateHtml(2, graded, c)}
      </div>
    </div>
    ${noteBox(f)}`;
  act.querySelectorAll('.grade button').forEach(b => b.onclick = () => doGrade(+b.dataset.g));
  const tg = document.getElementById('rev-ana-toggle');
  if (tg) tg.onclick = () => toggleRevFold();
  // 答案已公开（选了选项，或直接揭晓）时，把正确项点亮：卷面要能看到对的是哪个
  const sheetEl = document.getElementById('answer-sheet');
  if (sheetEl) sheetEl.classList.toggle('ans-visible', picked || !!S.ansShown);
  if (!picked) bindAnsToggle();
  syncRevGrade();
  bindNoteBox(act, f);
  bindQtools(act, c, f);
}
/* 收藏 / 完整标注 / 推题：练习页与复习页共用一套绑定 */
function bindQtools(act, c, f) {
  const favB = document.getElementById('t-fav');
  if (favB) favB.onclick = async () => {
    if (favB.dataset.busy) return;                 // 连点只发一次
    favB.dataset.busy = '1';
    favB.disabled = true;
    const on = !(f.fav || c.fav);
    try {
      // 按服务端回来的真实状态渲染：本地取反 + 静默失败，是「点了没反应」的老原因
      const d = await POST('/api/fav', { id: c.id, on });
      const saved = (d && (d.fav || d.on)) ? 1 : 0;
      f.fav = saved;
      if (c !== f) c.fav = saved;
      const S = state.session;
      const q = S && S.queue && S.queue[S.idx];
      if (q && q.id === c.id) q.fav = saved;       // 翻回这一题仍然是 ★
      favB.classList.toggle('on', !!saved);
      favB.textContent = saved ? '★ 已收藏' : '☆ 收藏';
      refreshSide();
    } catch (error) {
      toast('收藏失败：' + (error.message || error));
    } finally {
      delete favB.dataset.busy;
      favB.disabled = false;
    }
  };
  const detailB = document.getElementById('t-detail');
  if (detailB) detailB.onclick = () => { location.hash = '#/detail?id=' + c.id; };
  const pushB = document.getElementById('t-push');
  if (pushB) pushB.onclick = () => openPushDialog(c.id, c.qid, (c.module || '') + (c.category ? ' · ' + c.category : ''));
}

/* 历史选择：正确答案旁边一行极简回顾（新 → 旧），只在真正揭晓答案后出现。
   gid 传当前这一组的组号：本组刚选的那个不算「历史」，要从列表里剔掉。 */
function ansHistHtml(card, gid) {
  const all = (card && card.choice_hist) || [];
  const list = all.filter(x => !gid || String(x.gid || '') !== String(gid));
  if (!list.length) return '';
  const shown = list.slice(0, 5);
  const more = list.length - shown.length;
  const tip = '以前这道题选过（新 → 旧）：' + list.map(x =>
    `${String(x.ts || '').replace('T', ' ').slice(5, 16)} 选 ${x.c}${x.ok ? ' 对' : ' 错'}`).join(' · ');
  const chips = shown.map(x => `<i class="${x.ok ? 'ok' : 'bad'}">${esc(x.c)}</i>`).join('<span class="sep">·</span>');
  return `<span class="ans-hist" title="${esc(tip)}">历史 ${chips}${more > 0 ? '<span class="sep">·</span><em>+' + more + '</em>' : ''}</span>`;
}

/* 复习模式：正确答案打码开关（V 键 / 点答案行共用），悬停由 CSS 临时揭开 */
function toggleAns(force) {
  const S = state.session; if (!S) return;
  S.ansShown = (force === undefined) ? !S.ansShown : !!force;
  const wrap = document.getElementById('ans-line');
  if (wrap) wrap.classList.toggle('ans-visible', !!S.ansShown);
  // 卷面跟着走：答案打码时连「✔ 正确 / 正确项描边」一起藏起来，别提前剧透
  const sheetEl = document.getElementById('answer-sheet');
  if (sheetEl) sheetEl.classList.toggle('ans-visible', !!S.ansShown);
}
function bindAnsToggle() {
  // 触屏没有 hover：点答案行也能展开/收起（PC 上悬停仍只是临时看一眼答案）
  const line = document.getElementById('ans-line');
  if (line) { line.onclick = () => toggleAns(); pickPeekTip(line); }
  toggleAns(!!state.session.ansShown);   // 重渲染时按当前状态复原（必须传布尔，undefined 会被当成「切换」）
}
/* 提示文案随输入方式切换：触屏/窄屏说「点这一行」，精确指针才说「悬停」。
   不单靠 CSS @media(hover)：无头模拟和部分安卓平板会把 hover 能力报错，导致手机上显示「悬停看答案」。 */
function pickPeekTip(line) {
  const hov = line.querySelector('.tip-hover'), tch = line.querySelector('.tip-touch');
  if (!hov || !tch) return;
  const touch = matchMedia('(hover:none)').matches || matchMedia('(pointer:coarse)').matches || innerWidth <= 640;
  hov.style.display = touch ? 'none' : '';
  tch.style.display = touch ? 'inline' : 'none';
}
function c2id() { return state.session.queue[state.session.idx].id; }

/* ---------- AI解析：结构化 JSON → 表格卡片 ----------
   数据来自 qdb.questions.ai_json，由 build_ai_analysis.py 生成。
   没有 ai_json 的题整块不出现，不影响旧题库。
   结构：{v, answer, summary, blocks:[{t,type,x|head+rows}]}
   type: text（默认） / table / steps / warn / note */
function aiCell(s) {
  const t = String(s == null ? '' : s);
  const body = esc(t).replace(/\n/g, '<br>');
  // 判断列首字符为勾/叉时整格上色，扫一眼就能看出哪个选项入选
  if (/^[✓✔]/.test(t)) return `<span class="ai-ok">${body}</span>`;
  if (/^[✗✘×]/.test(t)) return `<span class="ai-bad">${body}</span>`;
  return body;
}
function aiAnalysisHtml(ai) {
  if (!ai) return '';
  let o = ai;
  if (typeof ai === 'string') { try { o = JSON.parse(ai); } catch (e) { return ''; } }
  if (!o || typeof o !== 'object' || !Array.isArray(o.blocks) || !o.blocks.length) return '';
  const blocks = o.blocks.map(b => {
    if (!b || typeof b !== 'object') return '';
    const t = b.t ? `<h5 class="ai-h">${esc(b.t)}</h5>` : '';
    const type = b.type || 'text';
    if (type === 'table') {
      if (!Array.isArray(b.rows) || !b.rows.length) return '';
      const head = (b.head || []).map(h => `<th>${esc(h)}</th>`).join('');
      const rows = b.rows.map(r =>
        `<tr>${(r || []).map(c => `<td>${aiCell(c)}</td>`).join('')}</tr>`).join('');
      return `<div class="ai-block">${t}<div class="ai-tw"><table class="ai-tb"><thead><tr>${head}</tr></thead><tbody>${rows}</tbody></table></div></div>`;
    }
    if (type === 'steps' || type === 'warn') {
      const arr = Array.isArray(b.x) ? b.x : (b.x ? [b.x] : []);
      if (!arr.length) return '';
      const li = arr.map(s => `<li>${aiCell(s)}</li>`).join('');
      const cls = type === 'steps' ? 'ai-ol' : 'ai-warn';
      const tag = type === 'steps' ? 'ol' : 'ul';
      return `<div class="ai-block">${t}<${tag} class="${cls}">${li}</${tag}></div>`;
    }
    if (type === 'note') {
      if (!b.x) return '';
      return `<div class="ai-block">${t}<div class="ai-note">${aiCell(b.x)}</div></div>`;
    }
    if (!b.x) return '';
    return `<div class="ai-block">${t}<p class="ai-p">${aiCell(b.x)}</p></div>`;
  }).filter(Boolean).join('');
  if (!blocks) return '';
  const sum = o.summary ? `<div class="ai-sum">${aiCell(o.summary)}</div>` : '';
  return `<div class="sec ai"><h4>🤖 AI解析</h4>${sum}${blocks}</div>`;
}

/* 粉笔解析正文：先整体转义，再只还原白名单内的解析配图标记
   [[图:解析图/xxx.png]] → <figure class="fb-fig"><img></figure>，其余任何标签一律按文本显示 */
function fbTextHtml(s) {
  return esc(String(s == null ? '' : s)).replace(
    /\n?\[\[图:(解析图\/[A-Za-z0-9._-]+\.(?:png|jpg|webp))\]\]\n?/g,
    (m, p) => `<figure class="fb-fig"><img loading="lazy" src="/90-图片/${p}" alt="解析配图"></figure>`);
}

/* 解析区块：答题页与练习报告共用，保证两处展示一致 */
function revealHtml(f) {
  if (!f) return '';
  return `<div class="reveal">
      ${aiAnalysisHtml(f.ai)}
      ${f.fb ? `<div class="sec fenbi"><h4>粉笔解析${f.fb.rate ? `<span class="fb-meta">全站正确率 ${esc(f.fb.rate)}</span>` : ''}${f.fb.wrong ? `<span class="fb-meta">易错项 ${esc(f.fb.wrong)}</span>` : ''}</h4>${f.fb.changed ? '<p class="fb-note">题库原答案已按粉笔官方答案校正；下方 AI 解析为校正前推演，仅供参考。</p>' : ''}<div class="fb-text">${fbTextHtml(f.fb.analysis)}</div></div>` : ''}
      ${f.mother ? `<div class="sec mother"><h4>🧩 母题抽象</h4>${inlineMd(f.mother)}</div>` : ''}
      ${f.reasoning ? `<div class="sec"><h4>🔗 推理链</h4>${inlineMd(f.reasoning)}</div>` : ''}
      ${f.fastest ? `<div class="sec fastest"><h4>⚡ 最快解法</h4>${inlineMd(f.fastest)}</div>` : ''}
      ${f.pitfalls ? `<div class="sec pitfalls"><h4>⚠ 易错点</h4>${inlineMd(f.pitfalls)}</div>` : ''}
      ${f.analysis ? `<div class="sec"><h4>📘 官方解析</h4>${f.analysis}</div>` : ''}
      ${f.doubt ? `<div class="sec doubt"><h4>❓ 疑点待复核</h4>${inlineMd(f.doubt)}</div>` : ''}
      ${f.verified ? `<div class="sec verified">
        <h4>✅ 联网复核结论${f.verified.status === 'confirmed' ? '（官方答案确认无误）' : ''}</h4>
        <p>经权威来源核实，本题正确答案为 <b>${esc(f.verified.answer || '')}</b>。</p>
        ${f.verified.supplement ? `<p><b>补全的数据链</b>：${esc(f.verified.supplement)}</p>` : ''}
        ${f.verified.reasoning ? `<p>${esc(f.verified.reasoning)}</p>` : ''}
        ${f.verified.source_url ? `<p class="vsrc">来源：<a href="${esc(f.verified.source_url)}" target="_blank" rel="noopener">${esc(f.verified.source_name || '查看来源')}</a></p>` : ''}
      </div>` : ''}
    </div>`;
}

/* ---------- 先答后对模式：作答只记录，不揭示 ---------- */
function deferredChoose(key) {
  const S = state.session, c = S.queue[S.idx];
  if (!S || S.submitted) return;
  stopLimitTimer();
  const firstPick = !S.answers[c.id];
  S.answers[c.id] = key;
  S.spent[c.id] = qElapsed(S);     // 本题用时是「累计值」，直接覆盖而不是累加（回看不会重复计数）
  clockStartQ(S);
  saveSession();
  renderOptions();
  // 选择即落库：中途退出也能在「今日回溯」里看到做到哪一题、选了什么。
  // 交卷时再整组写一次（含未改选的题与最终判定），以那时的状态为准。
  markPractice(S, [{ qid: c.qid, choice: key, correct: 0, timeout: 0, ms: Math.round(S.spent[c.id] || 0), pos: S.idx + 1 }]);
  // 首次作答自动进入下一题（改选不跳题；最后一题停留，等待交卷）
  if (firstPick && S.idx < S.queue.length - 1) setTimeout(() => {
    if (state.session !== S || S.submitted) return;
    if (kgSuspect()) return;      // 这 220ms 内用户又开始划字了：留在本题，别莫名其妙跳走
    deferredGoto(S.idx + 1);
  }, 220);
}
function deferredGoto(i) {
  const S = state.session; if (!S || i < 0 || i >= S.queue.length) return;
  const cur = S.queue[S.idx];
  if (cur) S.spent[cur.id] = Math.max(S.spent[cur.id] || 0, qElapsed(S));
  S.idx = i; renderCard(); saveSession();
}
function deferredTimeout() {
  const S = state.session, c = S.queue[S.idx];
  if (!S || !c) return;
  S.spent[c.id] = qElapsed(S);
  S.timeouts = S.timeouts || {}; S.timeouts[c.id] = 1;
  if (S.idx < S.queue.length - 1) deferredGoto(S.idx + 1); else renderOptions();
}
function renderDeferredAct() {
  const S = state.session, act = document.getElementById('act'); if (!act) return;
  const n = S.queue.length, done = S.queue.filter(c => S.answers[c.id]).length;
  const last = S.idx >= n - 1;
  act.innerHTML = `
    <div class="sheet-card">
      <div class="sheet-card-head"><b>答题卡</b><span class="sub" style="margin:0">已答 ${done} / ${n} · 交卷前不显示对错</span></div>
      <div class="exam-nav">${S.queue.map((c, i) => `<button type="button" class="exam-dot ${S.answers[c.id] ? 'answered' : ''} ${i === S.idx ? 'cur' : ''}" data-i="${i}">${i + 1}</button>`).join('')}</div>
    </div>
    <div class="row deferred-nav">
      <button class="btn ghost" id="dq-prev" ${S.idx === 0 ? 'disabled' : ''}>← 上一题</button>
      <div class="row">
        ${last ? '' : `<button class="btn" id="dq-next">下一题 →</button>`}
        <button class="btn ok" id="dq-submit">✅ 交卷并查看报告</button>
      </div>
    </div>${noteBox(S.queue[S.idx])}`;
  bindNoteBox(act, S.queue[S.idx]);
  act.querySelectorAll('.exam-dot').forEach(b => b.onclick = () => deferredGoto(+b.dataset.i));
  document.getElementById('dq-prev').onclick = () => deferredGoto(S.idx - 1);
  const nx = document.getElementById('dq-next'); if (nx) nx.onclick = () => deferredGoto(S.idx + 1);
  document.getElementById('dq-submit').onclick = () => deferredSubmit(false);
}

/* 交卷：批量取答案判分 → 写入记忆曲线（对→一般 / 错或未答→忘记）→ 生成报告
   学习/练习提前交卷时：未作答的题自动退回题库，报告与统计只算做完的题；模考保持原口径。 */
async function deferredSubmit(force) {
  const S = state.session; if (!S || S.submitted) return;
  const isExam = S.mode === 'exam';
  const doneQueue = S.queue.filter(c => S.answers[c.id]);
  const unansweredQueue = S.queue.filter(c => !S.answers[c.id]);
  const unanswered = unansweredQueue.length;
  if (!isExam && !doneQueue.length) {
    alert('还没有作答任何题目。先做几题再交卷；不想做了可以点右上角「放弃」。');
    return;
  }
  if (!force && unanswered) {
    const tip = isExam
      ? `还有 ${unanswered} 题未作答。未作答的题只记为「未答」，不计入正确率，也不会进入复习计划。确定交卷吗？`
      : `还有 ${unanswered} 题未作答。未作答的 ${unanswered} 题会自动退回题库，不计入本组题数、正确率与学习记录；本次只统计已作答的 ${doneQueue.length} 题。确定交卷吗？`;
    if (!confirm(tip)) return;
  }
  stopLimitTimer();
  const cur = S.queue[S.idx];
  if (cur) S.spent[cur.id] = Math.max(S.spent[cur.id] || 0, qElapsed(S));
  S.submitted = true;
  stopExamCountdown();
  captureInk();                       // 交卷即本组结束，笔迹随之清除
  loading('判分中…');
  // 学习/练习只给已作答的题判分与出报告；模考仍覆盖整卷（未答按未答展示）。
  const targetQueue = isExam ? S.queue : doneQueue;
  try {
    // 逐题解析要整份卡片。模考一次 130+ 题，不能一口气并发 130 个请求：
    // 网关与线程池都吃不消（会出现个别题判分失败）。用 6 个并发的小池子慢慢拉。
    const todo = targetQueue.filter(c => !S.fulls[c.id]);
    let cursor = 0;
    const worker = async () => {
      while (cursor < todo.length) {
        const c = todo[cursor++];
        const d = await API('/api/question?id=' + c.id);
        S.fulls[c.id] = d.card;
      }
    };
    await Promise.all(Array.from({ length: Math.min(6, todo.length) }, worker));
  } catch (e) { S.submitted = false; return fatal('判分失败，请检查网络后重试：' + e); }
  const results = targetQueue.map(c => {
    const f = S.fulls[c.id], chosen = S.answers[c.id] || '';
    const gradable = /^[A-F]$/i.test(String(f.answer || '').trim());
    const right = !!(gradable && chosen && chosen.toUpperCase() === String(f.answer).trim().toUpperCase());
    return {
      card: c, full: f, chosen, right, gradable, ms: S.spent[c.id] || 0,
      // 无标准答案的题保留作答，但不当成答错，也不写入记忆曲线。
      answered: !!chosen,
      grade: gradable ? (right ? 4 : 1) : 0,
      rated: !gradable,
    };
  });
  // 先答后对也有记忆曲线了：交卷时不写死分数，复盘页用 1/2/3/4 自评记忆强度后写入复习计划；
  // 一直没自评的题，在离开报告/关页面时按默认强度补写，保证智能复习与错题本不漏记。
  // 回溯：交卷这一刻的选择就是「对答案时的状态」，一次性落库，之后再自评也不会改它。
  // skip=1 的题只留「这一组有它、当时没答」的痕迹，不写判分时间，不计入今日题数与正确率。
  const markOpt = { finish: 1, total_ms: Math.round(allElapsed(S) || 0) };
  if (!isExam) markOpt.return_unanswered = 1;   // 未作答的题由服务端退回题库（删占位行 + 清已做清单）
  const markRes = await markPractice(S, results.map(r => ({
    qid: r.card.qid, choice: r.chosen || '', correct: r.right ? 1 : 0,
    skip: !r.chosen || !r.gradable ? 1 : 0,
    timeout: (S.timeouts && S.timeouts[r.card.id]) ? 1 : 0,
    ms: r.ms || 0, pos: S.queue.indexOf(r.card) + 1,
  })), markOpt);
  // 未作答的题回到题库：本机「近期已做过」缓存也摘掉，否则下次抽新题仍会被排除。
  if (!isExam && unanswered) {
    const gone = new Set(((markRes && markRes.returned) || []).map(String));
    if (!gone.size) unansweredQueue.forEach(c => gone.add(String(c.qid)));
    if (gone.size) {
      try { localStorage.setItem('kg_seen', JSON.stringify(loadSeen().filter(q => !gone.has(String(q))))); } catch (e) { }
      try { cloudSchedule(); } catch (e) { }
    }
  }
  const scoredRows = results.filter(r => r.gradable && r.chosen);
  S.tally = {
    done: scoredRows.length,
    right: scoredRows.filter(r => r.right).length,
    wrong: scoredRows.filter(r => !r.right).length,
  };
  S.report = { results, gradeFail: 0, submittedAt: new Date(), totalMs: allElapsed(S) };
  if (!isExam && unanswered) S.report.returned = unanswered;
  // 标准答案未齐的整卷只保存作答流水；不生成错误的 0 分模考历史。
  const gradableN = results.filter(r => r.gradable).length;
  if (S.mode === 'exam' && gradableN === results.length) {
    // 完整标准答案齐备时才让服务端写入模考历史；交卷接口仍保留原始作答快照。
    POST('/api/exam/submit', {
      record_only: 1, gid: S.gid || '',
      title: (S.examMeta && S.examMeta.title) || (S.cfg && S.cfg.title) || '模拟考试',
      total: results.length, correct: S.tally.right,
      duration: Math.round((allElapsed(S) || 0) / 1000),
    }).catch(() => { });
  }
  clearSession();
  clearInkStore();
  clearUlStore();
  refreshSide();
  renderReport();
}

/* 复盘自评：把记忆强度写进复习计划（先答后对）。每题只写一次，写完即锁定，避免重复计入记忆曲线 */
async function rateReportItem(r, g, box) {
  if (!r || r.rated) return;
  if (!r.chosen) { r.rated = true; return; }   // 未作答：不给它写记忆强度
  r.grade = g;
  if (box) box.querySelectorAll('.gbtn').forEach(b => { b.classList.toggle('on', +b.dataset.g === g); b.disabled = true; });
  const tip = document.getElementById('ra-grade-tip');
  if (tip) tip.textContent = '写入中…';
  if (state.gradeCtx) state.gradeCtx = null;
  const S = state.session;
  try {
    const d = await POST('/api/grade', {
      id: r.card.id, grade: g, choice: r.chosen || '',
      timeout: (S && S.timeouts && S.timeouts[r.card.id]) ? 1 : 0,
      gid: (S && S.gid) || '',            // 记下这笔记分属于哪一组，删整组时才能精确撤回
    });
    r.rated = true;
    if (tip) tip.textContent = d && d.interval ? `已写入复习计划 · 下次 ${d.interval} 天后` : '已写入复习计划';
    refreshSide();
  } catch (e) {
    r.rated = false;
    if (box) box.querySelectorAll('.gbtn').forEach(b => { b.disabled = false; });
    if (tip) tip.textContent = '写入失败，可重试';
  }
}
/* 离开报告 / 关页面：没自评的题按默认强度（答对一般 / 答错忘记）补写，避免漏记 */
function flushReportGrades(useBeacon) {
  const S = state.session, R = S && S.report;
  if (!R || !R.results) return;
  R.results.forEach(r => {
    if (r.rated) return;
    // 标准答案尚缺的题保留作答，等答案补齐后再核分与安排复习。
    if (r.gradable === false) { r.rated = true; return; }
    // 未作答的题不写复习计划：跳过就是「这题我没打过」，不能按默认档位塞进记忆曲线。
    if (!r.chosen) { r.rated = true; return; }
    r.rated = true;
    const body = { id: r.card.id, grade: r.grade || (r.right ? 4 : 1), choice: r.chosen || '',
                   timeout: (S.timeouts && S.timeouts[r.card.id]) ? 1 : 0, gid: S.gid || '' };
    if (useBeacon && navigator.sendBeacon) {
      try {
        const blob = new Blob([JSON.stringify(Object.assign({}, body, { token: tok() }))], { type: 'application/json' });
        if (navigator.sendBeacon('/api/grade', blob)) return;
      } catch (e) { }
    }
    POST('/api/grade', body).catch(() => { });
  });
}

/* ---------- 我的笔记（练习 / 看解析 / 完整标注 三处共用同一个模块）----------
   三处读写的都是服务端 notes 表里同一份数据（按「题 + 账号」存），任一处改动，
   另外两处重新打开就是最新内容，不需要各自维护。

   没有「保存」按钮：停笔 NOTE_IDLE 毫秒后自动落盘，失焦立刻落盘；
   切后台 / 关页面时把还没落盘的草稿用 sendBeacon 送出去，不丢字。
   没落盘的文本放在 NOTE_DRAFT，重渲染 / 切题 / 翻页都不会丢。 */
const NOTE_DRAFT = Object.create(null);     // 还没写进服务端的文本（按题目 id）
const NOTE_TIMER = Object.create(null);     // 防抖定时器
const NOTE_BUSY = Object.create(null);      // 正在保存中
const NOTE_AGAIN = Object.create(null);     // 保存期间又改了 → 存完再补一笔
const NOTE_RETRY = Object.create(null);     // 连续失败次数（网络抖动时有限次重试）
const NOTE_IDLE = 700;                      // 停笔多久算「写完了」

function noteText(card) {
  if (!card) return '';
  return (card.id in NOTE_DRAFT) ? NOTE_DRAFT[card.id] : (card.note || '');
}

/* "2026-11-24T10:32:11" → "11-24 10:32" */
function noteTime(s) {
  const t = String(s || '').replace('T', ' ');
  return t.length >= 16 ? t.slice(5, 16) : t;
}

function noteSavedTip(card) {
  return card && card.note_updated ? '已自动保存 · ' + noteTime(card.note_updated) : '输入即自动保存';
}

function noteBox(card) {
  if (!card || !card.id) return '';
  const draft = NOTE_DRAFT[card.id];
  const dirty = draft !== undefined && draft.trim() !== String(card.note || '').trim();
  return `<div class="note-box" data-note-id="${card.id}">
    <h4>📝 我的笔记 <small class="note-auto">自动保存</small></h4>
    <textarea class="note-ta" rows="3" spellcheck="false"
      placeholder="写下你的思路、易错提醒、秒杀技巧…（边写边存，不用点保存）">${esc(noteText(card))}</textarea>
    <div class="row"><span class="note-saved">${esc(dirty ? '自动保存中…' : noteSavedTip(card))}</span></div></div>`;
}

/* 同一道题在页面上可能有多份笔记框：状态提示与文本都要跟着一起变 */
function noteSetStatus(id, text) {
  document.querySelectorAll('.note-box[data-note-id="' + id + '"] .note-saved')
    .forEach(el => { el.textContent = text; });
}
function noteSyncDom(id, text) {
  document.querySelectorAll('.note-box[data-note-id="' + id + '"] .note-ta')
    .forEach(ta => { if (ta.value !== text) ta.value = text; });
}

/* 自动保存后把新内容同步到当前内存里的所有副本（答题队列 / 已揭示的完整卡片 / 报告），
   这样「练习 → 看解析 → 完整标注」来回切换时不会再出现旧文本。 */
function syncNoteEverywhere(id, text, updated) {
  const S = state.session;
  const hit = x => x && String(x.id) === String(id);
  const put = o => { if (hit(o)) { o.note = text; o.note_updated = updated || ''; } };
  if (!S) return;
  (S.queue || []).forEach(put);
  put(S.full);
  if (S.fulls) Object.keys(S.fulls).forEach(k => put(S.fulls[k]));
  const R = S.report;
  if (R && R.results) R.results.forEach(r => { put(r.card); put(r.full); });
}

/* 落盘一道题的笔记。force=true 时内容没变也存一次（失焦 / Ctrl+Enter 用）。 */
function noteSave(card, force) {
  if (!card || !card.id) return;
  const id = card.id;
  if (NOTE_TIMER[id]) { clearTimeout(NOTE_TIMER[id]); delete NOTE_TIMER[id]; }
  const pending = (id in NOTE_DRAFT) ? NOTE_DRAFT[id] : String(card.note || '');
  const text = pending.trim();
  const base = String(card.note || '').trim();
  if (NOTE_BUSY[id]) { NOTE_AGAIN[id] = true; return; }     // 上一笔还在飞，存完再补
  if (!force && text === base) { delete NOTE_DRAFT[id]; noteSetStatus(id, noteSavedTip(card)); return; }

  NOTE_BUSY[id] = true;
  NOTE_AGAIN[id] = false;
  noteSetStatus(id, '保存中…');
  POST('/api/note', { id: card.id, text }).then(r => {
    NOTE_BUSY[id] = false;
    NOTE_RETRY[id] = 0;
    card.note = text;
    card.note_updated = (r && r.updated) || '';
    if (NOTE_DRAFT[id] === pending || NOTE_DRAFT[id] === undefined) delete NOTE_DRAFT[id];
    syncNoteEverywhere(id, text, card.note_updated);
    noteSetStatus(id, noteSavedTip(card));
    if (NOTE_AGAIN[id] || (id in NOTE_DRAFT)) noteSave(card);   // 写的时候又改了
  }).catch(() => {
    NOTE_BUSY[id] = false;
    const n = (NOTE_RETRY[id] || 0) + 1;
    NOTE_RETRY[id] = n;
    if (n <= 2) {
      noteSetStatus(id, '暂时没存上 · 文字还在，稍后自动重试');
      if (!NOTE_TIMER[id]) NOTE_TIMER[id] = setTimeout(() => noteSave(card), 3000 * n);
    } else {
      noteSetStatus(id, '暂时没存上 · 文字还在，离开本页时会再试一次');
    }
  });
}

function bindNoteBox(root, card) {
  if (!root || !card || !card.id) return;
  root.querySelectorAll('.note-box[data-note-id="' + card.id + '"]').forEach(box => {
    if (box.dataset.noteBound === '1') return;
    box.dataset.noteBound = '1';
    const ta = box.querySelector('.note-ta');
    if (!ta) return;
    const schedule = () => {
      if (NOTE_TIMER[card.id]) clearTimeout(NOTE_TIMER[card.id]);
      NOTE_TIMER[card.id] = setTimeout(() => noteSave(card), NOTE_IDLE);
    };
    ta.addEventListener('input', e => {
      NOTE_DRAFT[card.id] = ta.value;
      noteSyncDom(card.id, ta.value);
      const same = ta.value.trim() === String(card.note || '').trim();
      noteSetStatus(card.id, same ? noteSavedTip(card) : '自动保存中…');
      if (e.isComposing) return;      // 拼音还在候选框里，等上屏了再存
      schedule();
    });
    ta.addEventListener('compositionend', schedule);   // 中文输入法上屏
    ta.addEventListener('blur', () => noteSave(card));      // 切走就算写完，立刻存
    ta.addEventListener('keydown', e => {
      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') { e.preventDefault(); noteSave(card, true); }
    });
  });
}

/* 关页面 / 切到后台：把还没落盘的草稿直接发出去（sendBeacon 在 unload 时也能发）。
   beacon 读不到返回值，所以本地乐观记下时间戳，免得回到页面时渲染出旧笔记。 */
function noteStamp() {
  const d = new Date(), p = n => String(n).padStart(2, '0');
  return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate()) + 'T' +
    p(d.getHours()) + ':' + p(d.getMinutes()) + ':' + p(d.getSeconds());
}
function noteCardOf(id) {
  const S = state.session;
  if (!S) return null;
  const hit = x => x && String(x.id) === String(id);
  let found = null;
  (S.queue || []).forEach(c => { if (!found && hit(c)) found = c; });
  if (!found && hit(S.full)) found = S.full;
  if (!found && S.fulls) Object.keys(S.fulls).forEach(k => { if (!found && hit(S.fulls[k])) found = S.fulls[k]; });
  const R = S.report;
  if (!found && R && R.results) R.results.forEach(r => {
    if (!found && hit(r.card)) found = r.card;
    if (!found && hit(r.full)) found = r.full;
  });
  return found;
}
function noteFlushBeacon() {
  const tokv = tok();
  Object.keys(NOTE_DRAFT).forEach(id => {
    const text = String(NOTE_DRAFT[id] || '').trim();
    try {
      if (navigator.sendBeacon) {
        const blob = new Blob([JSON.stringify({ id: +id, text, token: tokv })], { type: 'application/json' });
        if (!navigator.sendBeacon('/api/note', blob)) return;   // 队列满 / 发不出去：草稿留着，下次再发
      } else {
        POST('/api/note', { id: +id, text }).catch(() => { });
      }
      const stamp = text ? noteStamp() : '';
      const card = noteCardOf(id);
      if (card) { card.note = text; card.note_updated = stamp; }
      syncNoteEverywhere(id, text, stamp);
      delete NOTE_DRAFT[id];
      noteSetStatus(id, noteSavedTip({ note_updated: stamp }));
    } catch (e) { }
  });
}
window.addEventListener('pagehide', noteFlushBeacon);
document.addEventListener('visibilitychange', () => { if (document.hidden) noteFlushBeacon(); });

async function doReveal() {
  const S = state.session, c = S.queue[S.idx];
  stopLimitTimer();
  try { const d = await API('/api/question?id=' + c.id); S.full = d.card; } catch (e) { return fatal(e); }
  // 揭晓时服务端会现算四档天数：换掉卡片上那份旧的，档位条不再显示过期数字
  if (isRev(S) && S.full && S.full.review_intervals) c.review_intervals = S.full.review_intervals;
  // 选了选项就把客观对错一起带上再问一遍：答对拉长、答错缩短（倍率只乘在到期日上，档位编号不变）。
  // 没选选项 = 纯自评，不传 answer，四档天数与旧口径逐档一致。
  // 放在 renderOptions 之前取回，第一次画出来就是奖惩后的数字，不会先闪一下旧值。
  if (isRev(S) && S.chosen) {
    await refreshReviewIntervals(S, c, revAnsweredRight(S) ? 'right' : 'wrong');
  }
  // 复习：记下「这题已展开解析」与当时的选项，跳回上一题时才还原得出来
  if (isRev(S)) {
    S.fulls = S.fulls || {};
    S.fulls[c.id] = S.full;
    S.rev = S.rev || {};
    const rec = (S.rev[c.id] = S.rev[c.id] || {});
    rec.rev = 1;
    if (S.chosen) rec.chosen = S.chosen;
    S.revAnaOpen = true;                   // 揭晓答案就把解析一起展开（选没选选项都一样），按 0 可再收起
    if (!S.chosen) S.ansShown = true;      // 直接揭晓：答案不再打码，和自动展开的解析保持一致
  }
  S.phase = 'answer'; renderOptions();
  // 答案刚揭晓的这一小段时间不接评分：手机上连点的第二下常常落在刚冒出来的
  // 档位条上（尤其是「困难」），用户会看到自己没点过的档位被记上。
  S.gradeArmedAt = Date.now() + GRADE_ARM_MS;
  // 只有真的选了选项才落一条作答流水：复习模式里「直接看答案与解析」不算作答，
  // 否则单纯核对答案会被记成一次答错，拖累今日正确率与历史答案。
  const ans = (S.full && S.full.answer) || '';
  if (S.chosen) {
    markPractice(S, [{
      qid: c.qid, choice: S.chosen, timeout: 0, pos: S.idx + 1, ms: Math.round(qElapsed(S)),
      correct: (String(S.chosen).toUpperCase() === String(ans).toUpperCase()) ? 1 : 0,
    }]);
  }
}

/* 复习模式点选项作答：只揭晓答案与对错，不替用户定档（2026-11-25 用户明确要求）。
   作答后由用户点 / 按 1-4 选掌握程度，选完自动进入下一题。 */
async function revPick(key) {
  const S = state.session;
  if (!S || S._revPicking || S._grading) return;
  if (S.phase !== 'question' || !isRev(S)) return;
  S._revPicking = true;
  S.chosen = key;
  await doReveal();                       // 取回带答案的完整卡片（顺带落一条作答流水）
  S._revPicking = false;
  if (!S.full || S.phase !== 'answer') return;
  toast(revAnsweredRight(S) ? '✓ 答对了 · 选掌握程度（1-4）继续' : '✗ 没答对 · 选掌握程度（1-4）继续');
}

/* 复习：这一题是不是「点了选项并且点对了」——用来判断离开本题时要不要按默认档补记 */
function revAnsweredRight(S) {
  const f = S && S.full;
  if (!f || !S.chosen) return false;
  return String(S.chosen).toUpperCase() === String(f.answer || '').toUpperCase();
}

/* 复习页解析折叠（选项已固定展开，2026-11-25 用户要求去掉选项折叠） */
function toggleRevFold(force) {
  const S = state.session; if (!S) return null;
  const next = (force === undefined) ? !S.revAnaOpen : !!force;
  S.revAnaOpen = next;
  const btn = document.getElementById('rev-ana-toggle');
  const body = document.getElementById('rev-ana-body');
  if (body) body.hidden = !next;
  if (btn) {
    btn.setAttribute('aria-expanded', String(next));
    const ico = btn.querySelector('.rev-fold-ico');
    if (ico) ico.textContent = next ? '▾' : '▸';
    const sm = btn.querySelector('small');
    if (sm) sm.textContent = next ? '点这里收起' : '按 0 / 点这里展开';
  }
  return next;
}

/* 复习答题卡：置顶放在复习条下面（2026-11-25 用户要求），已评的题按档位着色、当前题高亮，
   点任意题号直接跳过去（跳过去还能改掌握程度）。
   2026-12-21：题号条改成和模考解析题号条一致——默认单行横向滑动、当前题自动居中，
   题多时可点「展开」看整页矩阵、「收起」回到单行（完整复习一次几百题，平铺太占屏）。
   时限 / 目标复习仍不显示答题卡（顶栏只保留已复习计数）。 */
function revSheetHtml() {
  const S = state.session;
  return S && (S.reviewDurationMs || S.reviewTarget) ? '' : revAnswerSheetHtml(S);
}
function revAnswerSheetHtml(S) {
  if (!S) return '';
  const rec = S.rev || {};
  const n = S.queue.length;
  const canExpand = n > 12;
  const open = canExpand && !!state.revDeckOpen;
  let revN = 0;
  const dots = S.queue.map((c, i) => {
    const r = rec[c.id] || {};
    const g = +r.g || 0;
    if (g) revN++;
    const cls = ['exam-dot'];
    if (g) cls.push('answered', 'g' + g);
    if (i === S.idx) cls.push('cur');
    const t = g ? '已记「' + gradeLabel(g) + '」' : (r.rev ? '已看解析，未评档' : '未评档');
    return `<button type="button" class="${cls.join(' ')}" data-rev-i="${i}" title="第 ${i + 1} 题 · ${t}">${i + 1}</button>`;
  }).join('');
  return `<div class="sheet-card rev-sheet rev-deck${open ? ' expanded' : ''}" id="rev-deck">
    <div class="rev-deck-head"><b>答题卡</b><span class="sub rev-sheet-count">已评 ${revN} / ${n}</span></div>
    <div class="exam-nav rev-deck-nav${open ? ' expanded' : ''}" id="rev-deck-nav" aria-label="题号导航">${dots}</div>
    ${canExpand ? `<button type="button" class="rev-deck-toggle" id="rev-deck-toggle" aria-expanded="${open ? 'true' : 'false'}" title="展开 / 收起全部题号">${open ? '收起' : '展开'}</button>` : ''}
  </div>`;
}

function bindRevSheet(scope) {
  if (!scope) return;
  scope.querySelectorAll('[data-rev-i]').forEach(b => b.onclick = () => revGoto(+b.dataset.revI));
  const nav = scope.querySelector('.rev-deck-nav');
  // 单行滑动时把当前题滚到可视区中间（只改容器 scrollLeft，不动整页位置）
  const placeCur = () => {
    if (!nav || nav.classList.contains('expanded')) return;
    if (nav.scrollWidth <= nav.clientWidth + 1) return;
    const cur = nav.querySelector('.exam-dot.cur');
    if (!cur) return;
    const left = cur.getBoundingClientRect().left - nav.getBoundingClientRect().left + nav.scrollLeft;
    nav.scrollLeft = Math.max(0, left - (nav.clientWidth - cur.offsetWidth) / 2);
  };
  placeCur();
  if (nav) nav.addEventListener('wheel', e => {
    if (nav.scrollWidth <= nav.clientWidth + 1 || Math.abs(e.deltaY) <= Math.abs(e.deltaX)) return;
    const d = e.deltaY, max = nav.scrollWidth - nav.clientWidth;
    if ((d < 0 && nav.scrollLeft <= 0) || (d > 0 && nav.scrollLeft >= max - 1)) return; // 到头了就把滚动还给页面
    e.preventDefault();
    nav.scrollLeft += d;
  }, { passive: false });
  const tg = scope.querySelector('#rev-deck-toggle');
  if (tg) tg.onclick = () => {
    const open = !nav.classList.contains('expanded');
    state.revDeckOpen = open;
    nav.classList.toggle('expanded', open);
    scope.classList.toggle('expanded', open);
    tg.textContent = open ? '收起' : '展开';
    tg.setAttribute('aria-expanded', String(open));
    if (open) nav.scrollLeft = 0; else placeCur();
  };
}
/* 记完/改完档位后就地刷新答题卡的颜色与计数，不重建 DOM（否则按钮事件会丢） */
function syncRevSheet() {
  const S = state.session; if (!S || !isRev(S)) return;
  const box = document.querySelector('.rev-sheet');
  const rec = S.rev || {};
  let revN = 0;
  if (box) box.querySelectorAll('[data-rev-i]').forEach(b => {
    const i = +b.dataset.revI;
    const c = S.queue[i]; if (!c) return;
    const r = rec[c.id] || {};
    const g = +r.g || 0;
    if (g) revN++;
    b.classList.toggle('answered', !!g);
    ['g1', 'g3', 'g4', 'g5'].forEach(k => b.classList.remove(k));
    if (g) b.classList.add('g' + g);
    b.classList.toggle('cur', i === S.idx);
    b.title = `第 ${i + 1} 题 · ${g ? '已记「' + gradeLabel(g) + '」' : (r.rev ? '已看解析，未评档' : '未评档')}`;
  });
  const cnt = box && box.querySelector('.rev-sheet-count');
  if (cnt) cnt.textContent = S.reviewDurationMs || S.reviewTarget
    ? `已复习 ${Math.max(0, +S.reviewCount || 0)}${S.reviewTarget ? ` / ${S.reviewTarget}` : ''} 题`
    : `已评 ${revN} / ${S.queue.length}`;

}

/* 复习：跳到指定题号（答题卡点号用）。走与「下一题」同一套结算规则。 */
async function revGoto(i) {
  const S = state.session;
  if (!S || !isRev(S) || S._revNav) return;
  if (!(i >= 0 && i < S.queue.length) || i === S.idx) return;
  S._revNav = true;
  try {
    if (S._grading) await new Promise(r => setTimeout(r, 150));
    await revSettleCurrent();
    S.idx = i;
    renderCard();
    saveSession();
  } finally { S._revNav = false; }
}

/* 复习导航：上一题 / 下一题。离开一题前，答对但没选掌握程度的按默认档「一般」补记，
   免得复习进度悬空；没答对的一律不擅自写档位（写了会被算成「遗忘」）。 */
async function revNav(delta) {
  const S = state.session;
  if (!S || !isRev(S) || S._revNav) return;
  S._revNav = true;
  try {
    if (S._grading) await new Promise(r => setTimeout(r, 150));   // 上一次评分正在落库，等它写完再走
    await revSettleCurrent();
    const i = S.idx + delta;
    if (i < 0) return;
    if (i >= S.queue.length) { nextCard(); return; }   // 最后一题再往下 = 收尾 / 续下一批
    S.idx = i;
    renderCard();
    saveSession();
  } finally { S._revNav = false; }
}
async function revSettleCurrent() {
  // 离开一题时不再替用户补记掌握程度（不自动定档）：只把已选的选项与解析状态落盘，
  // 没评档的题就空着，下次进复习还排在计划里，由用户自己评。
  const S = state.session; if (!S || !isRev(S)) return;
  saveSession();
}

/* 复习：把「这一题已记成哪一档」标在评分条上，再点其它档位就是改评 */
function gradeLabel(g) {
  const x = GRADE_DEF.find(y => y.v === +g);
  return x ? x.n : '—';
}
function syncRevGrade() {
  const S = state.session; if (!S || !isRev(S)) return;
  const c = S.queue[S.idx]; if (!c) return;
  const rec = (S.rev || {})[c.id] || {};
  const g = +rec.g || 0;
  ['grade-bar', 'grade-bar-2'].forEach(id => {
    const bar = document.getElementById(id); if (!bar) return;
    bar.querySelectorAll('button').forEach(b => {
      const on = !!g && +b.dataset.g === g;
      b.classList.toggle('on', on);
      b.setAttribute('aria-pressed', on ? 'true' : 'false');
      const tag = b.querySelector('.g-cur');
      if (on && !tag) b.insertAdjacentHTML('beforeend', '<span class="g-cur">已记</span>');
      else if (!on && tag) tag.remove();
    });
  });
  if (g) {
    const iv = typeof rec.iv === 'number' ? rec.iv : null;
    const nxt = iv === null ? '已写入记忆曲线' : (iv === 0 ? '今天再练' : `下次 ${iv} 天后复习`);
    const txt = `已记为「${gradeLabel(g)}」· ${nxt} · 点其它档位可直接改`;
    document.querySelectorAll('#act .rev-rate-slot, #act .rev-rate').forEach(slot => {
      const sm = slot.querySelector('.rev-rate-head .sub');
      if (sm) sm.textContent = txt;
    });
  }
  syncRevProgress();
}

/* 复习：记完档位就地刷新顶栏的「已评 n / m」与进度条，不用整页重绘 */
function syncRevProgress() {
  const S = state.session; if (!S || !isRev(S)) return;
  const n = S.queue.length || 1;
  const revN = S.queue.filter(x => { const r = (S.rev || {})[x.id]; return r && r.g; }).length;
  const st = document.getElementById('pp-stat');
  if (st) st.innerHTML = S.reviewDurationMs || S.reviewTarget
    ? `${Math.max(0, +S.reviewCount || 0)}/${S.reviewTarget || S.queue.length}`
    : `${revN}/${S.queue.length}`;
  const hint = S.reviewDurationMs || S.reviewTarget
    ? ppReviewHint(S)
    : `第 ${S.idx + 1} 题 / 共 ${S.queue.length} 题 · 已评 ${revN} / ${S.queue.length} 题`;
  const sr = document.getElementById('pp-sr'), ptxt = document.getElementById('pp-txt');
  if (sr) sr.textContent = hint;
  if (ptxt) ptxt.title = hint;
  const bar = document.getElementById('pp-bar');
  if (bar) bar.style.width = (revN / n * 100).toFixed(2) + '%';
  syncRevSheet();                       // 答题卡上的题号颜色 / 已评计数跟着更新
}

/* 评分。复习模式下不再自动跳题：先把档位记在本题上，留在原页可以改，按 → / 点「下一题」才前进。
   opt.advance 供「评完就前进」的调用方使用；同一题已记过档位的，再评走服务端 revise（撤回上一次再重算）。 */
async function doGrade(g, opt) {
  opt = opt || {};
  const S = state.session; if (!S) return;
  const c = S.queue[S.idx]; if (!c) return;
  if (S._grading) return;                     // 连按 1/2/3/4 不能重复评分
  if (!gradeReady(S)) return;                 // 刚揭晓答案的一瞬：连点会被误记成其它档位
  const rev = isRev(S);
  S.rev = S.rev || {};
  const rec = rev ? (S.rev[c.id] = S.rev[c.id] || {}) : null;
  const prevG = rec ? (rec.g || 0) : 0;
  if (rev && prevG === g) {                   // 点的是已记的同一档：不重复写库
    syncRevGrade();
    if (opt.advance) nextCard();
    return;
  }
  S._grading = true;
  const first = !prevG;                       // 第一次评这题（不是改评）
  const dur = first ? Math.round(qElapsed(S)) : (rec.ms || Math.round(qElapsed(S)));
  stopLimitTimer();
  let gr;
  try {
    gr = await POST('/api/grade', { id: c.id, grade: g, choice: S.chosen || '',
                                    gid: S.gid || '', revise: (!first && rev) ? 1 : 0 });
    if (!gr || gr.ok !== true) throw new Error('未收到评分确认');
    // 用 due_days（本次到期日）而不是 interval（纯 SM-2 值）：选了选项时两者会差一个倍率
    const due = (typeof gr.due_days === 'number') ? gr.due_days : gr.interval;
    if (due != null && due !== undefined) {
      const labels = { 1: '忘记', 3: '困难', 4: '一般', 5: '熟悉' };
      const tip = document.getElementById('rev-tip');
      if (tip) tip.textContent = `已评为「${labels[g] || '掌握'}」· 下次复习：${due <= 1 ? '1 天后' : due + ' 天后'}`;
    }
  } catch (e) {
    S._grading = false;
    if (state.session === S && S.queue[S.idx] === c) toast('评分未确认，请检查网络后重试');
    return;
  }
  if (first) S.times.push(dur); else if (rec && !rec.ms) rec.ms = dur;
  const dueDays = (typeof gr.due_days === 'number') ? gr.due_days : gr.interval;
  if (typeof dueDays === 'number') S.lastInterval = dueDays;
  // 回溯：边答边对记「看答案那一刻」的选择与客观正误。
  // 复习模式：选了选项就用客观对错（对错只影响到期日，不影响掌握档位）；
  // 没选选项 = 纯自评，没有客观依据，沿用自评档位判对错的旧口径。
  const ans = (S.full && S.full.answer) || '';
  const correct = rev
    ? (S.chosen ? (revAnsweredRight(S) ? 1 : 0) : (g >= 3 ? 1 : 0))
    : ((S.chosen && String(S.chosen).toUpperCase() === String(ans).toUpperCase()) ? 1 : 0);
  const practiceMarkPromise = markPractice(S, [{ qid: c.qid, choice: S.chosen || '', correct, timeout: 0, ms: dur, pos: S.idx + 1 }]);
  if (rev && first) {
    S.reviewCounted = S.reviewCounted || new Set();
    if (!S.reviewCounted.has(c.id)) {
      S.reviewCounted.add(c.id);
      S.reviewCount = Math.max(0, +S.reviewCount || 0) + 1;
    }
    await practiceMarkPromise;
  }
  refreshSide();
  S.graded = g;
  S._grading = false;
  if (rev) {
    rec.g = g; rec.ms = dur;
    // 与 rev-tip 同口径：记本次到期日（due_days），而不是纯 SM-2 的 interval
    if (typeof dueDays === 'number') rec.iv = dueDays;
    else if (typeof rec.iv !== 'number') rec.iv = null;
    if (!opt.quiet) toast((first ? '✓ 已记「' : '↻ 已改「') + gradeLabel(g) + '」');
    saveSession();
    syncRevGrade();
    // 注意：这里不重取四档天数。改评走服务端「还原快照 + 重新评级」，
    // 四个档位的可选结果与首次评级前那份表完全一致（c.review_intervals 就是它），
    // 评完再问一次反而会拿到「在当前状态下再评一次」的重复倍率，数字偏大。
    if (first && S.reviewTarget && S.reviewCount >= S.reviewTarget) {
      await finishTargetReview(S);
      return;
    }
    // 首次评分 → 自动进入下一题（用户要求的流程：选项 → 掌握程度 → 自动跳）。
    // 改评（跳回来换档位）留在本题，让用户看清高亮变了再自己走，免得连点两下跳两题。
    if (first || opt.advance) { nextCard(); return; }
    return;
  }
  renderNextBar(false);
  saveSession();
}

function nextCard() {
  const S = state.session; if (!S) return;
  clearTimeout(S._autoT);
  S.graded = 0;
  S._grading = false;      // 换题即解锁：下一题必须能正常自评
  S.idx++;
  if (S.idx >= S.queue.length) {
    // 错题复习：固定 15 题一组，做完即止 —— 不续题、不重建组，直接收尾。
    // （必须在下面两个分支之前旁路，否则通用分支会 moreCards() 继续抽题）
    if (S.mode === 'wrongreview') {
      endPractice(S).then(() => { if (state.session === S) finishSession(); });
      return;
    }
    // 完整复习与限时复习都以每日额度为池，逐批续题。
    if (S.mode === 'review') {
      endPractice(S).then(() => {
        if (state.session !== S || S.reviewEnded) return;
        S.gid = ''; S.gidPending = null;
        moreCards().then(() => {
          if (state.session !== S || S.reviewEnded) return;
          if (!S.queue.length) {
            S.reviewPoolDone = true;
            if (S.reviewDurationMs) finishTimedReview(S, true);
            else finishSession();
            return;
          }
          S.reviewPoolDone = false;
          ensureGid(S); renderCard(); saveSession();
        });
      });
      return;
    }
    // 这一批题做完了：回溯里把本组收尾；接着抽到的下一批算新的一组
    endPractice(S);
    S.gid = ''; S.gidPending = null;
    moreCards().then(() => { ensureGid(S); renderCard(); });
  } else renderCard();
  saveSession();
}

/* 丢弃本题：服务端记一笔（所有练习模式都不再抽到它），并当场补一道同类题（同模块 + 同大类），
   本组题数保持不变。补题由服务端 /api/practice/swap 完成；回溯里这道题标「已丢弃」，不计入统计。
   记录保留在「真题浏览 → 已丢弃」里，随时可以恢复。 */
async function dropCurrent() {
  const S = state.session;
  if (!S || !S.queue || !S.queue.length) return;
  const c = S.queue[S.idx]; if (!c) return;
  if (S._dropping) return;
  const same = c.category || c.module || '同模块';
  const tip = '· 本题不再出现在任何练习里（新题 / 错题重练 / 复习到期都跳过）；\n'
    + '· 若它已在复习计划里，会同时移出复习（历史作答记录保留）；\n'
    + `· 会补一道同类题（${same}），本组题数不变；\n`
    + '· 可在「真题浏览 → 已丢弃」中找到并恢复。';
  if (!confirm(`丢弃第 ${S.idx + 1} 题？\n\n${tip}`)) return;
  S._dropping = true;
  let r = null;
  try {
    r = await POST('/api/practice/swap', {
      gid: S.gid || '', qid: c.qid,
      exclude: (S.queue || []).map(x => x.qid).join(','),
    });
  } catch (e) {
    S._dropping = false;
    toast('丢弃失败：' + (e.message || e));
    return;
  }
  S._dropping = false;
  stopLimitTimer();
  captureInk();
  S.queue.splice(S.idx, 1);
  if (S.answers) delete S.answers[c.id];
  if (S.spent) delete S.spent[c.id];
  if (S.fulls) delete S.fulls[c.id];
  if (S.marked) S.marked.delete(c.id);
  const card = r && r.card;
  if (card) {                                   // 同类题补回同一位置
    S.queue.splice(S.idx, 0, card);
    if (S.answers) delete S.answers[card.id];
    try { addSeen([card.qid]); } catch (e) { }
  }
  if (!S.queue.length) {                        // 一题都补不到：收工回总览
    clearSession();
    state.session = null;
    toast('本组已全部丢弃');
    backToDashboard();                          // hash 可能本来就是 #/，不能只设 hash
    return;
  }
  if (S.idx >= S.queue.length) {   // 丢的是最后一题且没补到：按「做完最后一题」继续抽题或收尾
    S.idx = S.queue.length - 1;
    saveSession();
    nextCard();
    return;
  }
  S.phase = 'question'; S.chosen = null; S.full = null; S.graded = 0;
  renderCard();
  saveSession();
  const revTip = (r && r.was_review) ? ' · 已移出复习' : '';
  toast((card
    ? `已丢弃，补了一道同类题${card.category ? '（' + card.category + '）' : ''}`
    : '已丢弃 · 同类题暂时没有可补的') + revTip);
}

/* 练习（非复习）自评后：把评分区换成「已记录 + 下一题」，答案解析笔记都留在页面上。
   复习模式不再走这里：档位记在本题上、评分条原地高亮，前进靠「下一题 →」或方向键。 */
function renderNextBar() {
  const box = document.getElementById('act'); if (!box) return;
  const S = state.session;
  const last = S.idx >= S.queue.length - 1;
  // 只换掉评分区：答案、解析、笔记都要留在页面上（原先整块替换会让它们消失）
  const html = `<span class="nx-tip">已记录 · 看完解析再继续</span>
    <button class="btn ok nx-go">${last ? '完成本组 →' : '下一题 →'} <small>空格</small></button>`;
  const g = box.querySelector('.grade');
  if (g) { g.classList.add('nextbar'); g.innerHTML = html; }
  else box.insertAdjacentHTML('beforeend', `<div class="grade nextbar">${html}</div>`);
  const go = box.querySelector('.nx-go');
  if (go) { go.onclick = nextCard; go.focus({ preventScroll: true }); }
}

/* ---------- 做题计时：本题用时 / 本组累计用时（可暂停；离开练习自动暂停，回来继续） ----------
   计时不再用「当前时间 - 开始时间」，而是「累计毫秒 + 本次运行起点」：
   暂停时把这段运行区间结算进累计值、运行起点清零，时间就真正停住；
   离开练习或关掉标签页再回来，离开的那段时间不会被算进去。 */
function fmtClock(ms) {
  const t = Math.max(0, Math.round((ms || 0) / 1000));
  const h = Math.floor(t / 3600), m = Math.floor(t % 3600 / 60), s = t % 60;
  const p = n => String(n).padStart(2, '0');
  return h ? `${h}:${p(m)}:${p(s)}` : `${m}:${p(s)}`;
}
let CLOCK_TIMER = null;
function qElapsed(S) { if (!S) return 0; return (S.qAcc || 0) + (S.qRun ? Date.now() - S.qRun : 0); }
function allElapsed(S) { if (!S) return 0; return (S.cAcc || 0) + (S.cRun ? Date.now() - S.cRun : 0); }
function isClockPaused(S) { return !!S && !S.cRun; }
function clockPause(S) {
  if (!S || !S.cRun) return false;
  const t = Date.now();
  if (S.qRun) { S.qAcc = (S.qAcc || 0) + (t - S.qRun); S.qRun = 0; }
  S.cAcc = (S.cAcc || 0) + (t - S.cRun); S.cRun = 0;
  // 模考剩余计时与本题/累计计时合并：同一开关暂停，暂停期间不扣剩余时间
  if (S.mode === 'exam' && S.examDeadline && !S.examPausedAt) S.examPausedAt = t;
  pauseLimitTimer(S);              // 单题倒计时跟着一起冻结
  return true;
}
function clockResume(S) {
  if (!S || S.cRun) return false;
  const t = Date.now();
  if (S.examPausedAt) {
    if (S.examDeadline) S.examDeadline += Math.max(0, t - S.examPausedAt);
    S.examPausedAt = 0;
  }
  S.cRun = t;
  if (!S.qRun) S.qRun = t;
  resumeLimitTimer(S);
  return true;
}
/* 换题：先把上一题的用时结算进 qTimes，再把这道题已累计的用时恢复出来。
   以前换题一律归零，先答后对回看做过得题时会重新计时；现在按题目 id 记账，
   回到做过的题就是在原用时上继续走。 */
function clockStartQ(S, qid) {
  if (!S) return;
  const t = Date.now();
  if (S.qRun) { S.qAcc = (S.qAcc || 0) + (t - S.qRun); S.qRun = 0; }
  S.qTimes = S.qTimes || {};
  if (S.qQid != null) S.qTimes[S.qQid] = S.qAcc || 0;
  if (qid != null) {
    S.qQid = qid;
    S.qAcc = Math.max(0, +S.qTimes[qid] || 0);   // 做过的题接着算，没做过才是 0
  }
  S.qRun = S.cRun ? t : 0;
}
function syncClockUi(S) {
  const box = document.getElementById('qtimer'); if (!box) return;
  const paused = isClockPaused(S);
  box.classList.toggle('paused', paused);
  const ic = document.getElementById('qt-icon'); if (ic) ic.textContent = paused ? '▶' : '⏱';
  const hint = document.getElementById('qt-hint'); if (hint) hint.textContent = paused ? '已暂停 · 点此继续' : '';
  box.title = paused ? '计时已暂停，点击继续' : '左键单击这里可暂停计时';
}
function tickClock() {
  const S = state.session;
  const nowEl = document.getElementById('qt-now'), allEl = document.getElementById('qt-all');
  if (!S || !nowEl || !allEl) return;
  nowEl.textContent = fmtClock(qElapsed(S));
  allEl.textContent = fmtClock(allElapsed(S));
  const reviewLeft = document.getElementById('review-left');
  if (reviewLeft && S.reviewDurationMs) {
    const left = Math.max(0, S.reviewDurationMs - allElapsed(S));
    reviewLeft.textContent = fmtClock(left);
    reviewLeft.parentElement.classList.toggle('low', left <= 5 * 60000);
    if (left <= 0 && !S._grading && !S._revPicking) finishTimedReview(S, false);
  }
  syncClockUi(S);
}
function startClock() {
  stopClock();
  const S = state.session;
  if (!S || !document.getElementById('qtimer')) return;
  if (S.reviewEnded) { clockPause(S); return; }
  clockResume(S);                  // 进入答题 / 换题 / 从别的页面回来都自动继续
  tickClock();
  qtLoadToday();
  CLOCK_TIMER = setInterval(tickClock, 500);
}
function stopClock() {
  if (CLOCK_TIMER) { clearInterval(CLOCK_TIMER); CLOCK_TIMER = null; }
}
/* 离开练习：结算本段运行时间并暂停；重进时 startClock 从暂停处继续 */
function pauseClock() {
  const S = state.session;
  if (S) clockPause(S);
  stopClock();
  stopReviewCountdown();
  // 先答后对中途离开：把已选答案先落库，回溯里能看到「做到哪、选了什么」
  if (S && isDeferred(S) && !S.submitted && S.answers) {
    const now = Date.now();
    if (!S.markAt || now - S.markAt > 60000) {
      const items = (S.queue || []).map((c, i) => {
        const ch = S.answers[c.id];
        if (!ch) return null;
        return {
          qid: c.qid, choice: ch, correct: 0, timeout: 0, pos: i + 1,
          ms: Math.round((S.spent && S.spent[c.id]) || (S.qQid === c.id ? qElapsed(S) : 0) || 0),
        };
      }).filter(Boolean);
      if (items.length) { S.markAt = now; markPractice(S, items); }
    }
  }
  try { saveSession(); } catch (e) { }
}
/* 左键点时间：暂停 / 继续 */
function toggleClockPause() {
  const S = state.session; if (!S) return;
  if (isClockPaused(S)) { clockResume(S); startClock(); }
  else { clockPause(S); stopClock(); }
  syncClockUi(S);
  if (S.mode === 'exam' && S.examDeadline) startExamCountdown();   // 剩余计时立刻按暂停/继续后的口径重算
  stSync();                        // 暂停期间不算学习时长
  try { saveSession(); } catch (e) { }
}

/* ---------- 学习时长：分三段计时的连续累计 ----------
   不做「题数 × 平均时长」估算，按秒实时累计：只要停留在答题页 / 解析页且标签页可见就计入，
   点计时胶囊暂停、切到后台、回到总览或设置页则停止。每 10 秒把增量上报一次（离开页面时立刻上报），
   服务端按天累加进 study_time 表，总览面板据此显示「今日学习时长 / 总学习时长」。

   一天的时间被切成三段（互斥、加起来等于总时长）：
   · review   复习到期里回忆自评的那段时间（不含展开解析之后）
   · analysis 看解析：揭晓/展开解析之后的答题页，练习与模考报告，逐题解析页
              （练习报告的「全部/错题解析」、今日回溯的看解析、模考记录报告），
              以及真题浏览/详情/考点/疑点/错题本/收藏/材料等所有回看题目与解析的页面
   · answer   其余在答题纸上、还没揭晓答案的时间 = 做题
   「时间花在哪」这件事只看这三段：复盘时能直接看出是刷题不够还是解析看太久。
   判断以「当前屏幕实际渲染的界面」为准：练习、报告、逐题解析都是就地渲染、不改 hash 的，
   只按 hash 或残留的 state.session 判断会漏记（今日回溯打开解析）或把解析错记成做题。 */
const ST_ANALYSIS_ROUTES = new Set(['#/detail', '#/browse', '#/kadian', '#/doubts',
  '#/today', '#/wrongbook', '#/favorites', '#/materials', '#/exam']);
const ST = {
  acc: { answer: 0, analysis: 0, review: 0 },
  sent: { answer: 0, analysis: 0, review: 0 },
  last: 0, timer: null, sending: false, p: null, pack: null,
};
/* 答题页是否就在屏幕上：练习是就地渲染的，进入练习大多不改 hash
   （总览「继续上次刷题」、今日回溯「重做本组」都不改），所以不能只看 hash。
   以计时胶囊为「答题页已就位」的信号最可靠。 */
function stOnPracticePage() {
  const S = state.session;
  return !!(S && !S.submitted && document.getElementById('qtimer'));
}
/* 报告页 / 逐题解析页是否在屏幕上：这两套界面（含今日回溯、模考记录里打开的）
   都在根节点挂了 data-kg-view="analysis"；老版本完成页 #session-done 同样算在读解析。
   不再按 hash 猜：这些界面大多是就地渲染的，hash 可能还停在 #/、#/today 或 #/study。 */
function stOnAnalysisView() {
  return !!(document.getElementById('session-done')
    || document.querySelector('#app-body [data-kg-view="analysis"]'));
}
function stCurrentKind() {
  const S = state.session;
  if (stOnPracticePage()) {                                 // 在答题纸上：看题就是做题，展开解析算看解析
    if (isRev(S) && S.phase !== 'answer') return 'review';
    return S.phase === 'answer' ? 'analysis' : 'answer';
  }
  if (stOnAnalysisView()) return 'analysis';                // 报告 / 逐题解析：一律算看解析
  const h = (location.hash || '#/').split('?')[0];
  if (ST_ANALYSIS_ROUTES.has(h)) return 'analysis';         // 回看题目与解析的页面
  return 'answer';
}
function stPending() {
  return Math.max(0, Math.round((ST.acc.answer - ST.sent.answer)
    + (ST.acc.analysis - ST.sent.analysis) + (ST.acc.review - ST.sent.review)));
}
function stShouldRun() {
  if (VIEWAS) return false;                                  // 看别人的数据不算我的学习时长
  if (document.hidden) return false;
  if (stOnPracticePage()) return !isClockPaused(state.session);   // 胶囊被手动暂停才停表
  if (stOnAnalysisView()) return true;                       // 报告 / 解析页：不管 hash 停在哪都记
  const h = (location.hash || '#/').split('?')[0];
  return ST_ANALYSIS_ROUTES.has(h);                          // 只认实际在看题/解析的页面，配置页不计
}
function stStep() {
  const t = Date.now(); const d = t - ST.last; ST.last = t;
  // 单次最多补 5 分钟：手机浏览器省电时会把手上的 1 秒心跳节流成 30–60 秒一次，
  // 原来截断在 10 秒，等于每 60 秒只记 10 秒（实测复习 40 分钟只记到 14 分钟）。
  // 真正「不在学」的时段由 document.hidden / 不在学习页挡住，不靠这个截断。
  if (d > 0) ST.acc[stCurrentKind()] += Math.min(d, 300000);
}
/* 常驻 1 秒心跳：该计时就累加，不该计时只把时间基准推后（不补算），
   这样在答题页 / 解析页 / 报告页之间来回切换都不会漏计或重复计。 */
function stTick() {
  if (!stShouldRun()) { ST.last = Date.now(); return; }
  stStep();
  if (stPending() >= 10000) stFlush(false);
}
function stBoot() {
  if (ST.timer) return;
  ST.last = Date.now();
  ST.timer = setInterval(stTick, 1000);
}
/* 手机浏览器省电时会把 setInterval 节流到 30–60 秒一次，只靠心跳记账会漏一大截。
   用户每按一次键 / 点一下屏幕都顺手结一次账，交互越密集误差越小。 */
['pointerdown', 'keydown', 'touchstart'].forEach(ev => document.addEventListener(ev, () => {
  try { stTick(); } catch (e) { }
}, { passive: true, capture: true }));
function stSync() {
  // 离开学习页 / 切到后台：把还没上报的零头立刻落库（不再等 1 秒门槛、也不再等 10 秒心跳），
  // 回到总览时数字才对得上——这就是「中途退出后总览学习时长不更新」的那条路。
  if (!stShouldRun()) stFlush(false, true);
}
/* keepalive=true：关页面 / 切后台时用（页面销毁后请求仍会发完）；
   force=true：离开学习页时用，几百毫秒的零头也落库。
   只有服务端明确回 ok 才把本地增量记成「已上报」，否则下一次连本带利重发——
   以前非 2xx 也照记已上报，网络抖动一次就白丢一段时间。 */
/* 每次「未确认的增量」一个随机 id；网络失败重发时复用，服务端据此只记一次 */
function stRid() {
  return Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
}
function stFlush(keepalive, force) {
  if (ST.sending) return ST.p || Promise.resolve();
  // 上一次「发出去了但没收到 ok」的整包优先重发：rid 保持不变，服务端按 rid 去重。
  // 弱网下请求可能已经落库、只是响应丢了，重发若换个 rid 就会被记成第二遍。
  let pack = ST.pack;
  if (!pack) {
    const parts = {};
    let pend = 0;
    Object.keys(ST.acc).forEach(k => {
      const d = Math.round(ST.acc[k] - ST.sent[k]);
      if (d > 0) { parts[k] = d; pend += d; }
    });
    if (pend < (force ? 200 : 1000)) return Promise.resolve();   // 零头留着，下次一起报
    pack = ST.pack = { rid: stRid(), ms: pend, parts, upto: { ...ST.acc } };
  }
  ST.sending = true;
  // 请求挂死（弱网 / 后端卡住）不能把后续上报全堵住：15 秒没回就当失败，增量留着下轮重发
  const AC = (typeof AbortController !== 'undefined') ? new AbortController() : null;
  const timer = AC ? setTimeout(() => { try { AC.abort(); } catch (e) { } }, 15000) : null;
  const token = tok();
  const opt = { method: 'POST', keepalive: !!keepalive, headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ ms: pack.ms, parts: pack.parts, rid: pack.rid, token }) };
  if (AC) opt.signal = AC.signal;
  ST.p = fetch(withU('/api/study-time'), opt).then(r => (r && r.ok) ? r.json() : null).then(j => {
    if (j && j.ok) {
      Object.keys(ST.sent).forEach(k => { ST.sent[k] = pack.upto[k]; });
      ST.pack = null;                       // 已确认落库，下一轮重新算增量
    }
    if (j && typeof j.today_ms === 'number') {
      ST.todayMs = j.today_ms; ST.totalMs = j.total_ms || 0;
      ST.todayParts = j.today_parts || null;
      qtAcceptToday(token, j.today_ms);
    }
  }).catch(() => { /* 网络失败 / 超时：pack 留着，下次用同一个 rid 重发 */ })
    .then(() => { if (timer) clearTimeout(timer); ST.sending = false; ST.p = null; });
  return ST.p;
}
// 胶囊只显示已确认的今日总时长；沿用现有记账回执，不把待确认增量重复加进去。
let qtToday = null;
function qtTodayKey(token) { return token + '|' + new Date().toDateString(); }
function qtPaintToday(ms) {
  const box = document.getElementById('qt-today');
  if (!box) return;
  box.hidden = !Number.isFinite(ms);
  if (box.hidden) return;
  const n = Math.max(0, Math.floor(ms / 60000));
  const h = Math.floor(n / 60), m = n % 60;
  document.getElementById('qt-today-value').textContent = n ? (h ? `${h}h${m ? `${m}m` : ''}` : `${m}m`) : (ms > 0 ? '<1m' : '0m');
  document.getElementById('qt-today-text').textContent = '今日已学 ' + (h ? `${h} 小时${m ? ` ${m} 分钟` : ''}` : (n || !ms ? `${m} 分钟` : '不到 1 分钟'));
}
function qtLoadToday() {
  if (VIEWAS || !document.getElementById('qt-today')) return;
  const token = tok(); if (!token) return;
  const key = qtTodayKey(token);
  if (!qtToday || qtToday.key !== key) qtToday = { key, ms: null, loading: false };
  const item = qtToday;
  qtPaintToday(item.ms);
  if (item.loading || Number.isFinite(item.ms)) return;
  item.loading = true;
  fetch(withU('/api/study-time/stat?days=1'), { cache: 'no-store' }).then(r => r.ok ? r.json() : null).then(data => {
    if (qtToday !== item || VIEWAS || qtTodayKey(tok()) !== key || Number.isFinite(item.ms)) return;
    if (data && data.ok && data.today && Number.isFinite(data.today.ms)) {
      item.ms = data.today.ms;
      qtPaintToday(item.ms);
    }
  }).catch(() => {}).finally(() => { item.loading = false; });
}
function qtAcceptToday(token, ms) {
  if (VIEWAS || !token || token !== tok() || !Number.isFinite(ms)) return;
  const key = qtTodayKey(token);
  if (!qtToday || qtToday.key !== key) qtToday = { key, ms: null, loading: false };
  qtToday.ms = ms;
  qtPaintToday(ms);
}
/* 把手上未上报的时长送出去并等它落库（总览 / 统计页取数前调用，保证卡片数字当场就是准的） */
async function stSettle() {
  for (let i = 0; i < 3; i++) {
    try { await stFlush(false, true); } catch (e) { }
    if (!ST.sending) break;
  }
}
/* 时长展示：卡片里用带小号单位的形式，避免「1 小时 23 分」把大数字撑换行 */
function durHtml(ms) {
  const total = Math.max(0, Math.round((ms || 0) / 60000));
  if (total < 1) return (ms > 0 ? '&lt;1' : '0') + '<small>分</small>';
  if (total < 60) return total + '<small>分</small>';
  const h = Math.floor(total / 60), m = total % 60;
  return h + '<small>小时</small>' + (m ? m + '<small>分</small>' : '');
}

/* 紧凑时长：看板小卡片里用，避免「1 小时 30 分」被列宽截断 */
function durTight(ms) {
  const s = Math.max(0, Math.round((ms || 0) / 1000));
  if (s < 60) return s + 's';
  const m = Math.floor(s / 60), h = Math.floor(m / 60);
  if (!h) return m + 'm';
  return h + 'h' + (m % 60 ? (m % 60) + 'm' : '');
}

/* ---------- 学习时长三段：做题 / 看解析 / 复习 ----------
   服务端把每天的总时长拆成 answer / analysis / review 三段，旧数据单列为 other。 */
const TP_KINDS = [['answer', '做题', 'a'], ['analysis', '看解析', 'n'], ['review', '复习', 'r']];
function tpOther(parts, ms) {
  const s = (parts && ((parts.answer || 0) + (parts.analysis || 0) + (parts.review || 0))) || 0;
  return Math.max(0, (ms || 0) - s);
}
function tpLine(parts, ms) {
  const other = tpOther(parts, ms);
  const rows = TP_KINDS.filter(([k]) => (parts && parts[k]) > 0)
    .map(([k, label, cls]) => `<span><i class="tp-dot ${cls}"></i>${label} ${durTight(parts[k])}</span>`);
  if (other > 0) rows.push(`<span><i class="tp-dot o"></i>旧记录 ${durTight(other)}</span>`);
  return rows.length ? `<div class="tp-line">${rows.join('')}</div>` : '';
}

/* ---------- 功能2：限时模式倒计时 / 超时自动判错 ---------- */
function startLimitTimer(sec, qid) {
  const S = state.session; if (!S) return;
  // 同一题暂停过后重新渲染：按剩余时间接着走，而不是重新满血计时
  const reuse = qid && S.limitQid === qid && S.limitRemainMs > 0;
  const ms = reuse ? S.limitRemainMs : sec * 1000;
  stopLimitTimer();
  S.limitQid = qid || null;
  S.limitSec = Math.max(1, Math.round(ms / 1000));
  S.limitDeadline = Date.now() + ms;
  const box = document.getElementById('ctime-box'); if (!box) return;
  box.innerHTML = `<div class="ctime" id="ctime" title="本题限时剩余秒数"><span class="ct-ring" aria-hidden="true"></span><span id="ctime-n">${Math.ceil(S.limitSec)}</span></div>`;
  tickLimit();
  S.limitInterval = setInterval(tickLimit, 200);
}
function stopLimitTimer() {
  const S = state.session;
  if (S && S.limitInterval) { clearInterval(S.limitInterval); S.limitInterval = null; }
  if (S) { S.limitDeadline = 0; S.limitRemainMs = 0; }
}
function pauseLimitTimer(S) {
  if (!S || !S.limitInterval) return;
  clearInterval(S.limitInterval); S.limitInterval = null;
  S.limitRemainMs = Math.max(0, (S.limitDeadline || 0) - Date.now());
  S.limitDeadline = 0;
}
function resumeLimitTimer(S) {
  if (!S || S.limitInterval || !S.limitRemainMs) return;
  S.limitDeadline = Date.now() + S.limitRemainMs;
  S.limitRemainMs = 0;
  S.limitInterval = setInterval(tickLimit, 200);
}
function tickLimit() {
  const S = state.session; if (!S || !S.limitDeadline) return;
  const remain = Math.max(0, (S.limitDeadline - Date.now()) / 1000);
  const el = document.getElementById('ctime'); if (!el) return;
  const pct = Math.max(0, Math.min(100, remain / (S.limitSec || 1) * 100));
  el.style.setProperty('--v', pct.toFixed(1));
  el.classList.toggle('low', remain <= 10);
  const n = document.getElementById('ctime-n'); if (n) n.textContent = Math.ceil(remain);
  if (remain <= 0) { stopLimitTimer(); if (isDeferred(S)) deferredTimeout(); else timeoutCurrent(); }
}
async function timeoutCurrent() {
  const S = state.session, c = S.queue[S.idx];
  if (!S || !c) return;
  const dur = qElapsed(S);
  S.times.push(dur); stopLimitTimer();
  try { await POST('/api/grade', { id: c.id, grade: 1, timeout: 1, choice: '', gid: S.gid || '' }); } catch (e) { }
  markPractice(S, [{ qid: c.qid, choice: '', correct: 0, timeout: 1, ms: dur, pos: S.idx + 1 }]);
  S._tallyId = c.id;                     // 超时已计入本组「已答」，再看解析不重复计数
  S.tally.done++; S.tally.wrong++; S.timeoutN = (S.timeoutN || 0) + 1;
  refreshSide();
  S.graded = 1;
  renderNextBar();
  saveSession();
}

async function moreCards() {
  const S = state.session, p = new URLSearchParams();
  p.set('mode', S.mode); p.set('size', String((S.cfg && S.cfg.size) || (S.mode === 'review' ? 500 : loadSessionSize())));
  if (S.mode === 'review' && S.reviewDurationMs) p.set('timed', '1');
  const cfg = S.cfg || {};
  if (cfg.module) p.set('module', cfg.module);
  if (cfg.category) p.set('category', cfg.category);
  if (cfg.kadian) p.set('kadian', cfg.kadian);
  if (cfg.ref) p.set('ref', cfg.ref);
  let res = { cards: [] }; try { res = await API('/api/next?' + p); } catch (e) { }
  if (res.cards.length) { S.queue = res.cards; S.idx = 0; }
  else if (S.mode === 'review') S.reviewPoolDone = true;
}

/* ---------- 练习报告（先答后对交卷后） ---------- */
function fmtDur(ms) {
  const s = Math.round((ms || 0) / 1000);
  if (s < 60) return s + ' 秒';
  const m = Math.floor(s / 60), r = s % 60;
  return m + ' 分' + (r ? ' ' + r + ' 秒' : '');
}
function fmtStamp(d) {
  const p = n => String(n).padStart(2, '0');
  return `${d.getFullYear()}.${p(d.getMonth() + 1)}.${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}
/* 半环仪表盘：按正确率填充，颜色随正确率分档 */
function gaugeSvg(right, total) {
  const pct = total ? right / total : 0;
  const r = 80, cx = 100, cy = 100, len = Math.PI * r;
  const color = pct >= 0.8 ? 'var(--ok)' : pct >= 0.6 ? 'var(--brand)' : 'var(--bad)';
  return `<svg class="rp-gauge" viewBox="0 0 200 120" role="img" aria-label="答对 ${right} / ${total}">
    <path d="M ${cx - r} ${cy} A ${r} ${r} 0 0 1 ${cx + r} ${cy}" fill="none" stroke="var(--paper-2)" stroke-width="14" stroke-linecap="round"/>
    <path d="M ${cx - r} ${cy} A ${r} ${r} 0 0 1 ${cx + r} ${cy}" fill="none" stroke="${color}" stroke-width="14" stroke-linecap="round"
      stroke-dasharray="${(len * pct).toFixed(1)} ${len.toFixed(1)}"/>
    <text x="${cx}" y="62" text-anchor="middle" class="rp-g-l">答对</text>
    <text x="${cx}" y="96" text-anchor="middle" class="rp-g-n">${right}</text>
    <text x="${cx}" y="116" text-anchor="middle" class="rp-g-t">/${total}</text>
  </svg>`;
}
function renderReport(sessionOverride, archiveCtx) {
  stopClock();
  state.raDotsOpen = false;   // 回到报告后题号条恢复为单行滑动
  const S = sessionOverride || state.session; if (!S || !S.report) return;
  const R = S.report, rs = R.results, total = rs.length;
  const gradedRows = rs.filter(r => r.gradable !== false);
  const ungraded = rs.filter(r => r.gradable === false).length;
  const right = gradedRows.filter(r => r.chosen && r.right).length;
  const unanswered = rs.filter(r => !r.chosen).length;
  const wrong = gradedRows.filter(r => r.chosen && !r.right).length;
  const acc = gradedRows.length ? Math.round(right / gradedRows.length * 100) : 0;
  const spentMs = rs.reduce((a, r) => a + r.ms, 0) || R.totalMs;
  // 按模块分组统计
  const byMod = {};
  rs.forEach(r => {
    const k = r.card.module || '其他';
    const m = byMod[k] || (byMod[k] = { n: 0, graded: 0, right: 0, ms: 0 });
    m.n++;
    // 待核对题（gradable === false）只计入题数与用时，不参与正确率；老报告没有 gradable 字段，按可核对处理
    if (r.gradable !== false) m.graded++;
    if (r.gradable !== false && r.chosen && r.right) m.right++;
    m.ms += r.ms;
  });
  const cfg = S.cfg || {};
  const isExam = S.mode === 'exam';
  const scope = isExam
    ? ((S.examMeta && S.examMeta.mode === 'paper') ? '整卷真题' : '按规则混合出题')
    : ([cfg.module, cfg.category].filter(Boolean).join(' / ') || '全部模块');
  const practiceHref = S.mode === 'new' ? '#/study?mode=new' : '#/study';
  const backHref = archiveCtx ? (archiveCtx.backHref || '#/today?from=learn') : (isExam ? '#/exam' : practiceHref);
  const backLabel = archiveCtx ? (archiveCtx.backLabel || '返回学习记录') : (isExam ? '返回模考' : '返回练习');
  app.innerHTML = `
  <div class="report" data-kg-view="analysis" id="rp-report">
    <div class="rp-top">
      <a class="btn sm ghost" href="${backHref}">← ${backLabel}</a>
      <h1 style="margin:0">${isExam ? '模考报告' : '练习报告'}</h1><span></span>
    </div>
    <section class="card rp-hero">
      <span class="rp-acc ${gradedRows.length ? (acc >= 80 ? 'good' : acc >= 60 ? 'mid' : 'low') : 'mid'}">${gradedRows.length ? (isExam ? `参考正确率 ${acc}%` : `正确率 ${acc}%`) : '答案待补充'}</span>
      ${gaugeSvg(right, gradedRows.length)}
      <dl class="rp-meta">
        <div><dt>${isExam ? '试卷' : '练习类型'}</dt><dd>${isExam
          ? `${esc((S.examMeta && S.examMeta.title) || '模拟考试')}（${esc(scope)}）`
          : `${esc(MODE_LABEL[S.mode] || '练习')}（${esc(scope)}）· 先答后对`}</dd></div>
        <div><dt>交卷时间</dt><dd>${fmtStamp(R.submittedAt)}</dd></div>
      </dl>
    </section>
    <section class="card">
      <h2 class="rp-h">考试情况</h2>
      ${isExam ? '<p class="sub" style="margin:0 0 10px">本报告显示答题正确率；行测官方未公开统一的逐题赋分换算规则，因此不生成或改写标准分。</p>' : ''}
      ${R.returned ? `<p class="sub" style="margin:0 0 10px">未作答的 ${R.returned} 题已自动退回题库，不计入本次题数、正确率与学习记录。</p>` : ''}
      ${ungraded ? `<p class="rp-warn">${ungraded} 题暂无标准答案，已保存你的作答；这些题不计对错和复习计划。补充答案后即可重新核分。</p>` : ''}
      <div class="rp-stats">
        <div><span>一共</span><b class="c-brand">${total}<small>题</small></b></div>
        <div><span>答对</span><b class="c-ok">${right}<small>题</small></b></div>
        <div><span>答错</span><b class="c-bad">${wrong}<small>题</small></b></div>
        ${isExam || unanswered ? `<div><span>${ungraded ? '待核对' : '未答'}</span><b class="c-muted">${ungraded}${ungraded ? '<small>题</small>' : `<small>${unanswered} 题</small>`}</b></div>` : ''}
        <div><span>总用时</span><b class="c-brand">${fmtDur(spentMs)}</b></div>
      </div>
      ${Object.entries(byMod).map(([k, m]) => `
        <div class="rp-mod"><b>${esc(k)}</b>
          <span class="sub" style="margin:0">共 ${m.n} 题，答对 <em style="font-style:normal;color:var(--ok);font-weight:700">${m.right}</em> 题，正确率 ${m.graded ? Math.round(m.right / m.graded * 100) : 0}%${m.n > m.graded ? `（已核对 ${m.graded} 题）` : ''}，用时 ${fmtDur(m.ms)}</span>
          <div class="pbar"><i style="width:${m.graded ? m.right / m.graded * 100 : 0}%;background:var(--ok)"></i></div>
        </div>`).join('')}
      ${R.gradeFail ? `<p class="rp-warn">⚠ 有 ${R.gradeFail} 题的作答记录未能写入复习计划（网络异常），报告本身不受影响。</p>` : ''}
    </section>
    <section class="card">
      <div class="rp-card-head"><h2 class="rp-h" style="margin:0">答题卡</h2>
        <span class="rp-legend"><i class="lg-none"></i>未答 <i class="lg-ok"></i>答对 <i class="lg-bad"></i>答错 ${ungraded ? ' · 灰色为待核对' : ''}</span></div>
      <div class="rp-dots">${rs.map((r, i) => `<button type="button" class="rp-dot-wrap" data-i="${i}" title="第 ${i + 1} 题${r.chosen ? ' · 我选 ' + esc(r.chosen) : ' · 未答'}"><span class="rp-dot ${!r.chosen ? 'none' : r.gradable === false ? 'none' : r.right ? 'ok' : 'bad'}">${i + 1}</span><small>${r.chosen ? esc(r.chosen) : '—'}</small></button>`).join('')}</div>
      <p class="sub" style="margin:10px 0 0">点击题号可查看题目；有标准答案时可自评记忆强度，答案待补题目暂不进入复习计划。</p>
    </section>
    <div class="rp-actions">
      <button class="btn ghost big" id="rp-all">全部解析</button>
      <button class="btn ok big" id="rp-wrong" ${wrong === 0 ? 'disabled title="暂无已核对错题"' : ''}>错题解析${wrong ? `（${wrong}）` : ''}</button>
    </div>
    <div class="row" style="justify-content:center;margin-top:12px">
      <a class="btn ghost sm" href="${practiceHref}">再练一组</a>
      <a class="btn ghost sm" href="#/wrongbook">看错题本</a>
      <a class="btn ghost sm" href="#/">返回总览</a>
    </div>
  </div>`;
  window.scrollTo(0, 0);
  document.getElementById('rp-all').onclick = () => renderReportAnalysis('all', 0, S, archiveCtx);
  const wb = document.getElementById('rp-wrong'); if (wb) wb.onclick = () => renderReportAnalysis('wrong', 0, S, archiveCtx);
  app.querySelectorAll('.rp-dot-wrap').forEach(b => b.onclick = () => {
    const i = +b.dataset.i; renderReportAnalysis('all', i, S, archiveCtx);
  });
}
/* 交卷后的解析默认展开；仍可手动收起。
   结构与复习页同款（.rev-ana / .rev-fold / .rev-fold-body[hidden]）。
   ⚠ 折叠体只包解析，不包自评按钮与笔记，键盘 1/2/3/4 的记忆强度自评不受影响。 */
function anaFoldHtml(c) {
  const open = !!state.reportAnaOpen;
  return `<div class="rev-ana ra-ana">
      <button class="rev-fold" id="ra-ana-toggle" type="button" aria-expanded="${open ? 'true' : 'false'}">
        <span class="rev-fold-ico">${open ? '▾' : '▸'}</span><b>解析</b>
        <small>${open ? '点这里收起' : '点这里展开'}</small>
      </button>
      <div class="rev-fold-body" id="ra-ana-body" ${open ? '' : 'hidden'}>
        ${revealHtml(c)}
      </div>
    </div>`;
}
function toggleReportAna(force) {
  const next = (force === undefined) ? !state.reportAnaOpen : !!force;
  state.reportAnaOpen = next;
  const btn = document.getElementById('ra-ana-toggle');
  const body = document.getElementById('ra-ana-body');
  if (body) body.hidden = !next;
  if (btn) {
    btn.setAttribute('aria-expanded', String(next));
    const ico = btn.querySelector('.rev-fold-ico');
    if (ico) ico.textContent = next ? '▾' : '▸';
    const sm = btn.querySelector('small');
    if (sm) sm.textContent = next ? '点这里收起' : '点这里展开';
  }
  return next;
}
/* 解析浏览：filter=all|wrong，pos 为该列表内的位置。
   ctx 让「练习报告」与「今日回溯」共用同一套界面：
   back/backLabel/doneLabel 控制入口文案，history 时标出超时，grade=false 时隐藏记忆强度自评。 */
function analysisPage(rows, filter, pos, ctx) {
  ctx = ctx || {};
  const back = ctx.back || (() => renderReport(ctx.session, ctx.archiveCtx));
  const list = rows.map((r, i) => ({ r, i })).filter(x => filter === 'all' || (x.r.gradable !== false && !x.r.right));
  if (!list.length) return back();
  pos = Math.max(0, Math.min(list.length - 1, pos));
  // 解析默认展开；用户手动收起仅对当前题生效，翻题后重新展开
  state.reportAnaOpen = true;
  const { r, i } = list[pos], c = r.full;
  const verdict = r.gradable === false
    ? `<span class="tag learning">待核对${r.chosen ? ` · 你选 ${esc(r.chosen)}` : ' · 未作答'}</span>`
    : ctx.review
      ? (r.right ? `<span class="tag review">✓ 当时自评：记得 · 正确答案 ${esc(c.answer)}</span>`
        : `<span class="tag wrong-tag">✗ 当时自评：遗忘 · 正确答案 ${esc(c.answer)}</span>`)
      : r.timeout ? `<span class="tag wrong-tag">⏱ 超时${r.chosen ? ` · 你选 ${esc(r.chosen)}` : ''} · 正确答案 ${esc(c.answer)}</span>`
        : !r.chosen ? `<span class="tag learning">未作答 · 正确答案 ${esc(c.answer)}</span>`
          : r.right ? `<span class="tag review">✓ 答对 · 正确答案 ${esc(c.answer)}</span>`
            : `<span class="tag wrong-tag">✗ 你选 ${esc(r.chosen)} · 正确答案 ${esc(c.answer)}</span>`;
  // 题号条：默认单行横向滑动（当前题居中），题多时可点「展开」看整页矩阵
  const canExpand = list.length > 12;
  const dotsOpen = canExpand && !!state.raDotsOpen;
  app.innerHTML = `
  <div class="report" data-kg-view="analysis" id="rp-analysis">
    <div class="rp-top">
      <button class="btn sm ghost" id="ra-back">${ctx.backLabel || '← 返回报告'}</button>
      <b>${filter === 'all' ? '全部解析' : '错题解析'} · ${pos + 1} / ${list.length}</b>
      <span class="sub" style="margin:0">原第 ${i + 1} 题</span>
    </div>
    <div class="ra-nav ${dotsOpen ? 'expanded' : ''}" id="ra-nav">
      <div class="rp-dots compact" id="ra-dots" aria-label="题号导航">${list.map((x, k) => `<button type="button" class="rp-dot ${x.r.gradable === false || !x.r.chosen ? 'none' : x.r.right ? 'ok' : 'bad'} ${k === pos ? 'cur' : ''}" data-k="${k}">${x.i + 1}</button>`).join('')}</div>
      ${canExpand ? `<button type="button" class="ra-dots-toggle" id="ra-dots-toggle" aria-expanded="${dotsOpen ? 'true' : 'false'}">${dotsOpen ? '收起' : '展开'}</button>` : ''}
    </div>
    <article class="card">
      <div class="qhead">
        <span class="tag">${esc(c.module)}/${esc(c.category)}</span>
        <span class="tag">${esc(srcLabel(c))}</span>
        ${verdict}
        <span class="sub" style="margin:0">用时 ${fmtDur(r.ms)}</span>
      </div>
      ${c.material ? `<details class="material-wrap"><summary style="cursor:pointer;color:var(--brand);margin-bottom:8px">📄 给定材料</summary><div class="material">${c.material}</div></details>` : ''}
      <div class="stem">${c.stem || '<i>（题干为图片，见下方选项）</i>'}</div>
      <div class="opts">${c.options.map(o => { const ok = optIsAnswer(o, c.answer); return `<div class="opt ${ok ? 'show-ans' : ''} ${r.chosen === o.key && ok ? 'correct' : ''} ${r.chosen === o.key && !ok ? 'wrong' : ''}">
        <span class="k">${o.key}</span><span class="body">${optBody(o)}</span>
        ${ok ? '<span class="opt-picked ok">正确答案</span>' : (r.chosen === o.key ? '<span class="opt-picked bad">你的选择</span>' : '')}
      </div>`; }).join('')}</div>
      <div class="qtools" style="margin-top:14px">
        <button class="qtool ${c.fav ? 'on' : ''}" id="ra-fav">${c.fav ? '★ 已收藏' : '☆ 收藏'}</button>
        <a class="qtool" href="#/detail?id=${c.id}">🔍 完整标注</a>
        <button class="qtool ra-push" data-qn="${c.id}" data-qid="${esc(c.qid || '')}">📤 推题</button>
      </div>
      ${ctx.grade === false ? '' : (r.gradable === false
        ? `<div class="rp-grade" id="ra-grade">
        <span>记忆强度</span>
        <span class="g-tip">答案待补充，暂不计入复习计划；补充答案后可重新核分</span>
      </div>` : !r.chosen && ctx.history !== true
        ? `<div class="rp-grade" id="ra-grade">
        <span>记忆强度</span>
        <span class="g-tip">这题没作答，不计入复习计划；想练它就回到练习里重新抽一次</span>
      </div>`
        : `<div class="rp-grade" id="ra-grade">
        <span>记忆强度</span>
        ${GRADE_DEF.map((g, k) => `<button type="button" class="gbtn ${r.rated && r.grade === g.v ? 'on' : ''}" data-g="${g.v}" ${r.rated ? 'disabled' : ''}>${k + 1} ${g.n}</button>`).join('')}
        <span class="g-tip" id="ra-grade-tip">${r.rated ? '已写入复习计划' : `自评后写入复习计划（键盘 1/2/3/4）· 不自评则按「${r.right ? '一般' : '忘记'}」记录`}</span>
      </div>`)}
      ${noteBox(c)}
      ${anaFoldHtml(c)}
    </article>
    <div class="row deferred-nav">
      <button class="btn ghost" id="ra-prev" ${pos === 0 ? 'disabled' : ''}>← 上一题</button>
      ${pos < list.length - 1 ? `<button class="btn" id="ra-next">下一题 →</button>` : `<button class="btn ok" id="ra-done">${ctx.doneLabel || '返回报告'}</button>`}
    </div>
  </div>`;
  window.scrollTo(0, 0);
  const dots = document.getElementById('ra-dots');
  const nav = document.getElementById('ra-nav');
  // 把当前题滚到可视区中间（只改容器 scrollLeft，不动整页位置）
  const placeCur = () => {
    if (!dots || !nav || nav.classList.contains('expanded')) return;
    if (dots.scrollWidth <= dots.clientWidth + 1) return;
    const cur = dots.querySelector('.rp-dot.cur');
    if (!cur) return;
    const left = cur.getBoundingClientRect().left - dots.getBoundingClientRect().left + dots.scrollLeft;
    dots.scrollLeft = Math.max(0, left - (dots.clientWidth - cur.offsetWidth) / 2);
  };
  placeCur();
  if (dots) dots.addEventListener('wheel', e => {
    if (dots.scrollWidth <= dots.clientWidth + 1 || Math.abs(e.deltaY) <= Math.abs(e.deltaX)) return;
    const d = e.deltaY, max = dots.scrollWidth - dots.clientWidth;
    if ((d < 0 && dots.scrollLeft <= 0) || (d > 0 && dots.scrollLeft >= max - 1)) return; // 到头了就把滚动还给页面
    e.preventDefault();
    dots.scrollLeft += d;
  }, { passive: false });
  const dToggle = document.getElementById('ra-dots-toggle');
  if (dToggle) dToggle.onclick = () => {
    const open = !(canExpand && state.raDotsOpen);
    state.raDotsOpen = open;
    nav.classList.toggle('expanded', open);
    dToggle.textContent = open ? '收起' : '展开';
    dToggle.setAttribute('aria-expanded', String(open));
    if (!open) placeCur();
  };
  const go = k => analysisPage(rows, filter, k, ctx);
  document.getElementById('ra-back').onclick = back;
  const anaToggle = document.getElementById('ra-ana-toggle');
  if (anaToggle) anaToggle.onclick = () => toggleReportAna();
  document.getElementById('ra-prev').onclick = () => go(pos - 1);
  const nx = document.getElementById('ra-next'); if (nx) nx.onclick = () => go(pos + 1);
  const dn = document.getElementById('ra-done'); if (dn) dn.onclick = back;
  app.querySelectorAll('.rp-dot[data-k]').forEach(b => b.onclick = () => go(+b.dataset.k));
  document.getElementById('ra-fav').onclick = async () => {
    const on = !c.fav;
    try { await POST('/api/fav', { id: c.id, on }); } catch (e) { alert('收藏失败：' + e); return; }
    c.fav = on ? 1 : 0;
    const b = document.getElementById('ra-fav'); b.classList.toggle('on', on); b.textContent = on ? '★ 已收藏' : '☆ 收藏';
    refreshSide();
  };
  const rap = document.querySelector('.ra-push');
  if (rap) rap.onclick = () => openPushDialog(c.id, c.qid, (c.module || '') + (c.category ? ' · ' + c.category : ''));
  bindNoteBox(app, c);        // 看解析时直接看到 / 编辑本题笔记（与练习、完整标注同一份）
  // 记忆强度自评：点按钮或按 1/2/3/4
  const gbox = document.getElementById('ra-grade');
  if (gbox) {
    gbox.querySelectorAll('.gbtn').forEach(b => b.onclick = () => rateReportItem(r, +b.dataset.g, gbox));
    // 未作答的题没有自评按钮：键盘 1-4 也不该给它写分数
    state.gradeCtx = (r.rated || !r.chosen) ? null : (g => rateReportItem(r, g, gbox));
  }
}
/* 答题和报告在 #app 就地渲染。链接指向当前 hash 时，直接走正常路由的离页清理与渲染。 */
document.addEventListener('click', (e) => {
  if (e.defaultPrevented || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
  if (!state.session) return;
  const a = e.target && e.target.closest ? e.target.closest('a[href^="#/"]') : null;
  if (!a || (a.target && a.target !== '_self') || a.hasAttribute('download')) return;
  if (a.getAttribute('href') !== (location.hash || '#/')) return;
  e.preventDefault();
  saveSession();
  nav();
});

/* 练习报告的解析入口（行为与改造前一致） */
function renderReportAnalysis(filter, pos, sessionOverride, archiveCtx) {
  const S = sessionOverride || state.session; if (!S || !S.report) return;
  analysisPage(S.report.results, filter, pos, {
    session: S, archiveCtx,
    grade: archiveCtx ? false : undefined,
    back: () => renderReport(S, archiveCtx),
  });
}

/* 今日回溯：点某一组 → 直接用「交卷后解析」那套界面看这组的每一题 */
async function rvGroupAnalysis(gid, filter, pos, day, directAnalysis = false) {
  let d;
  const dayArg = day ? '&day=' + encodeURIComponent(day) : '';
  try { d = await API('/api/practice/group?full=1&gid=' + encodeURIComponent(gid) + dayArg); }
  catch (e) { alert('加载失败：' + (e.message || e)); return; }
  let gp = d.group || {}, items = (d.items || []).filter(it => !it.dropped);
  if (gp.mode === 'exam' && gp.state === 'done' && gp.answer_ready && gp.pending_regrade) {
    try {
      await POST('/api/practice/regrade', { gid });
      d = await API('/api/practice/group?full=1&gid=' + encodeURIComponent(gid) + dayArg);
      gp = d.group || gp;
      items = (d.items || []).filter(it => !it.dropped);
    } catch (e) { alert('答案已补齐，但重新核分失败：' + (e.message || e)); }
  }
  const rows = items.map(it => {
    const answer = String((it.card && it.card.answer) || it.answer || '').trim();
    const gradable = /^[A-F]$/i.test(answer);
    const chosen = String(it.choice || '').toUpperCase();
    return {
      chosen,
      right: gradable && !!chosen && chosen === answer.toUpperCase(),
      gradable,
      timeout: !!it.timeout,
      ms: it.ms || 0,
      rated: true,
      full: it.card || {},
    };
  });
  if (!rows.length) { alert('这组没有题目记录'); return; }
  const archiveCtx = { backHref: '#/today?' + buildQ({ date: day || '', from: 'learn' }), backLabel: '学习记录' };
  const reportRows = rows.map((r, i) => ({
    card: r.full, full: r.full, chosen: r.chosen, right: r.right, gradable: r.gradable,
    ms: r.ms, timeout: r.timeout, rated: true,
  }));
  const report = {
    results: reportRows,
    submittedAt: new Date(String(gp.ended || gp.started || '').replace(' ', 'T')),
    totalMs: items.reduce((sum, item) => sum + (Number(item.ms) || 0), 0),
  };
  const archivedSession = {
    mode: gp.mode === 'exam' ? 'exam' : 'history',
    cfg: { title: gp.title || '模拟考试', module: '', category: '' },
    examMeta: { title: gp.title || '模拟考试', mode: gp.scope ? 'paper' : 'mixed' },
    report,
  };
  if (gp.mode === 'exam' && !directAnalysis) {
    const archivedCtx = {
      backHref: archiveCtx.backHref,
      backLabel: '学习记录',
      back: () => rvGroupAnalysis(gid, 'all', 0, day),
    };
    renderReport(archivedSession, archivedCtx);
    return;
  }
  analysisPage(rows, filter || 'all', pos || 0, {
    back: () => viewToday(),
    backLabel: '← 返回今天',
    doneLabel: '返回今天',
    grade: false,
    review: gp.mode === 'review',
  });
}

async function finishSession() {
  captureInk();                       // 本组结束：最后一题的笔迹先收好，随后整组清除
  const S0 = state.session; if (S0) clockPause(S0);
  stopReviewCountdown();
  if (S0) endPractice(S0);            // 回溯：本组标记为已完成并记下总用时
  stopClock();
  clearInkStore();
  clearUlStore();
  const S = state.session;
  // 练习模式看对错；复习模式不记对错（tally 一直是 0），改看「本组几题、评了几题」
  const revMode = isRev(S);
  const total = revMode ? S.queue.length : S.tally.done;
  const right = S.tally.right, wrong = S.tally.wrong;
  const revGraded = revMode ? S.queue.filter(x => ((S.rev || {})[x.id] || {}).g).length : 0;
  const acc = total ? Math.round(right / total * 100) : 0;
  const doneLine = revMode
    ? (S.reviewDurationMs || S.reviewTarget ? `已复习 ${Math.max(0, +S.reviewCount || 0)} 题（已评分）` : `本轮复习 ${total} 题 · 已评掌握程度 ${revGraded} 题${revGraded < total ? ` · 还有 ${total - revGraded} 题没评（会留在复习计划里）` : ' · 全部评完 👍'}`)
    : `本轮练习 ${total} 题 · 对 ${right} · 错 ${wrong}`;
  let timing = '';
  if (S.limitOn && S.times && S.times.length) {
    const sum = S.times.reduce((a, b) => a + b, 0);
    const avg = sum / S.times.length / 1000;
    const tm = Math.floor(sum / 1000 / 60), ts = Math.round(sum / 1000 % 60);
    // 功能2：正确率对比（本次限时 vs 平时不限时整体）；平时口径取「首次作答」，复习成绩不混进来
    let cmp = '';
    try {
      const accData = await API('/api/accuracy/v2');
      const f = accData.first || {};
      const baseAcc = f.n ? Math.round(f.acc) : null;
      if (baseAcc !== null) {
        const diff = acc - baseAcc;
        const cls = diff >= 0 ? 'var(--ok)' : 'var(--bad)';
        cmp = `<p style="margin-top:6px">平时不限时正确率 <b style="color:var(--muted)">${baseAcc}%</b> · 本次限时 <b style="color:${cls}">${acc}%</b>（${diff >= 0 ? '+' : ''}${diff}）</p>`;
      }
    } catch (e) { }
    timing = `<p>总用时 ${tm} 分 ${ts} 秒 · 平均单题 ${avg.toFixed(1)}s · 本组正确率 <b style="color:${acc >= 60 ? 'var(--ok)' : 'var(--warn)'}">${acc}%</b>${S.timeoutN ? ` · 超时 <b style="color:var(--bad)">${S.timeoutN}</b> 次` : ''}</p>${cmp}`;
  }
  app.innerHTML = `<div class="empty" id="session-done"><div class="big">🏁</div>
    <h2>本组完成！</h2>
    <p>${doneLine}</p>
    ${timing}
    <div class="row"><a class="btn ok" href="#/review">继续复习到期</a>
      <a class="btn" href="#/study">练习更多新题</a>
      <a class="btn ghost" href="#/wrongbook">看错题本</a>
      <a class="btn ghost" href="#/">返回总览</a></div></div>`;
}

/* 离开页面（切标签、最小化、关闭、刷新）同样算「退出」，暂停并保存；
   回到页面且还停在答题页时自动继续，和切换菜单的行为一致。 */
document.addEventListener('visibilitychange', () => {
  ST.last = Date.now();                            // 先推后基准，隐藏期间的时间不补算
  stSync();
  if (document.hidden) stFlush(true, true);        // 切走前把已累计的学习时长报上去
  const S = state.session;
  if (!S || S.submitted) {
    // 没在答题：回到前台时看看另一台设备有没有新进度（比如 PC 上退出了、手机接着做）
    if (!document.hidden && Date.now() - SS_LAST_MERGE > 20000) {
      sessionMergeFromCloud().then(changed => {
        if (changed && !state.session && (location.hash === '#/' || location.hash === '')) nav().catch(() => { });
      }).catch(() => { });
    }
    return;
  }
  if (document.hidden) { captureInk(); clockPause(S); stopClock(); try { saveSession(); } catch (e) { } sessionBeacon(); }
  else if (document.getElementById('qtimer')) { startClock(); if (S.reviewDurationMs) startReviewCountdown(); }
});
window.addEventListener('pagehide', () => {
  try { flushReportGrades(true); } catch (e) { }   // 关页面：未自评的题也要写进复习计划
  try { stFlush(true, true); } catch (e) { }       // 关页面：学习时长立即落库，不等下一次心跳
  const S = state.session;
  if (!S || S.submitted) return;
  captureInk();
  clockPause(S);
  try { saveSession(); } catch (e) { }
  sessionBeacon();                                 // 进度也要立刻送走，换设备才接得上
});

/* keyboard */
document.addEventListener('keydown', (e) => {
  // Ctrl/Cmd+B：收起 / 展开左侧功能栏（唯一需要放行的组合键）
  if ((e.ctrlKey || e.metaKey) && !e.altKey && (e.key === 'b' || e.key === 'B')) {
    if (window.innerWidth > 820) { e.preventDefault(); toggleNavFit(); }
    return;
  }
  // 组合键与输入法组字一律不当作答 / 不自评：
  // PC 上划完线顺手 Ctrl+C 复制选中的文字，e.key 就是 c，曾被当成「按 C 选答案」，
  // 而且选完还会自动跳下一题，看起来完全像「划线把选项选上了」。Ctrl+A / Ctrl+D / Ctrl+1~4 同理。
  if (e.ctrlKey || e.metaKey || e.altKey || e.isComposing || e.keyCode === 229) return;
  const S = state.session;
  const typing = !!(e.target && (e.target.tagName === 'TEXTAREA' || e.target.tagName === 'INPUT'
    || e.target.isContentEditable || (e.target.closest && e.target.closest('.ink-text-editor'))));
  // 先答后对复盘页：1/2/3/4 自评记忆强度
  if (!typing && state.gradeCtx) {
    const g = GRADE_BY_KEY[e.key];
    if (g) { e.preventDefault(); state.gradeCtx(g); return; }
  }
  if (S && document.getElementById('opts')) {
    if (typing) return;
    // 选项揭晓后会重建 DOM，长按的后续回车可能已落到全局，不能因此再跳一题。
    if (e.repeat && e.key === 'Enter') return;
    const answerable = !isRev(S);
    // 复习：← / → 在题与题之间跳（← 回去改掌握程度，→ 前进）
    if (!answerable && (e.key === 'ArrowLeft' || e.key === 'ArrowRight')) {
      e.preventDefault(); revNav(e.key === 'ArrowRight' ? 1 : -1); return;
    }
    if (isDeferred(S)) {
      if (S.submitted) return;
      const k = e.key.toUpperCase();
      const o = 'ABCDEF'.includes(k) && (S.queue[S.idx].options || []).find(x => x.key.toUpperCase() === k);
      if (o) { e.preventDefault(); deferredChoose(o.key); }
      else if (e.key === 'ArrowRight') { e.preventDefault(); deferredGoto(S.idx + 1); }
      else if (e.key === 'ArrowLeft') { e.preventDefault(); deferredGoto(S.idx - 1); }
      return;
    }
    // —— 复习模式的键盘流（2026-11-25 用户指定）——
    // 选项固定展开，不再有「空格展开选项」；空格在复习页不做任何事，避免误吞页面滚动
    // 1-4：作答前选 A / B / C / D，作答后选掌握程度，选完自动下一题
    // 0：展开 / 收起解析；← / → 换题；回车：作答前揭晓答案，作答后进下一题
    if (!answerable) {
      const c0 = S.queue[S.idx];
      const opts0 = (S.full && S.full.options) || c0.options || [];
      const k0 = e.key.toUpperCase();
      if (S.phase === 'question') {
        if (e.key === '0') { e.preventDefault(); doReveal(); return; }
        const optK = (KEY2OPT[e.key] || k0);
        const o0 = 'ABCDEF'.includes(optK) && opts0.find(x => String(x.key).toUpperCase() === optK);
        if (o0) { e.preventDefault(); revPick(o0.key); return; }
        if (e.key === 'Enter') { e.preventDefault(); doReveal(); return; }
        return;
      }
      if (e.key === '0') { e.preventDefault(); toggleRevFold(); return; }
      const gq = GRADE_BY_KEY[e.key];
      if (gq) { e.preventDefault(); doGrade(gq); return; }
      if (e.key === 'Enter') { e.preventDefault(); revNav(1); return; }
      return;
    }
    if (S.phase === 'answer') {
      if (S.graded) {   // 已评分：空格/回车进入下一题
        if (e.key === ' ' || e.key === 'Enter') { e.preventDefault(); nextCard(); }
      } else {
        const g = GRADE_BY_KEY[e.key];
        if (g) { e.preventDefault(); doGrade(g); }
      }
    }
  }
});

/* ---------- browse ---------- */
/* 题库切换条：全部题库 / 内置真题库 / 各导入题库（导入题库有自己的分类，如「题集」） */
function bankBarHtml(f) {
  const banks = BOOT.qbanks || [];
  const cur = f.bank || '';
  const link = (bk) => '#/browse?' + buildQ({ bank: bk, only: f.only });
  const btn = (bk, label, n) => `<a class="btn sm ${cur === bk ? 'ok' : 'ghost'}" href="${link(bk)}">${label}${n !== null && n !== undefined ? ` <span style="opacity:.7">${n.toLocaleString()}</span>` : ''}</a>`;
  if (!banks.length) return '';
  return `<div class="row" style="margin-bottom:12px;gap:8px;flex-wrap:wrap;align-items:center">
    <span class="sub" style="margin:0">题库</span>
    ${btn('', '全部题库', BOOT.total)}
    ${btn('builtin', '内置真题库', BOOT.builtin)}
    ${banks.map(b => btn(b.id, esc(b.name), b.total)).join('')}
  </div>`;
}

async function viewBrowse(extra) {
  const q = new URLSearchParams(location.hash.split('?')[1] || '');
  const f = {
    module: q.get('module') || '', category: q.get('category') || '', kadian: q.get('kadian') || '',
    region: q.get('region') || '', year: q.get('year') || '', q: q.get('q') || '',
    only: q.get('only') || '', page: +(q.get('page') || 1),
    bank: q.get('bank') || '', group: q.get('group') || '',
  };
  loading('查询中…');
  const pending = app.firstElementChild;
  const [fac, res] = await Promise.all([API('/api/facets'), API('/api/browse?' + buildQ(f))]);
  if (pending !== app.firstElementChild) return;
  const banks = BOOT.qbanks || [];
  const bankView = !!(f.bank && f.bank !== 'builtin');
  const bankInfo = bankView ? banks.find(b => b.id === f.bank) : null;
  const heading = f.only === 'wrong' ? '错题本' : f.only === 'fav' ? '我的收藏'
    : f.only === 'discarded' ? '已丢弃的题' : f.only === 'ignored' ? '已忽略题目'
      : bankInfo ? bankInfo.name : f.bank === 'builtin' ? '真题浏览 · 内置真题库' : '真题浏览';
  const dFrom = f.only === 'wrong' ? '&from=wrong' : f.only === 'fav' ? '&from=fav' : '';   // 详情页可翻上/下一题
  const actionBtn = f.only === 'wrong' ? `<a class="btn ok" href="#" onclick="startSession({mode:'wrong'});return false;">▶ 只练错题</a>`
    : f.only === 'fav' ? `<a class="btn ok" href="#" onclick="startSession({mode:'fav'});return false;">▶ 只练收藏</a>`
      : bankView || f.bank === 'builtin' ? `<span class="row"><a class="btn sm ok" href="#/study?mode=new&bank=${encodeURIComponent(f.bank)}">练本库新题</a>${bankView ? `<a class="btn sm ghost" href="#/bank/manage?id=${encodeURIComponent(f.bank)}">题库设置</a>` : ''}</span>` : '';
  const droppedN = res.discarded || 0;
  const groupLabel = (bankInfo && bankInfo.group_label) || '分类';
  const go = () => goBrowse({
    module: bankView ? '' : val('b-mod'), category: bankView ? '' : val('b-cat'),
    region: bankView ? '' : val('b-region'), year: bankView ? '' : val('b-year'),
    // 考点名：输入框里是库中完整考点值（考点导航/薄弱考点点进来会回填）→ 服务端精确匹配，
    // 题数与考点卡片一致；手输片段/关键词时服务端自动退回 LIKE 模糊匹配。
    // 换别的筛选条件时保留当前输入值，要取消点页头「限定考点」横幅里的「清除」。
    q: val('b-q'), kadian: bankView ? '' : val('b-kd'),
    bank: f.bank, group: bankView ? val('b-group') : '', only: f.only, page: 1,
  });
  app.innerHTML = `
  <div class="folio workspace browse-workspace">
  ${workspaceHead(heading, bankInfo ? `按题库${groupLabel}浏览` : '', '#/bank', '题库', actionBtn)}
  ${bankBarHtml(f)}
  <section class="workspace-panel browse-search">
    <h2>${uiIcon('browse')}搜索题干</h2>
    <div class="filters">
      <label class="fld">模块<select id="s-mod"><option value="">全部</option>
        ${BOOT.modules.map(m => `<option ${f.module === m.module ? 'selected' : ''}>${esc(m.module)}</option>`).join('')}</select></label>
      <label class="fld">大类<select id="s-cat"><option value="">全部</option>
        ${BOOT.categories.map(c => `<option ${f.category === c.category ? 'selected' : ''} value="${esc(c.category)}">${esc(c.category)}</option>`).join('')}</select></label>
      <label class="fld">关键词<input id="s-q" size="22" placeholder="如 增长率 / 下列表述正确" value="${esc(f.q)}"></label>
      <button class="btn" id="s-search">搜索</button>
    </div>
    <div id="search-hist" class="chipset"></div>
    <div id="search-results" aria-live="polite"></div>
  </section>
  <section class="workspace-panel browse-filter">
    <div class="workspace-panel-head"><h2>筛选列表</h2>
      <span class="row" style="gap:10px">
        ${f.only ? '<a class="work-text-link" href="#/browse">全部真题</a>' : '<a class="work-text-link" href="#/browse?only=discarded">已丢弃' + (droppedN ? ' · ' + droppedN : '') + '</a>'}
        <a class="work-text-link" href="#/browse?only=ignored">已忽略</a>
      </span>
    </div>
    <div class="filters">
    ${bankView ? `
    <label class="fld">${esc(groupLabel)}<select id="b-group"><option value="">全部${esc(groupLabel)}</option>
      ${((bankInfo && bankInfo.groups) || []).map(g => `<option ${f.group === g.key ? 'selected' : ''} value="${esc(g.key)}">${esc(g.key)}（${g.n}）</option>`).join('')}</select></label>
    ` : `
    <label class="fld">模块<select id="b-mod"><option value="">全部</option>
      ${BOOT.modules.map(m => `<option ${f.module === m.module ? 'selected' : ''}>${esc(m.module)}</option>`).join('')}</select></label>
    <label class="fld">大类<select id="b-cat"><option value="">全部</option>
      ${BOOT.categories.map(c => `<option ${f.category === c.category ? 'selected' : ''} value="${esc(c.category)}">${esc(c.category)}</option>`).join('')}</select></label>
    <label class="fld">地区<select id="b-region"><option value="">全部</option>
      ${fac.regions.map(r => `<option ${f.region === r ? 'selected' : ''}>${esc(r)}</option>`).join('')}</select></label>
    <label class="fld">年份<select id="b-year"><option value="">全部</option>
      ${fac.years.map(y => `<option ${f.year === y ? 'selected' : ''}>${esc(y)}</option>`).join('')}</select></label>
    <label class="fld">考点名<input id="b-kd" size="16" placeholder="完整考点名精确 / 片段模糊" value="${esc(f.kadian)}"></label>`}
    <label class="fld">关键词<input id="b-q" size="18" placeholder="关键字" value="${esc(f.q)}"></label>
    <button class="btn" id="b-go">应用筛选</button>
    </div>
  </section>
  ${(f.kadian && !bankView) ? `<div class="workspace-panel" style="margin-bottom:12px">🎯 限定考点：<b>${esc((f.kadian || '').split('/').pop())}</b>（共 ${res.total.toLocaleString()} 题 · 完整考点名精确匹配，片段按模糊匹配）<a class="linkback" href="#/browse" style="margin-left:10px">清除</a></div>` : ''}
  <div class="workspace-panel-head browse-result-head"><h2>题目列表</h2><span class="sub">匹配 ${res.total.toLocaleString()} 题</span></div>
  ${res.rows.length ? `<div class="card tbl-wrap cards workspace-table" tabindex="0" role="region" aria-label="题目列表"><table><thead><tr>
    <th>${bankView ? groupLabel + ' / 题号' : '考点 / 大类'}</th>
    ${bankView ? '' : '<th>地区</th><th>年份</th>'}<th>答</th><th>对错</th><th>状态</th><th>下次复习</th><th>★</th><th></th></tr></thead><tbody>
    ${res.rows.map(r => `<tr>
      ${bankView
      ? `<td data-label="题目"><b>${esc(r.bgroup || '')}${r.bno ? ' · 第 ' + r.bno + ' 题' : ''}</b><br><span class="tag">${esc(r.module)}/${esc(r.category)}</span></td>`
      : `<td data-label="考点"><b>${esc((r.kadian || '').split('/').pop().slice(0, 30))}</b><br><span class="tag">${esc(r.module)}/${esc(r.category)}</span></td>`}
      ${bankView ? '' : `<td data-inline data-label="地区">${esc(r.region)}</td><td data-inline data-label="年份">${esc(r.year)}</td>`}
      <td data-inline data-label="答" style="color:var(--ok);font-weight:800">${esc(r.answer)}</td>
      <td data-inline data-label="对错"><span style="color:var(--ok)">${r.correct || 0}</span>/<span style="color:var(--bad)">${r.wrong || 0}</span></td>
      <td data-inline data-label="状态"><span class="tag ${esc(r.status)}">${{ new: '未学', learning: '学习中', review: '复习中' }[r.status] || r.status}</span>${r.dropped ? ' <span class="tag dropped">🚫 已丢弃</span>' : ''}</td>
      <td data-inline data-label="复习">${r.status === 'new' ? '—' : esc(r.due) + (r.due <= BOOT.today ? ' ⏰' : '')} ${r.interval ? '<span class="tag">' + r.interval + 'd</span>' : ''}</td>
      <td data-inline data-label="">${r.fav ? '★' : ''}</td>
      <td data-inline data-label=""><div class="row" style="gap:8px;justify-content:flex-end"><a class="linkback" href="#/detail?id=${r.id}${dFrom}">详情</a>${f.only === 'discarded' ? `<button class="btn sm ghost row-restore" type="button" data-id="${r.id}">↺ 恢复</button>` : ''}${f.only === 'ignored' ? `<button class="btn sm ghost row-unignore" type="button" data-qid="${esc(r.qid)}" data-bank="${esc(f.bank || '')}">↺ 恢复进新题</button>` : ''}${bankView && f.only !== 'ignored' ? `<button class="btn sm ghost row-ignore" type="button" data-qid="${esc(r.qid)}" data-bank="${esc(f.bank)}">移出新题</button>` : ''}</div></td></tr>`).join('')}
  </tbody></table></div>` : '<div class="workspace-panel empty">没有符合条件的题目。可以调整筛选条件后再试。</div>'}
  ${pager(res.total, f.page, f)}
  </div>`;
  document.querySelectorAll('.row-restore').forEach(b => b.onclick = async () => {
    b.disabled = true;
    try {
      await POST('/api/discard', { id: +b.dataset.id, on: 0 });
      toast('已恢复 · 会重新回到抽题与复习计划');
      viewBrowse();
    } catch (e) { b.disabled = false; toast('恢复失败：' + (e.message || e)); }
  });
  document.querySelectorAll('.row-ignore').forEach(b => b.onclick = async () => {
    b.disabled = true;
    try {
      await POST('/api/qbanks/ignore', { bank: b.dataset.bank, qids: [b.dataset.qid], on: 1 });
      toast('已移出练习新题 · 仍可在本页浏览和复习');
      b.textContent = '已移出';
    } catch (e) { b.disabled = false; toast('操作失败：' + (e.message || e)); }
  });
  document.querySelectorAll('.row-unignore').forEach(b => b.onclick = async () => {
    b.disabled = true;
    try {
      await POST('/api/qbanks/ignore', { bank: b.dataset.bank, qids: [b.dataset.qid], on: 0 });
      toast('已恢复进练习新题');
      viewBrowse();
    } catch (e) { b.disabled = false; toast('恢复失败：' + (e.message || e)); }
  });
  document.getElementById('b-go').onclick = go;
  document.getElementById('s-search').onclick = runSearch;
  const sq = document.getElementById('s-q');
  if (sq) sq.addEventListener('keydown', e => { if (e.key === 'Enter') runSearch(); });
  renderSearchHist();
  if (f.q) runSearch();
}
/* ---------- 功能4：题干关键词搜题 ---------- */
async function runSearch() {
  const kw = (document.getElementById('s-q') || {}).value;
  if (!kw || !kw.trim()) { const b = document.getElementById('search-results'); if (b) b.innerHTML = '<div class="sub">输入关键词后回车或点击搜索</div>'; return; }
  const term = kw.trim();
  pushSearchHist(term); renderSearchHist();
  const m = val('s-mod'), c = val('s-cat');
  const p = new URLSearchParams(); p.set('q', term); if (m) p.set('module', m); if (c) p.set('category', c); p.set('size', '30');
  const box = document.getElementById('search-results');
  if (!box) return;
  const requestKey = p.toString();
  box.dataset.search = requestKey;
  box.innerHTML = '<p class="sub">正在搜索题干…</p>';
  let res;
  try { res = await API('/api/search?' + requestKey); }
  catch (e) {
    if (box.isConnected && box.dataset.search === requestKey) box.innerHTML = '<p class="sub">搜索暂时失败，请再试一次。</p>';
    return;
  }
  if (!box.isConnected || box.dataset.search !== requestKey) return;
  if (!res.rows.length) { box.innerHTML = `<div class="empty" style="padding:20px">没有匹配「${esc(term)}」的题干</div>`; return; }
  box.innerHTML = `<p class="sub">匹配 ${res.total} 题（显示前 ${res.rows.length} 条）· 点击卡片看完整标注</p>` +
    res.rows.map(r => `<a class="workspace-panel workspace-topic browse-hit" href="#/detail?id=${r.id}">
      <div class="row" style="justify-content:space-between"><b>${esc((r.kadian || '').split('/').pop().slice(0, 30))}</b>
        <span class="tag">${esc(r.module)}/${esc(r.category)}</span></div>
      <div class="sub" style="margin:6px 0">${esc(r.snippet)}…</div>
      <div class="row" style="gap:6px">
        <span class="tag ${r.status === 'new' ? 'new' : r.status}">${{ new: '未学', learning: '学习中', review: '复习中' }[r.status] || r.status}</span>
        ${r.wrong ? '<span class="tag learning">曾答错</span>' : ''}${r.fav ? '<span class="tag review">★</span>' : ''}
        <span class="sub" style="margin:0">正确答案 ${esc(r.answer)}</span></div>
    </a>`).join('');
}
function renderSearchHist() {
  const box = document.getElementById('search-hist'); if (!box) return;
  const h = loadSearchHist();
  box.replaceChildren();
  if (!h.length) return;
  const label = document.createElement('span');
  label.className = 'sub';
  label.textContent = '最近搜索：';
  box.append(label);
  for (const keyword of h) {
    if (typeof keyword !== 'string') continue;
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'qtool';
    button.textContent = keyword;
    button.onclick = () => fillSearch(keyword);
    box.append(button);
  }
}
function fillSearch(k) { const i = document.getElementById('s-q'); if (i) i.value = k; runSearch(); }

async function viewWrongbook() {
  loading();
  const st = await API('/api/wrongbook/stats');
  const list = await API('/api/browse?only=wrong&size=8').catch(() => ({ rows: [] }));
  const mkList = (rows) => rows.map(r => `<tr>
    <td><b>${esc((r.kadian || '').split('/').pop().slice(0, 30))}</b><br><span class="tag">${esc(r.module)}/${esc(r.category)}</span></td>
    <td>${esc(r.region)}</td><td>${esc(r.year)}</td>
    <td style="color:var(--ok);font-weight:800">${esc(r.answer)}</td>
    <td><span class="tag learning">错 ${r.wrong || 0}</span></td>
    <td>${r.status === 'new' ? '—' : esc(r.due) + (r.due <= BOOT.today ? ' ⏰' : '')}</td>
    <td><a class="linkback" href="#/detail?id=${r.id}&from=wrong">详情</a></td></tr>`).join('');
  app.innerHTML = `
  <div class="folio workspace wrong-workspace">
  ${workspaceHead('错题本', '连续两次自评「一般」或「熟悉」，题目会移出待重练队列。', '#/bank', '题库', '<button class="btn ok" id="wb-redo">开始错题重练</button>')}
  <div class="grid g3">
    <div class="card kpi bad"><div class="n">${st.total}</div><div class="l">📕 错题总数</div></div>
    <div class="card kpi ok"><div class="n">${st.mastered}</div><div class="l">✅ 已掌握</div></div>
    <div class="card kpi warn"><div class="n">${st.pending}</div><div class="l">🔁 待重练</div></div>
  </div>
  <div class="workspace-panel-head browse-result-head"><h2>最近错题</h2>
    <a class="work-text-link" href="#/browse?only=wrong">查看全部错题 ${uiIcon('arrow')}</a>
  </div>
  ${ (list.rows && list.rows.length) ? `<div class="card" style="padding:0;overflow:auto"><table><thead><tr>
    <th>考点 / 大类</th><th>地区</th><th>年份</th><th>答</th><th>状态</th><th>下次复习</th><th></th></tr></thead><tbody>
    ${mkList(list.rows)}</tbody></table></div>` : '<div class="workspace-panel empty">还没有错题，练习中答错的题会出现在这里。</div>' }
  </div>`;
  const rb = document.getElementById('wb-redo');
  if (rb) rb.onclick = () => startSession({ mode: 'wrongredo' });
}
function viewFavorites() {
  if (!location.hash.includes('only=fav')) { location.hash = '#/browse?only=fav'; return; }
  return viewBrowse();
}
function val(id) { const e = document.getElementById(id); return e ? e.value.trim() : ''; }
function buildQ(f) { const p = new URLSearchParams(); Object.entries(f).forEach(([k, v]) => { if (v) p.set(k, v); }); return p; }
function goBrowse(f) { location.hash = '#/browse?' + buildQ(f); }
function pager(total, page, f) {
  const pages = Math.ceil(total / 25); if (pages <= 1) return '';
  const mk = (p) => { const q = Object.assign({}, f, { page: p }); return `#/browse?${buildQ(q)}`; };
  return `<div class="pager">
    ${page > 1 ? `<a class="btn ghost" href="${mk(page - 1)}">← 上一页</a>` : ''}
    <span>第 ${page} / ${pages.toLocaleString()} 页</span>
    ${page < pages ? `<a class="btn ghost" href="${mk(page + 1)}">下一页 →</a>` : ''}</div>`;
}

/* ---------- detail ---------- */
async function viewDetail(id, from) {
  if (state.qdKey) { document.removeEventListener('keydown', state.qdKey); state.qdKey = null; }   // 换页先摘掉翻题快捷键
  loading();
  let d; try { d = await API('/api/question?id=' + id); } catch (e) { return fatal(e); }
  const c = d.card, s = d.srs;
  // 从错题本 / 收藏点进来时，可以在当前界面直接翻上/下一题，不用退回列表再点
  const seqFrom = (from === 'wrong' || from === 'fav') ? from : '';
  let seq = null, pos = -1;
  if (seqFrom) {
    try {
      const sq = await API('/api/idseq?only=' + seqFrom);
      seq = (sq.ids || []).map(Number);
      pos = seq.indexOf(+id);
      if (pos < 0) seq = null;                 // 不在序列里（刚被移出错题本等）：不显示翻页
    } catch (e) { seq = null; }
  }
  const navHref = k => `#/detail?id=${seq[k]}&from=${seqFrom}`;
  const backHref = seqFrom === 'wrong' ? '#/wrongbook' : seqFrom === 'fav' ? '#/favorites' : '';
  const backLabel = seqFrom === 'wrong' ? '错题本' : seqFrom === 'fav' ? '我的收藏' : '真题浏览';
  const topic = (c.kadian || c.bank_label || '').split('/').pop();
  app.innerHTML = `
  <article class="folio workspace workspace-review">
  ${workspaceHead(topic || '题目解析', c.paper, backHref || '#/browse', backLabel,
    backHref ? '' : '<button class="btn ghost" type="button" id="detail-back">返回上一页</button>')}
  <div class="qhead">
    <span class="tag">${esc(c.module)}/${esc(c.category)}</span>
    <span class="tag">${esc(srcLabel(c))}</span>
    <span class="tag ${esc(s ? s.status : 'new')}">${{ new: '未学', learning: '学习中', review: '复习中' }[s ? s.status : 'new'] || ''}</span>
    <span class="tag">下次复习 ${s ? esc(s.due) : '—'}</span>
    ${d.dropped ? '<span class="tag dropped">🚫 已丢弃</span>' : ''}
  </div>
  <div class="qtools">
    <button class="qtool ${c.fav ? 'on' : ''}" id="d-fav">${c.fav ? '★ 已收藏' : '☆ 收藏'}</button>
    <button class="qtool ${d.dropped ? 'on' : ''}" id="d-drop" title="丢弃后不再出现在练习中，可随时恢复">${d.dropped ? '↺ 已丢弃 · 点此恢复' : '🚫 丢弃本题'}</button>
    <button class="qtool ${c.doubt_status === 'resolved' ? 'on' : ''}" id="d-doubt">${c.doubt_status === 'resolved' ? '✓ 疑点已复核' : '⚑ 标记疑点已复核'}</button>
    <button class="qtool" id="d-push">📤 推题</button>
  </div>
  ${c.ask_model ? `<div class="askmodel">💡 问法模型：${esc(c.ask_model)}</div>` : ''}
  ${c.material ? `<details open class="material-wrap"><summary style="cursor:pointer;color:var(--brand);margin-bottom:8px">📄 给定材料</summary><div class="material">${c.material}</div></details>` : ''}
  <div class="stem">${c.stem}</div>
  <div class="opts">${c.options.map(o => { const ok = optIsAnswer(o, c.answer); return `<div class="opt ${ok ? 'show-ans' : ''}">
    <span class="k">${o.key}</span><span class="body">${optBody(o)}</span>
    ${ok ? '<span style="color:var(--ok);font-weight:800">✔</span>' : ''}</div>`; }).join('')}</div>
  <div class="answer-line right">正确答案：${esc(c.answer)}${ansHistHtml(c, '')}</div>
  ${noteBox(c)}
  <div class="reveal">
    ${aiAnalysisHtml(c.ai)}
    ${c.mother ? `<div class="sec mother"><h4>🧩 母题抽象</h4>${inlineMd(c.mother)}</div>` : ''}
    ${c.reasoning ? `<div class="sec"><h4>🔗 推理链</h4>${inlineMd(c.reasoning)}</div>` : ''}
    ${c.fastest ? `<div class="sec fastest"><h4>⚡ 最快解法</h4>${inlineMd(c.fastest)}</div>` : ''}
    ${c.pitfalls ? `<div class="sec pitfalls"><h4>⚠ 易错点</h4>${inlineMd(c.pitfalls)}</div>` : ''}
    ${c.analysis ? `<div class="sec"><h4>📘 官方解析</h4>${c.analysis}</div>` : ''}
    ${c.doubt ? `<div class="sec doubt"><h4>❓ 疑点待复核</h4>${inlineMd(c.doubt)}</div>` : ''}
  </div>
  <div class="row" style="margin-top:20px">
    <a class="btn ok" href="#/study?module=${encodeURIComponent(c.module)}&category=${encodeURIComponent(c.category)}&kadian=${encodeURIComponent(c.kadian)}">按此考点练习同类题</a>
  </div>
  ${seq ? `<div class="row qd-nav">
    ${pos > 0 ? `<a class="btn ghost" href="${navHref(pos - 1)}">← 上一题</a>` : '<span class="btn ghost disabled" aria-disabled="true">← 上一题</span>'}
    <span class="sub qd-pos"><i class="qd-pos-full">${seqFrom === 'wrong' ? '错题本' : '收藏'} · 第 ${pos + 1} / ${seq.length} 题</i><i class="qd-pos-mini">${pos + 1} / ${seq.length}</i></span>
    ${pos < seq.length - 1 ? `<a class="btn" href="${navHref(pos + 1)}">下一题 →</a>` : '<span class="btn disabled" aria-disabled="true">下一题 →</span>'}
  </div>
  <p class="sub qd-nav-tip">键盘 ← / → 可直接翻上/下一题</p>` : ''}
  </article>`;
  const backButton = app.querySelector('#detail-back');
  if (backButton) backButton.onclick = () => {
    if (history.length > 1) history.back();
    else location.hash = '#/browse';
  };
  document.getElementById('d-fav').onclick = async () => {
    const b = document.getElementById('d-fav');
    if (b.dataset.busy) return;
    b.dataset.busy = '1'; b.disabled = true;
    try {
      const d2 = await POST('/api/fav', { id: c.id, on: !c.fav });
      c.fav = (d2 && (d2.fav || d2.on)) ? 1 : 0;
      b.classList.toggle('on', !!c.fav); b.textContent = c.fav ? '★ 已收藏' : '☆ 收藏'; refreshSide();
    } catch (error) { toast('收藏失败：' + (error.message || error)); }
    finally { delete b.dataset.busy; b.disabled = false; }
  };
  bindNoteBox(app, c);     // 与「练习 / 看解析」同一份笔记
  const ddb = document.getElementById('d-drop');
  if (ddb) ddb.onclick = async () => {
    const on = !d.dropped;
    if (on && !confirm('丢弃后本题不再出现在练习里，可在「真题浏览 → 已丢弃」找回。确定丢弃？')) return;
    ddb.disabled = true;
    try { await POST('/api/discard', { id: c.id, on }); }
    catch (e) { ddb.disabled = false; toast('操作失败：' + (e.message || e)); return; }
    d.dropped = on;
    ddb.disabled = false;
    ddb.classList.toggle('on', on);
    ddb.textContent = on ? '↺ 已丢弃 · 点此恢复' : '🚫 丢弃本题';
    toast(on ? '已丢弃 · 可在「真题浏览 → 已丢弃」找回' : '已恢复 · 会重新出现在练习里');
  };
  document.getElementById('d-doubt').onclick = async () => {
    const resolved = c.doubt_status !== 'resolved';
    await POST('/api/doubt', { id: c.id, status: resolved ? 'resolved' : '' });
    c.doubt_status = resolved ? 'resolved' : '';
    const b = document.getElementById('d-doubt'); b.classList.toggle('on', resolved);
    b.textContent = resolved ? '✓ 疑点已复核' : '⚑ 标记疑点已复核';
  };
  const dpb = document.getElementById('d-push');
  if (dpb) dpb.onclick = () => openPushDialog(c.id, c.qid, (c.module || '') + (c.category ? ' · ' + c.category : ''));
  if (seq) {
    if (state.qdKey) { document.removeEventListener('keydown', state.qdKey); state.qdKey = null; }
    const onKey = (e) => {
      if ((location.hash || '').indexOf('#/detail') !== 0) {          // 离开详情页：自行摘掉监听
        document.removeEventListener('keydown', onKey); state.qdKey = null; return;
      }
      if (e.ctrlKey || e.metaKey || e.altKey) return;                  // 别抢浏览器的复制/全选
      const t = e.target;
      if (t && (t.tagName === 'TEXTAREA' || t.tagName === 'INPUT')) return;  // 正在写笔记
      if (e.key === 'ArrowLeft' && pos > 0) { e.preventDefault(); location.hash = navHref(pos - 1); }
      else if (e.key === 'ArrowRight' && pos < seq.length - 1) { e.preventDefault(); location.hash = navHref(pos + 1); }
    };
    state.qdKey = onKey;
    document.addEventListener('keydown', onKey);
  }
}

/* ---------- kadian ---------- */
async function viewKadian() {
  const q = new URLSearchParams(location.hash.split('?')[1] || '');
  const m = q.get('module') || '', cat = q.get('category') || '';
  loading('加载考点…');
  const p = new URLSearchParams(); if (m) p.set('module', m); if (cat) p.set('category', cat); p.set('size', '200');
  const res = await API('/api/kadian?' + p);
  app.innerHTML = `
  <div class="folio workspace">
  ${workspaceHead('考点导航', '按考点查找不同年份和地区的同类题。', '#/bank', '题库')}
  <div class="filters workspace-panel">
    <label class="fld">模块<select id="k-mod"><option value="">全部</option>
      ${BOOT.modules.map(x => `<option ${m === x.module ? 'selected' : ''}>${esc(x.module)}</option>`).join('')}</select></label>
    <label class="fld">大类<select id="k-cat"><option value="">全部</option>
      ${BOOT.categories.filter(c => !m || c.module === m).map(c => `<option ${cat === c.category ? 'selected' : ''} value="${esc(c.category)}">${esc(c.category)}</option>`).join('')}</select></label>
    <button class="btn" id="k-go">筛选</button>
  </div>
  <div class="workspace-tiles">
    ${res.rows.map(r => `<a class="workspace-panel workspace-topic" href="#/browse?kadian=${enc(r.kd)}">
      <div class="workspace-panel-head"><b>${esc((r.kd || '').split('/').pop())}</b><span class="tag">${r.n} 题</span></div>
      <div class="sub">${esc(r.module || r.m)} / ${esc(r.category || r.c)}</div>
      ${r.mother ? `<p class="material-snippet">${esc(String(r.mother).replace(/[#*>`]/g, '').slice(0, 120))}…</p>` : ''}
      </a>`).join('')}
  </div>
  ${res.rows.length ? '' : '<div class="workspace-panel empty">当前筛选条件下没有考点。</div>'}
  </div>`;
  document.getElementById('k-go').onclick = () => { location.hash = '#/kadian?module=' + encodeURIComponent(val('k-mod')) + '&category=' + encodeURIComponent(val('k-cat')); };
}
function enc(s) { return encodeURIComponent(s); }

/* markdown-lite for text fields (they contain html already) */
function inlineMd(t) { return t || ''; }

/* 做题时隐去材料里的 Obsidian 疑点/解析 callout（> [!warning] …）避免剧透答案逻辑 */
function stripCallouts(t) {
  if (!t) return t;
  let s = String(t);
  // 1) 纯文本层面先剔除 '>' 引用行（Obsidian callout 形如 '> [!warning] 疑点…'）。
  //    必须先于 innerHTML 处理：innerHTML 会把 '>' 序列化成 '&gt;'，导致后续正则漏网。
  s = s.replace(/^[ \t]*>[^\n]*(?:\n[ \t]*>[^\n]*)*/gm, '');
  // 2) 兜底：整行含强解析信号的裸解析段落（不带 callout 标记也会剧透）
  s = s.split('\n').filter(line => {
    const plain = line.replace(/<[^>]+>/g, '');
    if (!plain.trim() || /<img|<p>|<\/p>/i.test(line)) return true;
    return !/(官方解析|疑点|待人工复核|不影响\s*(正确)?答案|以\s*[A-F]\s*作答为准|与答案\s*[：:]?\s*[A-F])/.test(plain);
  }).join('\n');
  // 3) HTML 引用块
  if (/<blockquote/i.test(s)) {
    const d = document.createElement('div'); d.innerHTML = s;
    d.querySelectorAll('blockquote').forEach(e => e.remove());
    s = d.innerHTML;
  }
  // 压缩多余空行
  s = s.replace(/\n{3,}/g, '\n\n').replace(/^\s+|\s+$/g, '');
  return s;
}
function toggleMatFull() {
  const el = document.getElementById('mat-toggle'), body = document.getElementById('mat-stripped');
  if (!el || !body) return;
  const raw = window.__curMatRaw || '';
  if (el.dataset.on === '1') { body.innerHTML = stripCallouts(raw); el.dataset.on = ''; el.textContent = '显示疑点提示 ▾'; }
  else { body.innerHTML = raw; el.dataset.on = '1'; el.textContent = '隐藏疑点提示 ▴'; }
}

/* ---------- materials ---------- */
let MATREFS = [];
let MATROWS = [];
let MAT_FILTER = 'all';
let MAT_SHOW = 60;
async function viewMaterials() {
  loading('加载材料组…');
  const res = await API('/api/materials?size=2000');
  MATROWS = res.rows || [];
  MATREFS = MATROWS.map(r => r.ref);
  MAT_FILTER = 'all';
  MAT_SHOW = 60;
  renderMaterials();
}
function renderMaterials() {
  const filters = [{ key: 'all', label: '全部' }];
  const seen = new Set();
  for (const r of MATROWS) {
    if (r.bank && !seen.has(r.bank)) { seen.add(r.bank); filters.push({ key: r.bank, label: r.bank }); }
  }
  if (MATROWS.some(r => !r.bank)) filters.push({ key: '__other__', label: '其他内置材料' });
  const filtered = MATROWS.map((r, i) => Object.assign({ i }, r))
    .filter(r => MAT_FILTER === 'all' ? true : (MAT_FILTER === '__other__' ? !r.bank : r.bank === MAT_FILTER));
  const shown = filtered.slice(0, MAT_SHOW);
  const rest = filtered.length - shown.length;
  app.innerHTML = `
  <div class="folio workspace">
  ${workspaceHead('材料练习', '选择一份材料，练习与它配套的资料分析题（同一材料 5 题一组）。', '#/learn', '学习')}
  <div class="seg" id="mat-filter" role="tablist" aria-label="材料题库" style="margin-bottom:14px;flex-wrap:wrap;gap:6px">
    ${filters.map(f => `<button type="button" class="seg-btn ${f.key === MAT_FILTER ? 'on' : ''}" role="tab" aria-selected="${f.key === MAT_FILTER}" data-mfilter="${esc(f.key)}">${esc(f.label)}</button>`).join('')}
  </div>
  <div class="workspace-tiles">
    ${shown.map(r => `<article class="workspace-panel material-tile">
      <div class="workspace-panel-head"><h2>${uiIcon('materials')} ${esc(r.title || '材料组')}</h2><span class="tag">${r.n} 题</span></div>
      <p class="material-snippet">${r.bank ? esc(r.bank) + ' · 资料分析 5 题一组' : esc(r.snippet) + '…'}</p>
      <button type="button" class="work-text-link" data-material="${r.i}">练习这组 ${uiIcon('arrow')}</button>
    </article>`).join('')}
  </div>
  ${rest > 0 ? `<div class="row" style="justify-content:center;margin-top:14px"><button type="button" class="btn ghost" id="mat-more">加载更多（还有 ${rest} 组）</button></div>` : ''}
  ${!filtered.length ? '<div class="workspace-panel empty">暂无成组材料。</div>' : ''}
  </div>`;
  app.querySelectorAll('[data-mfilter]').forEach(btn => {
    btn.onclick = () => { MAT_FILTER = btn.dataset.mfilter; MAT_SHOW = 60; renderMaterials(); };
  });
  app.querySelectorAll('[data-material]').forEach(button => {
    button.onclick = () => startMat(Number(button.dataset.material));
  });
  const more = document.getElementById('mat-more');
  if (more) more.onclick = () => { MAT_SHOW += 60; renderMaterials(); };
}
function startMat(i) { startSession({ mode: 'material', ref: MATREFS[i], size: 5 }); }

/* ---------- doubts ---------- */
async function viewDoubts() {
  const q = new URLSearchParams(location.hash.split('?')[1] || '');
  const only = q.get('only') || '';
  const sort = q.get('sort') || (only === 'mine' ? 'time' : '');
  const page = +(q.get('page') || 1);
  loading('加载疑点…');
  const p = new URLSearchParams();
  if (only) p.set('only', only);
  if (sort) p.set('sort', sort);
  p.set('page', page); p.set('size', '20');
  const res = await API('/api/doubts?' + p);
  const mineN = res.mine || 0;
  const mk = (o = {}) => {
    const x = new URLSearchParams();
    const on = o.only !== undefined ? o.only : only;
    const so = o.sort !== undefined ? o.sort : sort;
    if (on) x.set('only', on);
    if (so) x.set('sort', so);
    x.set('page', o.page || 1);
    return `#/doubts?${x}`;
  };
  const subline = only === 'mine'
    ? `你标记过的 ${res.total.toLocaleString()} 条记录${sort === 'time' ? ' · 按标记时间从新到旧' : ''}`
    : only === 'pending'
      ? `还有 ${res.total.toLocaleString()} 题没有复核`
      : `共 ${res.total.toLocaleString()} 题标注了「官方解析可能存在疑点」，逐条复核形成自己的判断`;
  app.innerHTML = `
  <div class="folio workspace">
  ${workspaceHead('疑点复核', subline, '#/bank', '题库')}
  <div class="workspace-query-row"><div class="chipset" aria-label="复核范围">
    <a class="btn sm ${!only ? '' : 'ghost'}" href="${mk({ only: '', page: 1 })}">全部疑点</a>
    <a class="btn sm ${only === 'pending' ? '' : 'ghost'}" href="${mk({ only: 'pending', page: 1 })}">仅看待复核</a>
    <a class="btn sm ${only === 'mine' ? '' : 'ghost'}" href="${mk({ only: 'mine', sort: 'time', page: 1 })}">我标记过的${mineN ? `（${mineN}）` : ''}</a>
  </div>
  <div class="chipset" aria-label="疑点排序">
    <span class="sub">排序</span>
    <a class="btn sm ${sort !== 'time' ? '' : 'ghost'}" href="${mk({ sort: '', page: 1 })}">按模块</a>
    <a class="btn sm ${sort === 'time' ? '' : 'ghost'}" href="${mk({ sort: 'time', page: 1 })}">按标记时间</a>
  </div></div>
  ${res.rows.length ? res.rows.map(r => `<article class="workspace-panel doubt-item">
    <div class="qhead">
      <span class="tag">${esc(r.module)}/${esc(r.category)}</span>
      <span class="tag">${esc(srcLabel(r))}</span>
      ${r.ds_status === 'resolved' ? '<span class="tag review">✓ 已复核</span>' : '<span class="tag learning">待复核</span>'}
      ${r.ds_updated ? `<span class="tag" title="${esc(r.ds_updated)}">⚑ ${agoIso(r.ds_updated)}</span>` : ''}
    </div>
    <div class="sub" style="margin:4px 0">${esc((r.kadian || '').split('/').pop().slice(0, 40))}</div>
    <div class="reveal" style="margin-top:8px"><div class="sec doubt"><h4>❓ 疑点</h4>${inlineMd(r.doubt)}</div></div>
    ${r.ds_note ? `<div class="sub" style="margin-top:6px">我的备注：${esc(r.ds_note)}</div>` : ''}
    <div class="row" style="margin-top:10px">
      <a class="linkback" href="#/detail?id=${r.id}">查看完整题</a>
      <button class="btn sm ${r.ds_status === 'resolved' ? 'ghost' : 'ok'}" onclick="markDoubt(${r.id}, '${r.ds_status === 'resolved' ? '' : 'resolved'}', this)">
        ${r.ds_status === 'resolved' ? '撤销复核标记' : '✓ 标记已复核'}</button>
    </div>
  </article>`).join('') : `<div class="workspace-panel empty">
    <h2>${only === 'mine' ? '还没有标记过疑点' : '没有符合条件的题'}</h2>
    <p>${only === 'mine' ? '在题目详情或解析页点「⚑ 标记疑点已复核」，记录会带着时间出现在这里。' : '换个筛选条件看看。'}</p>
    <a class="btn" href="${mk({ only: '', sort: '', page: 1 })}">看全部疑点</a></div>`}
  ${res.total > 20 ? `<div class="pager">
    ${page > 1 ? `<a class="btn ghost" href="${mk({ page: page - 1 })}">← 上一页</a>` : ''}
    <span>第 ${page} 页 · 共 ${Math.ceil(res.total / 20)} 页</span>
    ${page * 20 < res.total ? `<a class="btn ghost" href="${mk({ page: page + 1 })}">下一页 →</a>` : ''}</div>` : ''}
  </div>`;
}
async function markDoubt(id, status, btn) {
  await POST('/api/doubt', { id, status });
  // 复核状态与「标记时间」是一起变的，直接重渲染这一页，让时间和数量立刻对上
  const y = window.scrollY;
  await viewDoubts();
  window.scrollTo(0, y);
}

/* ---------- exam ---------- */
/* 模拟考试 = 国考 / 省考两种模式，且只有「先答后对」。
   出题方式两种：按规则混合组卷（模块顺序与题量照真实行测卷）、直接做某一年整卷真题。
   答题页完全复用练习页（startSession），所以画笔、划线、笔记、收藏、丢弃、答题卡、
   交卷报告都在，不再维护第二套模考界面。 */
const EXAM_KEY = 'kg_exam_choice';
function examChoice() {
  let o = {};
  try { o = JSON.parse(localStorage.getItem(EXAM_KEY) || '{}') || {}; } catch (e) { o = {}; }
  return {
    type: o.type === 'shengkao' ? 'shengkao' : 'guokao',
    sub: o.sub || '',
    mode: o.mode === 'paper' ? 'paper' : 'mixed',
    paper: o.paper || '',
  };
}
function saveExamChoice(o) { try { localStorage.setItem(EXAM_KEY, JSON.stringify(o)); } catch (e) { } }

async function viewExam() {
  loading('加载组卷规则…');
  let conf;
  try { conf = await API('/api/exam/config'); } catch (e) { return fatal(e); }
  const rules = conf.rules || [];
  const ch = examChoice();
  const ruleOf = t => rules.find(x => x.id === t) || rules[0] || { subs: [] };
  if (!ruleOf(ch.type).subs.some(s => s.id === ch.sub)) ch.sub = (ruleOf(ch.type).subs[0] || {}).id || '';
  let papers = [];
  let papersFor = '';

  app.innerHTML = `
  <div class="folio workspace">
    ${workspaceHead('模拟考试', '国考与省考均为先答后对，交卷后查看成绩。', '#/learn', '学习')}
    <div class="workspace-exam-grid">
      <section class="workspace-panel"><h2>组卷设置</h2><div id="e-cfg"></div></section>
      <section class="workspace-panel"><h2>模考记录</h2><div class="workspace-scroll" id="e-hist"><div class="loading">加载历史…</div></div></section>
    </div>
  </div>`;

  const subOf = () => (ruleOf(ch.type).subs.find(s => s.id === ch.sub) || ruleOf(ch.type).subs[0] || {});

  function preview() {
    if (ch.mode === 'paper') {
      const p = papers.find(x => x.id === ch.paper);
      return p
        ? `整卷真题 · ${esc(p.name)} · 共 ${p.total} 题 · 限时 ${p.minutes} 分钟`
        : '整卷真题 · 请选择一份试卷（题量与时长以卷子为准，通常 120 分钟）';
    }
    const s = subOf();
    const seq = (s.modules || []).map(([m, n]) => `${esc(m)} ${n}`).join(' → ');
    return `混合模拟 · 共 <b>${s.total || 0}</b> 题 · 限时 <b>${s.minutes || 120}</b> 分钟<br><span class="sub" style="margin:2px 0 0">模块顺序：${seq}</span>`;
  }

  function renderCfg() {
    const box = document.getElementById('e-cfg'); if (!box) return;
    const conf0 = ruleOf(ch.type);
    const s = subOf();
    const needPapers = ch.mode === 'paper';
    let paperOpts = '';
    if (needPapers) {
      if (!papers.length) paperOpts = '<option value="">（加载中…）</option>';
      else {
        const byYear = {};
        papers.forEach(p => { (byYear[p.year || '其他'] = byYear[p.year || '其他'] || []).push(p); });
        paperOpts = '<option value="">请选择试卷</option>' + Object.keys(byYear).sort().reverse().map(y =>
          `<optgroup label="${esc(y)} 年">${byYear[y].map(p =>
            `<option value="${esc(p.id)}"${p.id === ch.paper ? ' selected' : ''}>${esc(p.name)}（${p.total} 题）</option>`).join('')}</optgroup>`).join('');
      }
    }
    box.innerHTML = `
    <div class="fld" style="margin-bottom:14px">考试模式
      <div class="seg" id="e-type" role="radiogroup" aria-label="考试模式">
        ${rules.map(r => `<button type="button" class="seg-btn ${r.id === ch.type ? 'on' : ''}" data-v="${r.id}" role="radio" aria-checked="${r.id === ch.type}">${esc(r.name)}</button>`).join('')}
      </div>
      <span class="sub" style="margin:4px 0 0">${ch.type === 'guokao' ? '国家公务员考试：副省级 135 题 / 地市级与行政执法 130 题，限时 120 分钟' : '省考：通用卷 120 题，限时 120 分钟（常识 20 / 言语 35 / 数量 10 / 判断 35 / 资料 20）'}</span>
    </div>
    ${conf0.subs.length > 1 ? `<div class="fld" style="margin-bottom:14px">卷别
      <div class="seg" id="e-sub" role="radiogroup" aria-label="卷别">
        ${conf0.subs.map(x => `<button type="button" class="seg-btn ${x.id === ch.sub ? 'on' : ''}" data-v="${x.id}" role="radio" aria-checked="${x.id === ch.sub}">${esc(x.name)}</button>`).join('')}
      </div></div>` : ''}
    <div class="fld" style="margin-bottom:14px">出题方式
      <div class="seg" id="e-mode" role="radiogroup" aria-label="出题方式">
        <button type="button" class="seg-btn ${ch.mode === 'mixed' ? 'on' : ''}" data-v="mixed" role="radio" aria-checked="${ch.mode === 'mixed'}">混合模拟（按规则组卷）</button>
        <button type="button" class="seg-btn ${ch.mode === 'paper' ? 'on' : ''}" data-v="paper" role="radio" aria-checked="${ch.mode === 'paper'}">整卷真题（某一年）</button>
      </div>
    </div>
    ${needPapers ? `<label class="fld" style="margin-bottom:14px">选择试卷
      <select id="e-paper" style="width:100%">${paperOpts}</select></label>` : ''}
    <div class="askmodel" style="margin-bottom:14px">📋 ${preview()}</div>
    <div class="row">
      <button class="btn big ok" id="e-go">▶ 开始模考</button>
      <span class="sub" style="margin:0">作答中可随时用答题卡跳题，交卷后逐题看解析并自评记忆强度</span>
    </div>`;

    box.querySelectorAll('#e-type .seg-btn').forEach(b => b.onclick = () => {
      ch.type = b.dataset.v; ch.sub = ''; ch.paper = '';
      papers = []; papersFor = '';           // 换了国考/省考：整卷清单要重新拉
      if (!ruleOf(ch.type).subs.some(x => x.id === ch.sub)) ch.sub = (ruleOf(ch.type).subs[0] || {}).id || '';
      saveExamChoice(ch); renderCfg();
      if (ch.mode === 'paper') loadPapers();
    });
    box.querySelectorAll('#e-sub .seg-btn').forEach(b => b.onclick = () => {
      ch.sub = b.dataset.v; saveExamChoice(ch); renderCfg();
    });
    box.querySelectorAll('#e-mode .seg-btn').forEach(b => b.onclick = async () => {
      ch.mode = b.dataset.v; saveExamChoice(ch); renderCfg();
      if (ch.mode === 'paper') loadPapers();
    });
    const sel = document.getElementById('e-paper');
    if (sel) sel.onchange = () => { ch.paper = sel.value; saveExamChoice(ch); renderCfg(); };
    document.getElementById('e-go').onclick = () => beginExam(ch, subOf());
  }

  async function loadPapers() {
    const box = document.getElementById('e-cfg'); if (!box) return;
    if (papersFor === ch.type && papers.length) return;
    try {
      const d = await API('/api/exam/papers?type=' + encodeURIComponent(ch.type));
      papers = d.rows || []; papersFor = ch.type;
    } catch (e) { papers = []; }
    if (document.getElementById('e-cfg')) renderCfg();
  }

  renderCfg();
  if (ch.mode === 'paper') loadPapers();
  loadExamHistory();
}

function beginExam(ch, sub) {
  if (ch.mode === 'paper' && !ch.paper) { toast('先选一份试卷'); return; }
  saveExamChoice(ch);
  startSession({
    mode: 'exam', examType: ch.type, variant: ch.sub, paper: ch.mode === 'paper' ? ch.paper : '',
    answerMode: 'deferred',
    title: ch.mode === 'paper' ? (ch.paper || '整卷真题') : `${ch.type === 'guokao' ? '国考' : '省考'} · ${(sub && sub.name) || ''} 模拟`,
  });
}

async function loadExamHistory() {
  const box = document.getElementById('e-hist'); if (!box) return;
  const d = await API('/api/exam/history');
  const pending = d.pending_regrade || [];
  if (!d.rows.length && !pending.length) { box.innerHTML = '<div class="empty" style="padding:24px">还没有模考记录</div>'; return; }
  box.innerHTML = `${pending.length ? `<div class="rp-warn" style="margin-bottom:12px">${pending.map(r => `<p style="margin:0 0 8px">「${esc(r.title)}」答案已补齐，可重新核分。<button type="button" class="btn ok sm ex-regrade" data-gid="${esc(r.gid)}">核分并查看报告</button></p>`).join('')}</div>` : ''}${d.rows.length ? `<table><thead><tr><th>时间</th><th>试卷</th><th>题量</th><th>正确</th><th>参考正确率</th><th>用时</th><th>报告</th><th></th></tr></thead><tbody>
    ${d.rows.map(r => `<tr><td>${esc((r.ts || '').replace('T', ' ').slice(0, 16))}</td><td>${esc(r.title)}</td>
      <td>${r.total}</td><td style="color:var(--ok)">${r.correct}</td>
      <td>${r.total ? (Math.round((r.correct || 0) / r.total * 1000) / 10) : 0}%</td>
      <td>${Math.floor((r.duration || 0) / 60)}分${(r.duration || 0) % 60}秒</td>
      <td>${r.gid ? `<button type="button" class="btn ghost sm ex-report" data-gid="${esc(r.gid)}">查看</button>` : '<span class="sub">无逐题记录</span>'}</td>
      <td>${VIEWAS ? '' : `<button type="button" class="rv-del ex-del" data-id="${r.id}" title="删除这场考试的作答记录（这些题不再留在复习里）">删除</button>`}</td></tr>`).join('')}</tbody></table>` : ''}`;
  box.querySelectorAll('.ex-regrade').forEach(b => b.onclick = async () => {
    b.disabled = true;
    try {
      const d2 = await POST('/api/practice/regrade', { gid: b.dataset.gid });
      if (!d2.ready) { alert(`仍有 ${d2.total - d2.gradable} 题未补齐答案`); b.disabled = false; return; }
      await loadExamHistory();
      rvGroupAnalysis(b.dataset.gid, 'all', 0);
    } catch (e) { b.disabled = false; alert('核分失败：' + (e.message || e)); }
  });
  box.querySelectorAll('.ex-report').forEach(b => b.onclick = () => rvGroupAnalysis(b.dataset.gid, 'all', 0));
  box.querySelectorAll('.ex-del').forEach(b => b.onclick = async () => {
    const id = +b.dataset.id;
    if (!confirm('删除这条模考记录？\n\n· 这场考试的作答会一并从今日回溯里删掉\n· 这些题回到「未作答」，不会再出现在待复习里，以后还能当新题抽到\n\n删除后不可恢复，确定继续？')) return;
    b.disabled = true;
    try {
      const r = await POST('/api/exam/delete', { id });
      // 本地「近期已做过」也放掉这几道题，否则本机抽新题时仍会排除它们
      const gone = new Set((r && r.qids) || []);
      if (gone.size) {
        try { localStorage.setItem('kg_seen', JSON.stringify(loadSeen().filter(q => !gone.has(String(q))))); } catch (e) { }
        try { cloudSchedule(); } catch (e) { }
      }
      refreshSide();
      loadExamHistory();
    } catch (e) {
      b.disabled = false;
      alert('删除失败：' + (e.message || e));
    }
  });
}
function fmt(s) { const m = Math.floor(s / 60), r = s % 60; return (m < 10 ? '0' : '') + m + ':' + (r < 10 ? '0' : '') + r; }

/* ---------- stats ---------- */
/* ---------- 今日回溯：按组回看今天练过的每一道题 ---------- */
const RV_MODE = Object.assign({}, MODE_LABEL, { ids: '复盘标记', legacy: '旧记录', review: '复习到期' });
const PRACTICE_TITLE = { new: '练习新题', mix: '练习新题', review: '复习到期', wrong: '错题重练', wrongredo: '错题重练', wrongreview: '错题复习', fav: '收藏练习', material: '材料组题', ids: '复盘标记', exam: '模拟考试' };
function rvDay(off) {
  const d = new Date(); d.setDate(d.getDate() - off);
  return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
}
function rvDayLabel(day) {
  if (day === rvDay(0)) return '今天';
  if (day === rvDay(1)) return '昨天';
  if (day === rvDay(2)) return '前天';
  const p = String(day).split('-');
  return p.length === 3 ? `${+p[1]}月${+p[2]}日` : day;
}
function rvClock(ts) {
  const m = String(ts || '').match(/(\d{2}:\d{2})/);
  return m ? m[1] : '';
}
function rvWhen(ts) {
  const s = String(ts || '');
  const d = s.match(/(\d{4})-(\d{2})-(\d{2})[T ](\d{2}:\d{2})/);
  return d ? `${+d[2]}月${+d[3]}日 ${d[4]}` : (rvClock(s) || '—');
}
function rvResult(it, g) {
  const review = g.mode === 'review';
  if (it.dropped) return '<span class="rv-r none">已丢弃</span>';
  if (g.mode === 'exam' && it.choice && !it.graded_at) return '<span class="rv-r none">待核对</span>';
  if (it.correct) return '<span class="rv-r ok">✓ 对</span>';
  if (it.timeout) return '<span class="rv-r bad">✗ 超时</span>';
  if (!review && !it.choice) return '<span class="rv-r none">未答</span>';
  return `<span class="rv-r bad">✗ ${review ? '遗忘' : '错'}</span>`;
}
function rvGroupCard(g) {
  const n = g.n || 0, answered = g.answered || 0, pending = g.pending_n || 0;
  const progressAnswered = answered + pending;
  const pct = n ? Math.round(progressAnswered / n * 100) : 0;
  const acc = answered ? Math.round((g.right_n || 0) / answered * 100) : 0;
  const done = g.state === 'done';
  const aborted = g.state === 'aborted';
  const canDel = !VIEWAS && !g.legacy;            // 只允许本人删除自己的分组
  const stateTag = g.legacy ? '<span class="tag" style="color:var(--ink-3)">旧记录 · 未保存选项</span>'
    : (done ? '<span class="tag">已交卷</span>'
      : aborted ? '<span class="tag" style="color:var(--bad)">已放弃</span>'
        : '<span class="tag" style="color:var(--warn)">未完成</span>');
  return `<section class="card rv-g" data-gid="${esc(g.gid)}">
    <div class="rv-g-head" role="button" tabindex="0" aria-expanded="false">
      <div class="rv-g-main">
        <div class="rv-g-title">
          <b>${esc(g.title || RV_MODE[g.mode] || '练习')}</b>
          ${g.legacy ? '' : (g.mode === 'review'
      ? '<span class="mode-badge">复习作答</span>'
      : g.answer_mode === 'deferred'
        ? '<span class="mode-badge deferred">先答后对</span>'
        : '<span class="mode-badge">边答边对</span>')}
          ${stateTag}
        </div>
        <div class="rv-g-meta">
          <span>${rvClock(g.started)}${done && g.ended ? ' – ' + rvClock(g.ended) : ''}</span>
          <span>${pending ? `已作答 ${progressAnswered}/${n} · 待核对 ${pending} 题` : answered < n ? `已答 ${answered}/${n} 题` : `${n} 题`}</span>
          <span title="逐题作答用时合计（与上方「答题用时」同一口径）">用时 ${durTight(g.spent_ms || g.total_ms)}</span>
          ${g.timeout_n ? `<span style="color:var(--warn)">超时 ${g.timeout_n}</span>` : ''}
          ${g.dropped_n ? `<span style="color:var(--ink-3)">丢弃 ${g.dropped_n}</span>` : ''}
          ${g.scope ? `<span>${esc(g.scope)}</span>` : ''}
          ${g.mode === 'exam' && g.exam_id ? `<span class="tag review">模考得分 ${esc(g.exam_score)} / ${esc(g.exam_total || n)}</span>` : ''}
          ${g.mode === 'exam' && g.pending_n ? `<span class="tag learning">待核对 ${g.pending_n} 题</span>` : ''}
          ${g.mode === 'exam' && !g.exam_id && g.answer_ready && g.has_choices ? '<span class="tag learning">答案已齐，打开报告时自动核分</span>' : ''}
        </div>
        <div class="pbar rv-pbar"><i style="width:${pct}%"></i></div>
      </div>
      <div class="rv-g-acc">
        <b style="color:${!answered ? 'var(--ink-3)' : acc >= 80 ? 'var(--ok)' : acc >= 60 ? 'var(--brand)' : 'var(--bad)'}">${answered ? acc + '%' : pending ? '待核对' : '—'}</b>
        <span>${g.right_n || 0}/${answered}${pending ? ` + ${pending} 待核` : ''}</span>
      </div>
      ${canDel ? `<button type="button" class="rv-del" data-gid="${esc(g.gid)}" title="删除这组记录（删掉的题会回到未作答）"><svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 7h16"/><path d="M9.5 7V5.5h5V7"/><path d="M6.5 7l.8 12.1a1.6 1.6 0 0 0 1.6 1.4h6.2a1.6 1.6 0 0 0 1.6-1.4L17.5 7"/><path d="M10 11v6"/><path d="M14 11v6"/></svg>删除</button>` : ''}
      <span class="rv-caret" aria-hidden="true">▾</span>
    </div>
    <div class="rv-g-body" hidden></div>
  </section>`;
}
function rvItemsHtml(g, items) {
  if (!items.length) return '<p class="sub" style="padding:14px">这组还没有作答记录。</p>';
  const review = g.mode === 'review';
  const wrongN = items.filter(it => it.choice && it.graded_at && !it.correct).length;
  const pendingN = items.filter(it => it.choice && !it.graded_at && !it.dropped).length;
  return `<div class="rv-acts">
      ${g.mode === 'exam' && g.exam_id ? `<span class="tag review">模考成绩：参考正确率 ${g.exam_total ? Math.round((g.exam_correct || 0) / g.exam_total * 1000) / 10 : 0}% · ${g.exam_correct || 0}/${g.exam_total || items.length} 题</span>` : ''}
      ${g.mode === 'exam' && pendingN ? `<span class="tag learning">${pendingN} 题待核对，补齐答案后会重新核分</span>` : ''}
      <button type="button" class="btn ok sm rv-ana" data-filter="all">📖 ${g.mode === 'exam' ? '查看模考报告' : '看这组解析'}</button>
      ${wrongN ? `<button type="button" class="btn ghost sm rv-ana" data-filter="wrong">错题解析（${wrongN}）</button>` : ''}
      <button type="button" class="btn ghost sm rv-redo" data-gid="${esc(g.gid)}">↻ 重做这组（${items.length} 题）</button>
      <span class="sub" style="margin:0">与交卷后看到的解析界面一致，可逐题翻看</span>
    </div>
    <div class="tbl-wrap cards rv-tbl"><table>
    <thead><tr><th>#</th><th>模块</th><th>题干</th><th>你的选择</th><th>正确答案</th><th>结果</th><th>用时</th></tr></thead>
    <tbody>${items.map((it, i) => {
    const choice = it.dropped
      ? '<span class="sub">—</span>'
      : it.choice
        ? `<b>${esc(it.choice)}</b>`
        : (review ? '<span class="sub">—</span>' : '<span class="rv-none">未答</span>');
    return `<tr class="rv-row${it.dropped ? ' is-dropped' : ''}" data-qid="${esc(it.qid)}">
        <td data-label="" data-inline>${it.pos || i + 1}</td>
        <td data-label="模块">${esc(it.module || '')}${it.category ? `<span class="sub">${esc(it.category)}</span>` : ''}</td>
        <td data-label="题干">${esc(it.stem || '（题目已下架）')}</td>
        <td data-label="你的选择" data-inline>${choice}</td>
        <td data-label="正确答案" data-inline><b style="color:var(--ok)">${esc(it.answer || '')}</b></td>
        <td data-label="结果" data-inline>${rvResult(it, g)}</td>
        <td data-label="用时" data-inline>${it.ms ? durTight(it.ms) : '—'}</td>
      </tr>`;
  }).join('')}</tbody></table></div>
    <p class="sub rv-hint">点任意一题直接打开该题解析（和交卷后看到的一样）。</p>`;
}
async function viewToday() {
  const q = new URLSearchParams(location.hash.split('?')[1] || '');
  const want = q.get('date') || '';
  const fromLearn = q.get('from') === 'learn';
  const selectedGroup = q.get('gid');
  loading('整理练习记录…');
  const pending = app.firstElementChild;
  let d;
  try { d = await API('/api/practice/today' + (want ? '?date=' + encodeURIComponent(want) : '')); }
  catch (e) { if (pending === app.firstElementChild) fatal(e); return; }
  if (pending !== app.firstElementChild) return;
  const sum = d.summary || {}, groups = d.groups || [];
  const acc = sum.answered ? Math.round((sum.right || 0) / sum.answered * 100) : 0;
  const pendingTotal = sum.pending || 0;
  const days = [0, 1, 2, 3, 4, 5, 6].map(rvDay);
  if (!days.includes(d.date)) days.push(d.date);
  const isToday = d.date === rvDay(0);
  app.innerHTML = `
  ${workspaceHead(isToday ? '今日回溯' : rvDayLabel(d.date) + '回溯', '按组查看作答、正确率与用时。', fromLearn ? '#/learn' : '#/', fromLearn ? '学习' : '总览')}
  <p class="sub">按组回看练过的每一道题：当时选了什么、对没对、用了多久。先答后对模式记录的是<b>交卷对答案那一刻</b>的状态。中途退出没交卷的组会标为「未完成」、放弃的组标「已放弃」，点组头右侧的 <b>删除</b> 可以清掉任意一组（含误触交卷的），删掉的题回到未作答、以后还能当新题抽到；丢弃的题会标「已丢弃」，不计入题数与正确率。</p>
  <div class="rv-days">${days.map(day => `<a class="rv-day ${day === d.date ? 'on' : ''}" href="#/today?${buildQ({ date: day, from: fromLearn ? 'learn' : '' })}">${rvDayLabel(day)}</a>`).join('')}</div>
  <div class="grid g4 rv-sum">
    <div class="card kpi brand"><div class="n">${sum.groups || 0}</div><div class="l">练习组数</div></div>
    <div class="card kpi" title="完成题数只统计已核对答案的题；待核对题另行显示"><div class="n">${sum.answered || 0}</div><div class="l">已核对题数</div></div>
    <div class="card kpi ok"><div class="n">${acc}%</div><div class="l">正确率 (${sum.right || 0}/${sum.answered || 0})</div></div>
    <div class="card kpi warn" title="逐题作答用时合计；看解析的时间不算在内，见下面一行"><div class="n">${durTight(sum.ms || 0)}</div><div class="l">答题用时</div></div>
  </div>
  ${pendingTotal ? `<p class="rp-warn" style="margin-top:10px">另有 ${pendingTotal} 道已作答题暂无标准答案，暂不计入正确率和完成题数。</p>` : ''}
  <p class="sub" style="margin:8px 0 0">学习时长合计 <b>${durTight(sum.study_ms || 0)}</b>（含看解析 ${durTight(sum.study_analysis_ms || 0)}）。</p>
  ${(sum.questions || 0) > (sum.answered || 0)
      ? `<p class="sub" style="margin:10px 0 0">本页 ${sum.questions} 个题位中 <b>${sum.answered}</b> 题已完成，剩下 ${sum.questions - sum.answered} 题没作答（含中途退出、没交卷的组），在下面的组里能看到是哪几道。</p>` : ''}
  <div class="rv-list">
    ${groups.length ? groups.map(rvGroupCard).join('') : `<div class="empty"><div class="big">🗂</div>
      <h2>${isToday ? '今天还没有练习记录' : '这一天没有练习记录'}</h2>
      <p>开始一组练习后，这里会按组列出所有题目与当时的作答状态。</p>
      <div class="row"><a class="btn ok" href="#/study">去练习 →</a><a class="btn ghost" href="#/">返回总览</a></div></div>`}
  </div>
  <div class="footer">只记录本机账号的练习明细 · 交卷后再复看不会改动当时的答案状态</div>`;

  const byGid = {};
  groups.forEach(g => byGid[g.gid] = g);
  document.querySelectorAll('.rv-g').forEach(box => {
    const g = byGid[box.dataset.gid]; if (!g) return;
    const head = box.querySelector('.rv-g-head');
    const body = box.querySelector('.rv-g-body');
    // 头部是 div[role=button]（里面还要放「删除」按钮）：补上键盘可达性
    head.onkeydown = e => {
      if (e.key === 'Enter' || e.key === ' ' || e.key === 'Spacebar') { e.preventDefault(); head.click(); }
    };
    const delB = box.querySelector('.rv-del');
    if (delB) delB.onclick = async ev => {
      ev.stopPropagation();
      if (g.legacy) return;
      const isReview = g.mode === 'review';
      const tip = `删除这组练习记录？\n\n· ${g.title || RV_MODE[g.mode] || '练习'} · 共 ${g.n || 0} 题，已答 ${g.answered || 0} 题\n`
        + '· 删除后本组不再出现在今日回溯，题数、正确率、答题用时也会从今日统计里一起扣掉\n'
        + (isReview
          ? '· 这是一组复习：这些题会重新回到待复习，记忆进度撤回到复习之前\n'
          : '· 这些题回到「未作答」，以后会重新作为新题出现，不会再留在待复习里\n')
        + (g.mode === 'exam' ? '· 这场考试在「模考记录」里的成绩会一起删掉\n' : '')
        + '\n删除后不可恢复，确定继续？';
      if (!confirm(tip)) return;
      delB.disabled = true;
      try {
        const r = await POST('/api/practice/delete', { gid: g.gid });
        // 本地「近期已做过」也要放掉这几道题，否则本机抽新题时仍把它们排除
        const gone = new Set((r && r.qids) || []);
        if (gone.size) {
          try { localStorage.setItem('kg_seen', JSON.stringify(loadSeen().filter(q => !gone.has(String(q))))); } catch (e) { }
          try { cloudSchedule(); } catch (e) { }
        }
        viewToday();
      } catch (e) {
        delB.disabled = false;
        alert('删除失败：' + (e.message || e));
      }
    };
    head.onclick = async () => {
      const open = !box.classList.contains('open');
      box.classList.toggle('open', open);
      head.setAttribute('aria-expanded', String(open));
      body.hidden = !open;
      if (!open || body.dataset.loaded) return;
      let items = g.items;
      if (!items) {
        body.innerHTML = '<div class="loading">加载题目…</div>';
        try {
          const dd = await API('/api/practice/group?gid=' + encodeURIComponent(g.gid) + (g.mode === 'exam' ? '&day=' + encodeURIComponent(d.date) : ''));
          items = dd.items || [];
        } catch (e) {
          body.innerHTML = `<p class="sub" style="color:var(--bad);padding:12px">加载失败：${esc(e.message || e)}</p>`;
          return;
        }
      }
      body.dataset.loaded = '1';
      body.innerHTML = rvItemsHtml(g, items);
      body.querySelectorAll('.rv-ana').forEach(b => b.onclick = (ev) => {
        ev.stopPropagation();
        rvGroupAnalysis(g.gid, b.dataset.filter, 0, d.date);
      });
      body.querySelectorAll('tr.rv-row').forEach((tr, i) => {
        tr.onclick = () => rvGroupAnalysis(g.gid, 'all', i, d.date, g.mode === 'exam');
      });
      const rvRedo = body.querySelector('.rv-redo');
      if (rvRedo) rvRedo.onclick = async (ev) => {
        ev.stopPropagation();
        rvRedo.disabled = true; rvRedo.textContent = '准备中…';
        try {
          // 需要题目的题库主键（ids 模式按 id 取题），组明细里一次取全
          const dd = await API('/api/practice/group?full=1&gid=' + encodeURIComponent(g.gid) + (g.mode === 'exam' ? '&day=' + encodeURIComponent(d.date) : ''));
          const ids = (dd.items || []).map(x => x.card && x.card.id).filter(Boolean);
          if (!ids.length) { alert('这组没有可重做的题（题目可能已下架）'); rvRedo.disabled = false; return; }
          startSession({ mode: 'ids', ids, size: ids.length, revMode: g.mode === 'review', title: '回溯重做 · ' + (g.title || RV_MODE[g.mode] || '练习') });
        } catch (e) {
          alert('重做失败：' + (e.message || e));
          rvRedo.disabled = false; rvRedo.textContent = '↻ 重做这组（' + items.length + ' 题）';
        }
      };
    };
  });
  if (selectedGroup) {
    const selected = [...app.querySelectorAll('.rv-g')].find(box => box.dataset.gid === selectedGroup);
    const head = selected?.querySelector('.rv-g-head');
    if (head) {
      head.click();
      head.focus({ preventScroll: true });
      head.scrollIntoView({ block: 'start' });
    }
  }
}

/* ===== 正确率：首次作答 vs 复习 =====
   口径（服务端 /api/accuracy/v2）：首次 = 每道题第一次做（不含复习）时选了选项的作答，
   按客观选项判对错；复习 = 复习时重新选选项的作答。直接看答案的题不进分母。
   分开看才有参考价值：首次反映真实水平，复习反映巩固效果。 */
function kgDay(dt) {
  return `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, '0')}-${String(dt.getDate()).padStart(2, '0')}`;
}
function accPct(a) { return a && a.n ? Math.round(a.c / a.n * 100) : null; }

/* 折线：每日首次正确率 + 7 日题量加权平滑 + 当天题量背景柱 */
function accLineSvg(days, width) {
  const pts = (days || []).filter(d => d.n > 0);
  if (!pts.length) return '<div class="acc-empty">这段时间还没有首次作答记录</div>';
  // 窄屏换一套更小的坐标系：同样的 12px 文字在 720 宽的画布里缩到手机只有 6px
  const narrow = width < 620;
  const W = narrow ? Math.max(280, Math.round(width)) : 720;
  const H = narrow ? 156 : 206;
  const PL = narrow ? 28 : 34, PR = narrow ? 10 : 14, PT = 12, PB = 22;
  const iw = W - PL - PR, ih = H - PT - PB;
  const ts = s => new Date(s + 'T00:00:00').getTime();
  const t0 = ts(pts[0].d), t1 = ts(pts[pts.length - 1].d);
  const span = Math.max(864e5, t1 - t0);
  const lone = pts.length === 1;                  // 只有一天数据时把点放中间，别挤在左边的 Y 轴上
  const X = s => lone ? PL + iw / 2 : PL + (ts(s) - t0) / span * iw;
  let lo = Math.floor((Math.min(...pts.map(d => d.acc)) - 8) / 10) * 10;
  lo = Math.max(0, Math.min(60, lo));
  const Y = v => PT + (1 - (v - lo) / (100 - lo)) * ih;
  const maxN = Math.max(...pts.map(d => d.n));
  const bw = Math.max(2.5, Math.min(12, iw / (span / 864e5) * 0.45));
  const bars = pts.map(d => {
    const h = Math.max(1.5, d.n / maxN * ih * 0.38);
    return `<rect class="acc-bar" x="${(X(d.d) - bw / 2).toFixed(1)}" y="${(PT + ih - h).toFixed(1)}" width="${bw.toFixed(1)}" height="${h.toFixed(1)}" rx="1"><title>${d.d} · 首次 ${d.n} 题</title></rect>`;
  }).join('');
  const line = pts.map((d, i) => `${i ? 'L' : 'M'}${X(d.d).toFixed(1)},${Y(d.acc).toFixed(1)}`).join(' ');
  const area = `${line} L${X(pts[pts.length - 1].d).toFixed(1)},${PT + ih} L${X(pts[0].d).toFixed(1)},${PT + ih} Z`;
  // 7 日平滑：按题量加权，单日只做两三题不会把整条线拽下来
  const sm = [];
  for (const d of pts) {
    const hi = ts(d.d), low = hi - 6 * 864e5;
    let n = 0, c = 0;
    for (const x of pts) { const xt = ts(x.d); if (xt >= low && xt <= hi) { n += x.n; c += x.c; } }
    if (n >= 8) sm.push(X(d.d).toFixed(1) + ',' + Y(c / n * 100).toFixed(1));
  }
  const smooth = sm.length > 1 ? 'M' + sm.join(' L') : '';
  const grids = [0, 0.5, 1].map(f => {
    const v = lo + (100 - lo) * f, y = Y(v).toFixed(1);
    return `<line class="acc-grid" x1="${PL}" y1="${y}" x2="${W - PR}" y2="${y}"/>
      <text class="acc-axis" x="${PL - 6}" y="${(+y + 3.5).toFixed(1)}" text-anchor="end">${Math.round(v)}</text>`;
  }).join('');
  const dense = pts.length > 45;                  // 点位太密时缩小圆点，让线本身成为主角
  const dots = pts.map((d, i) => `<circle class="acc-dot${d.n < 5 && !lone ? ' thin' : ''}${i === pts.length - 1 ? ' now' : ''}" cx="${X(d.d).toFixed(1)}" cy="${Y(d.acc).toFixed(1)}" r="${lone ? 3.4 : d.n < 5 ? 1.6 : dense ? 1.9 : 2.4}"><title>${d.d} · ${Math.round(d.acc)}%（${d.c}/${d.n} 题）</title></circle>`).join('');
  const marks = (narrow ? [0, pts.length - 1] : [0, Math.floor((pts.length - 1) / 2), pts.length - 1])
    .filter((v, i, a) => a.indexOf(v) === i);
  const xlab = marks.map(i => `<text class="acc-axis" x="${X(pts[i].d).toFixed(1)}" y="${H - 6}" text-anchor="${lone ? 'middle' : i === 0 ? 'start' : i === pts.length - 1 ? 'end' : 'middle'}">${pts[i].d.slice(5).replace('-', '/')}</text>`).join('');
  return `<svg class="acc-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="首次作答正确率走势">
    <defs><linearGradient id="accFill" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" style="stop-color:var(--brand);stop-opacity:.26"/>
      <stop offset="1" style="stop-color:var(--brand);stop-opacity:0"/></linearGradient></defs>
    ${grids}${bars}
    <path class="acc-area" d="${area}"/>
    ${smooth ? `<path class="acc-smooth" d="${smooth}"/>` : ''}
    <path class="acc-line" d="${line}"/>
    ${dots}${xlab}</svg>`;
}

/* 每个模块/大类一行：实色条 = 首次正确率，竖线 = 复习正确率（同一把尺子上直接对比） */
function accPairList(firstList, reviewList, limit) {
  const rmap = {};
  (reviewList || []).forEach(x => rmap[x.k] = x);
  const rows = (firstList || []).filter(x => x.n > 0).slice(0, limit);
  if (!rows.length) return '<div class="acc-empty">练习后这里会显示正确率</div>';
  return rows.map(f => {
    const r = rmap[f.k];
    const fa = Math.round(f.acc), ra = r ? Math.round(r.acc) : null;
    const nm = f.k.length > 12 ? f.k.slice(0, 12) + '…' : f.k;
    return `<div class="accp">
      <div class="accp-h"><span class="nm" title="${esc(f.k)}">${esc(nm)}</span>
        <span class="nums"><b>${fa}%</b>${ra !== null ? `<span class="rv">复习 ${ra}%</span>` : ''}<span class="qn">${f.n} 题</span></span></div>
      <div class="accp-tr"><i style="width:${fa}%"></i>${ra !== null ? `<span class="mk" style="left:${Math.max(0, Math.min(100, ra))}%"></span>` : ''}</div>
    </div>`;
  }).join('');
}

/* 天 × 模块（大类）矩阵：颜色分 5 档，格子里写当天该模块的首次正确率 */
function accMatrix(srcRows, days, totalList, limit, labelWidth) {
  const cellOf = {}, tot = {};
  (srcRows || []).forEach(r => { (cellOf[r.k] = cellOf[r.k] || {})[r.d] = r; });
  (totalList || []).forEach(r => tot[r.k] = r);
  const keys = Object.keys(cellOf).sort((a, b) => (tot[b] ? tot[b].n : 0) - (tot[a] ? tot[a].n : 0))
    .slice(0, limit || 12);
  if (!keys.length) return '<div class="acc-empty">练习后这里会显示每天各模块的正确率</div>';
  const todayKey = days[days.length - 1];
  const head = `<div class="acc-mname"></div>` + days.map(d =>
    `<div class="acc-mhead${d === todayKey ? ' today' : ''}">${d.slice(5).replace('-', '/')}</div>`).join('');
  const body = keys.map(k => {
    const cells = days.map(d => {
      const c = (cellOf[k] || {})[d];
      if (!c || !c.n) return `<div class="acc-cell a0"></div>`;
      const a = Math.round(c.c / c.n * 100);
      const lv = a >= 80 ? 4 : a >= 65 ? 3 : a >= 50 ? 2 : 1;
      // 样本 1-2 题的格子颜色调淡：偶然性太大，别和做了十几题的同色看待
      return `<div class="acc-cell a${lv}${c.n < 3 ? ' thin' : ''}" title="${d} ${esc(k)} · 首次 ${c.n} 题 · 对 ${c.c} 题 · ${a}%">${a}</div>`;
    }).join('');
    const t = tot[k];
    return `<div class="acc-mname" title="${esc(k)}"><em>${esc(k)}</em>${t ? `<span>${Math.round(t.acc)}%</span>` : ''}</div>${cells}`;
  }).join('');
  return `<div class="acc-matrix" style="grid-template-columns:${labelWidth}px repeat(${days.length},minmax(0,1fr))">${head}${body}</div>`;
}

async function viewAccuracy(panel) {
  panel.innerHTML = '<p class="sub">正在加载正确率…</p>';
  let accv;
  try {
    accv = await API('/api/accuracy/v2');
  } catch (e) {
    if (!panel.isConnected) return;
    panel.innerHTML = '<p class="sub">暂时无法加载正确率。</p><button type="button" class="btn ghost">重试</button>';
    panel.querySelector('button').onclick = () => viewAccuracy(panel);
    return;
  }
  if (!panel.isConnected) return;
  panel.removeAttribute('aria-live');
  // ---- 正确率口径：首次 vs 复习（见 accLineSvg 上方注释） ----
  const F = accv.first || {}, R = accv.review || {};
  const fAcc = accPct(F), rAcc = accPct(R);
  const dayOf = back => { const d = new Date(); d.setDate(d.getDate() - back); return kgDay(d); };
  // 窗口汇总：日期是 ISO 字符串，直接比大小即可
  const winAgg = (from, to) => {
    const rows = (F.by_day || []).filter(x => x.d > from && x.d <= to);
    const n = rows.reduce((s, x) => s + x.n, 0), c = rows.reduce((s, x) => s + x.c, 0);
    return n ? { n, acc: c / n * 100 } : null;
  };
  const w30 = winAgg(dayOf(30), dayOf(0)), wPrev = winAgg(dayOf(60), dayOf(30));
  const accDelta = w30 && wPrev ? w30.acc - wPrev.acc : null;
  const chartDays = r => (F.by_day || []).filter(x => x.d >= dayOf(r - 1));

  panel.innerHTML = `
  <section class="folio-widget folio-accuracy" aria-labelledby="folio-accuracy-title">
    <div class="folio-panel-head"><h3 id="folio-accuracy-title">正确率</h3></div>
    <div class="acc-kpis">
      <div class="acc-kpi"><span class="lab">首次正确率</span>
        <b>${fAcc === null ? '—' : fAcc + '<i>%</i>'}</b>
        <span class="meta">${F.n ? F.n + ' 题 · 真实水平' : '还没有首次作答'}</span></div>
      <div class="acc-kpi"><span class="lab">复习正确率</span>
        <b class="rv">${rAcc === null ? '—' : rAcc + '<i>%</i>'}</b>
        <span class="meta">${R.n ? R.n + ' 题 · 巩固效果' : '复习时选选项才有统计'}</span></div>
      <div class="acc-kpi"><span class="lab">近 30 天首次</span>
        <b>${w30 ? Math.round(w30.acc) + '<i>%</i>' : '—'}</b>
        <span class="meta ${accDelta > 0 ? 'up' : accDelta < 0 ? 'down' : ''}">${accDelta === null ? '暂无环比'
          : Math.abs(accDelta) < 0.05 ? '与前 30 天持平'
            : (accDelta > 0 ? '↑ ' : '↓ ') + Math.abs(accDelta).toFixed(1) + ' pt 较前 30 天'}</span></div>
    </div>
    <div class="acc-bar-head">
      <span class="acc-cap">每日首次正确率</span>
      <div class="seg" id="acc-range" role="group" aria-label="时间范围">
        <button type="button" class="seg-btn" data-r="30">30 天</button>
        <button type="button" class="seg-btn on" data-r="60">60 天</button>
        <button type="button" class="seg-btn" data-r="120">120 天</button>
      </div>
    </div>
    <div id="acc-chart"></div>
    <div class="acc-legend"><span class="lg"><i class="ln"></i>每日首次</span><span class="lg"><i class="sm"></i>7 日平滑</span><span class="lg"><i class="br"></i>当天首次题量</span></div>
    <p class="acc-note">首次 = 每道题第一次做时的客观对错（复习不计）；复习 = 复习时重新选选项的对错。直接看答案的题不进统计，两个数字互不干扰。</p>
  </section>
  <section class="folio-widget folio-accuracy-pairs" aria-labelledby="folio-pairs-title">
    <div class="folio-panel-head"><h3 id="folio-pairs-title">各模块 / 各大类正确率</h3></div>
    <div class="seg" id="acc-dim" role="group" aria-label="统计维度">
      <button type="button" class="seg-btn on" data-d="module">按模块</button>
      <button type="button" class="seg-btn" data-d="category">按大类</button>
    </div>
    <div id="acc-pairs">${accPairList(F.by_module, R.by_module, 12)}</div>
    <div class="acc-legend"><span class="lg"><i class="ln solid"></i>首次正确率</span><span class="lg"><i class="mk"></i>复习正确率（同一标尺上的位置）</span></div>
  </section>
  <section class="folio-widget folio-accuracy-days" aria-labelledby="folio-accuracy-days-title">
    <div class="folio-panel-head"><h3 id="folio-accuracy-days-title">按天查看首次正确率</h3></div>
    <div class="seg" id="acc-heat-dim" role="group" aria-label="矩阵维度">
      <button type="button" class="seg-btn on" data-d="module">按模块</button>
      <button type="button" class="seg-btn" data-d="category">按大类</button>
    </div>
    <div class="acc-matrix-wrap" id="acc-heat"></div>
    <div class="acc-legend"><span class="lg">首次正确率</span>
      <span class="lg"><i class="sw a1"></i>＜50%</span><span class="lg"><i class="sw a2"></i>50–64</span>
      <span class="lg"><i class="sw a3"></i>65–79</span><span class="lg"><i class="sw a4"></i>≥80%</span>
      <span class="lg tip">格内数字 = 当天该模块的首次正确率（1–2 题的格子已调淡）</span></div>
  </section>`;
  // 按组件宽度绘图，切换筛选或改变窗口尺寸不重新取数。
  const chart = panel.querySelector('#acc-chart');
  const matrix = panel.querySelector('#acc-heat');
  let range = 60, matrixDim = 'module';
  let prevChartWidth, prevMatrixCols, prevLabelWidth;
  const drawChart = (force = false) => {
    const width = chart.clientWidth;
    if (!width || (!force && width === prevChartWidth)) return;
    prevChartWidth = width;
    chart.innerHTML = accLineSvg(chartDays(range), width);
  };
  const drawMatrix = (force = false) => {
    const width = matrix.clientWidth;
    if (!width) return;
    const labelWidth = width < 400 ? 86 : 110;
    const columns = Math.max(4, Math.min(14, Math.floor((width - labelWidth - 3) / 34)));
    if (!force && columns === prevMatrixCols && labelWidth === prevLabelWidth) return;
    prevMatrixCols = columns;
    prevLabelWidth = labelWidth;
    const days = Array.from({ length: columns }, (_, i) => dayOf(columns - 1 - i));
    matrix.innerHTML = matrixDim === 'module'
      ? accMatrix(F.by_day_module, days, F.by_module, 8, labelWidth)
      : accMatrix(F.by_day_category, days, F.by_category, 10, labelWidth);
  };
  const observer = new ResizeObserver(() => {
    if (!panel.isConnected) { observer.disconnect(); return; }
    drawChart();
    drawMatrix();
  });
  drawChart();
  drawMatrix();
  observer.observe(chart);
  observer.observe(matrix);
  const bindSeg = (selector, onChange) => {
    const buttons = panel.querySelectorAll(selector + ' .seg-btn');
    buttons.forEach(button => {
      button.setAttribute('aria-pressed', String(button.classList.contains('on')));
      button.onclick = () => {
        buttons.forEach(other => {
          other.classList.toggle('on', other === button);
          other.setAttribute('aria-pressed', String(other === button));
        });
        onChange(button.dataset.r || button.dataset.d);
      };
    });
  };
  bindSeg('#acc-range', r => { range = Number(r); drawChart(true); });
  bindSeg('#acc-dim', dim => {
    panel.querySelector('#acc-pairs').innerHTML = dim === 'module'
      ? accPairList(F.by_module, R.by_module, 12)
      : accPairList((F.by_category || []).filter(x => x.n >= 8), R.by_category, 14);
  });
  bindSeg('#acc-heat-dim', dim => { matrixDim = dim; drawMatrix(true); });
}

async function initUserBackupSettings() {
  const list = document.getElementById('user-backup-list');
  const tip = document.getElementById('user-backup-tip');
  if (!list) return;
  const refresh = async () => {
    const data = await API('/api/user-backup/config');
    const rows = data.snapshots || [];
    if (tip) tip.textContent = rows.length
      ? `当前 1 份 · 最近保存 ${new Date(rows[0].mtime * 1000).toLocaleString()}`
      : '暂无云端快照';
    list.innerHTML = rows.length
      ? `<div style="overflow:auto"><table class="tbl"><thead><tr><th>快照日期</th><th>生成时间</th><th>大小</th><th>操作</th></tr></thead><tbody>${rows.map(s => `<tr><td><code>${esc(String(s.name).replace(/^account-|\.json$/g, ''))}</code></td><td>${new Date(s.mtime * 1000).toLocaleString()}</td><td>${(s.size / 1024).toFixed(1)} KB</td><td><button class="btn ghost sm ub-download" data-name="${esc(s.name)}">下载</button> <button class="btn ghost sm ub-restore" data-name="${esc(s.name)}">恢复</button> <button class="btn danger sm ub-delete" data-name="${esc(s.name)}">删除</button></td></tr>`).join('')}</tbody></table></div>`
      : '<p class="sub" style="margin:0">暂无云端快照，点「立即保存到云端」生成第一份。</p>';
    list.querySelectorAll('.ub-download').forEach(btn => btn.onclick = () => {
      location.href = '/api/user-backup/download?token=' + encodeURIComponent(tok()) + '&name=' + encodeURIComponent(btn.dataset.name);
    });
    list.querySelectorAll('.ub-restore').forEach(btn => btn.onclick = async () => {
      const d = String(btn.dataset.name).replace(/^account-|\.json$/g, '');
      if (!confirm(`把 ${d} 的云端快照合并回当前账号？\n同一题以较新的记录为准，不会回退更晚的进度。`)) return;
      try { await POST('/api/user-backup/restore', { name: btn.dataset.name }); toast('已从云端快照恢复'); await refresh(); }
      catch (e) { alert('恢复失败：' + (e.message || e)); }
    });
    list.querySelectorAll('.ub-delete').forEach(btn => btn.onclick = async () => {
      if (!confirm(`永久删除云端快照 ${btn.dataset.name}？删除后不可恢复。`)) return;
      try { await POST('/api/user-backup/delete', { name: btn.dataset.name }); await refresh(); toast('快照已删除'); }
      catch (e) { alert('删除失败：' + (e.message || e)); }
    });
  };
  try {
    await refresh();
    document.getElementById('user-backup-now').onclick = async (e) => {
      const btn = e.currentTarget;
      btn.disabled = true; btn.textContent = '保存中…';
      try { await POST('/api/user-backup/run', {}); await refresh(); toast('已保存到云端'); }
      catch (err) { alert('保存失败：' + (err.message || err)); }
      finally { btn.disabled = false; btn.textContent = '立即保存到云端'; }
    };
  } catch (e) { list.textContent = '云端快照加载失败：' + (e.message || e); }
}

function announceTimeLabel(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  if (isNaN(d.getTime())) return '';
  const p = n => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

function announcementHTML(item) {
  const stamp = announceTimeLabel(item && item.updated);
  return `<div class="modal announce-modal" role="dialog" aria-modal="true" aria-labelledby="announcement-title">
    <div class="announce-head">
      <span class="announce-badge" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor"
        stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M3 11v2a1 1 0 0 0 1 1h2l4.5 3.5A1 1 0 0 0 12 16.7V6.3a1 1 0 0 0-1.5-.8L6 9H4a1 1 0 0 0-1 1z"/><path d="M16 8.5a4 4 0 0 1 0 7"/><path d="M18.5 6a7 7 0 0 1 0 12"/></svg></span>
      <div style="flex:1;min-width:0">
        <p class="announce-kicker">管理员公告</p>
        <h2 id="announcement-title">${esc((item && item.title) || '公告')}</h2>
      </div>
    </div>
    <div class="announce-body">${esc((item && item.content) || '')}</div>
    <div class="announce-foot">
      <span class="announce-time">${stamp ? '发布于 ' + esc(stamp) : ''}</span>
      <button class="btn ok" id="announcement-ack">知晓</button>
    </div>
  </div>`;
}

function openAnnouncementPreview(title, content) {
  const mask = document.createElement('div');
  mask.className = 'modal-mask is-preview';
  mask.innerHTML = announcementHTML({ title, content, updated: new Date().toISOString() });
  document.body.appendChild(mask);
  const btn = mask.querySelector('#announcement-ack');
  btn.textContent = '关闭预览';
  btn.onclick = () => mask.remove();
  mask.addEventListener('click', e => { if (e.target === mask) mask.remove(); });
}

async function showAnnouncementIfNeeded() {
  if (!ME || VIEWAS || sessionStorage.getItem('kg_announcement_open') === '1') return;
  try {
    const data = await API('/api/announcement');
    const item = data.announcement;
    if (!item || data.seen) return;
    const mask = document.createElement('div');
    mask.className = 'modal-mask';
    mask.innerHTML = announcementHTML(item);
    document.body.appendChild(mask);
    sessionStorage.setItem('kg_announcement_open', '1');
    mask.querySelector('#announcement-ack').onclick = async () => {
      try { await POST('/api/announcement/read', { id: item.id }); mask.remove(); sessionStorage.removeItem('kg_announcement_open'); }
      catch (e) { alert('确认失败：' + (e.message || e)); }
    };
  } catch (e) { console.warn('[announcement]', e); }
}

async function initAdminSettings() {
  const root = document.getElementById('admin-users');
  // 整卷导入：读文件 → 校验由服务端做 → 成功后就地显示新增/更新条数
  const pickBtn = document.getElementById('admin-paper-pick');
  const fileInput = document.getElementById('admin-paper-file');
  if (pickBtn && fileInput) {
    pickBtn.onclick = () => fileInput.click();
    fileInput.onchange = async () => {
      const f = fileInput.files && fileInput.files[0]; if (!f) return;
      const tip = document.getElementById('admin-paper-tip');
      const out = document.getElementById('admin-paper-result');
      tip.textContent = '导入中…'; out.innerHTML = '';
      let payload;
      try { payload = JSON.parse(await f.text()); }
      catch (e) { tip.textContent = ''; out.innerHTML = '<p class="sub" style="color:var(--bad)">JSON 解析失败：' + esc(String(e.message || e)) + '</p>'; return; }
      try {
        const r = await POST('/api/admin/paper/import', payload);
        tip.textContent = '';
        out.innerHTML = `<p class="sub" style="margin:0">✅ 已导入 <b>${esc(r.paper)}</b>：共 ${r.total} 题（新增 ${r.inserted} · 复用 ${r.updated}），可在「模拟考试 → 整卷真题」里选到。</p>`;
        toast('试卷导入完成');
      } catch (e) {
        tip.textContent = '';
        out.innerHTML = '<p class="sub" style="color:var(--bad)">导入失败：' + esc(String(e.message || e)) + '</p>';
      }
      fileInput.value = '';
    };
  }
  const renderUsers = async () => {
    const d = await API('/api/admin/users');
    root.innerHTML = `<div style="overflow:auto"><table class="tbl"><thead><tr><th>名称</th><th>用户名</th><th>角色</th><th>复习记录</th><th>账号 ID</th><th>操作</th></tr></thead><tbody>${(d.users || []).map(u => `<tr data-uid="${esc(u.id)}"><td><input class="au-name" value="${esc(u.name)}"></td><td><input class="au-username" value="${esc(u.username)}"></td><td>${u.role === 'admin' ? '管理员（唯一）' : '普通账号'}</td><td>${u.reviews || 0}</td><td><code>${esc(u.id)}</code></td><td><input class="au-password" type="password" placeholder="新密码（留空不改）" autocomplete="new-password"><button class="btn sm au-save">保存</button> ${u.role === 'admin' ? '' : '<button class="btn danger sm au-delete">删除</button>'}</td></tr>`).join('')}</tbody></table></div>`;
    root.querySelectorAll('.au-save').forEach(btn => btn.onclick = async () => {
      const tr = btn.closest('tr');
      try {
        await POST('/api/admin/account/update', { uid: tr.dataset.uid,
          name: tr.querySelector('.au-name').value, username: tr.querySelector('.au-username').value,
          password: tr.querySelector('.au-password').value });
        tr.querySelector('.au-password').value = '';
        toast('账号信息已保存');
        if (tr.dataset.uid === ME.id) { ME.name = tr.querySelector('.au-name').value; ME.username = tr.querySelector('.au-username').value; }
      } catch (e) { alert('保存失败：' + (e.message || e)); }
    });
    root.querySelectorAll('.au-delete').forEach(btn => btn.onclick = async () => {
      const tr = btn.closest('tr');
      if (!confirm(`确定删除账号「${tr.querySelector('.au-username').value}」及其全部学习数据？此操作不可撤销。`)) return;
      try { await POST('/api/admin/account/delete', { uid: tr.dataset.uid }); await renderUsers(); }
      catch (e) { alert('删除失败：' + (e.message || e)); }
    });
  };
  const refreshBackups = async () => {
    const d = await API('/api/admin/backups');
    const box = document.getElementById('admin-backup-list');
    const tip = document.getElementById('admin-backup-tip');
    const rows = d.snapshots || [];
    const who = document.getElementById('admin-current');
    if (who) who.textContent = d.admin || (ME && ME.username) || '—';
    if (tip) tip.textContent = `保留最近 ${d.keep || 7} 份 · 当前 ${rows.length} 份`;
    const html = rows.map(s => {
      const t = new Date(s.mtime * 1000).toLocaleString();
      const badge = s.valid ? `<span class="tag">${esc(s.kind || '快照')}</span>` : '<span class="tag" style="color:var(--bad)">校验失败</span>';
      return `<tr><td><code>${esc(s.name)}</code></td><td>${t}</td><td>${(s.size / 1048576).toFixed(2)} MB</td><td>${badge}</td><td><button class="btn ghost sm bk-download" data-name="${esc(s.name)}">下载</button> <button class="btn ghost sm bk-restore" data-name="${esc(s.name)}"${s.valid ? '' : ' disabled'}>恢复</button> <button class="btn danger sm bk-delete" data-name="${esc(s.name)}">删除</button></td></tr>`;
    }).join('');
    box.innerHTML = rows.length
      ? `<div style="overflow:auto"><table class="tbl"><thead><tr><th>快照文件</th><th>生成时间</th><th>大小</th><th>类型</th><th>操作</th></tr></thead><tbody>${html}</tbody></table></div>`
      : '<p class="sub" style="margin:0">暂无全库快照，点「立即创建快照」生成第一份。</p>';
    box.querySelectorAll('.bk-download').forEach(btn => btn.onclick = () => {
      location.href = '/api/backup/download?token=' + encodeURIComponent(tok()) + '&name=' + encodeURIComponent(btn.dataset.name);
    });
    box.querySelectorAll('.bk-restore').forEach(btn => btn.onclick = async () => {
      if (!confirm(`将用快照 ${btn.dataset.name} 替换当前全库（所有账号的学习数据）。\n系统会先自动保存当前库作为恢复前保护快照。继续？`)) return;
      try { await POST('/api/backup/restore', { name: btn.dataset.name }); alert('全库恢复完成，建议重新登录。'); location.reload(); }
      catch (e) { alert('恢复失败：' + (e.message || e)); }
    });
    box.querySelectorAll('.bk-delete').forEach(btn => btn.onclick = async () => {
      if (!confirm(`永久删除快照 ${btn.dataset.name}？此操作不可撤销。`)) return;
      try { await POST('/api/backup/delete', { name: btn.dataset.name }); await refreshBackups(); toast('快照已删除'); }
      catch (e) { alert('删除失败：' + (e.message || e)); }
    });
  };
  try {
    await renderUsers(); await refreshBackups();
    document.getElementById('admin-backup-now').onclick = async (e) => {
      const btn = e.currentTarget;
      btn.disabled = true; btn.textContent = '创建中…';
      try { await POST('/api/backup/run', {}); await refreshBackups(); toast('全库快照已创建'); }
      catch (err) { alert('创建失败：' + (err.message || err)); }
      finally { btn.disabled = false; btn.textContent = '立即创建快照'; }
    };
    const title = document.getElementById('admin-announcement-title');
    const content = document.getElementById('admin-announcement-content');
    const counter = document.getElementById('admin-announcement-count');
    const syncCount = () => {
      if (!counter || !content) return;
      const n = (content.value || '').length;
      counter.textContent = n + ' 字';
    };
    if (content && counter) { content.addEventListener('input', syncCount); syncCount(); }
    const previewBtn = document.getElementById('admin-announcement-preview');
    if (previewBtn) previewBtn.onclick = () => {
      const t = (title.value || '').trim();
      const c = (content.value || '').trim();
      if (!t && !c) { alert('先写个标题或正文，再预览效果'); return; }
      openAnnouncementPreview(t || '公告', c || '（正文为空）');
    };
    document.getElementById('admin-announcement-publish').onclick = async () => {
      try {
        await POST('/api/admin/announcement', { title: title.value, content: content.value });
        title.value = ''; content.value = ''; syncCount(); toast('公告已发布');
      } catch (e) { alert('公告发布失败：' + (e.message || e)); }
    };
  } catch (e) { root.textContent = '管理员数据加载失败：' + (e.message || e); }
}

/* ---------- 管理员：应用更新 ---------- */
function initAdminUpdate() {
  const card = document.getElementById('admin-update-card');
  if (!card) return;
  const $ = id => document.getElementById(id);
  const sel = $('upd-source'), prefixField = $('upd-prefix-field'), prefixInp = $('upd-prefix');
  const tokenInp = $('upd-token'), msgEl = $('upd-msg'), logEl = $('upd-log');
  const progEl = $('upd-progress'), fillEl = $('upd-bar-fill'), progText = $('upd-progress-text');
  const btnCheck = $('upd-check'), btnApply = $('upd-apply'), btnForce = $('upd-force'), btnRollback = $('upd-rollback');
  const curEl = $('upd-cur'), latestEl = $('upd-latest'), commitEl = $('upd-commit'), checkedEl = $('upd-checked');
  let status = null, pollTimer = null, inited = false, runningVersion = '', pinging = false;

  const setMsg = (t, bad) => { if (!msgEl) return; msgEl.textContent = t || ''; msgEl.classList.toggle('bad', !!bad); };
  const syncPrefix = () => { if (prefixField) prefixField.hidden = sel.value !== 'custom'; };
  sel.onchange = syncPrefix;
  const baseCfg = () => ({ source: sel.value, custom_prefix: prefixInp.value.trim() });
  const withToken = o => { const t = tokenInp.value.trim(); if (t) o.gh_token = t; return o; };
  // 更新接口需要服务端给的中文错误原文（全局 POST 只保留状态码），这里单独处理
  const updPost = async (path, body) => {
    const r = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(Object.assign({}, body || {}, { token: tok() })) });
    let d = {}; try { d = await r.json(); } catch (e) {}
    if (!r.ok) throw new Error(d.error || ('服务器返回 ' + r.status));
    return d;
  };

  const showProgress = job => {
    if (!job) return;
    progEl.hidden = false;
    const pct = Math.max(0, Math.min(100, Number(job.percent) || 0));
    fillEl.style.width = pct + '%';
    progText.textContent = (job.message || '') + ' · ' + pct + '%';
    if (job.logs && job.logs.length > 1) {
      logEl.hidden = false;
      logEl.textContent = job.logs.slice(-14).join('\n');
      logEl.scrollTop = logEl.scrollHeight;
    }
  };

  const render = (d, syncCfg) => {
    if (!d) return;
    status = d;
    curEl.textContent = d.current_version || '—';
    const cfg = d.config || {};
    if (!inited) {
      sel.innerHTML = (cfg.sources || []).map(x => `<option value="${esc(x.id)}">${esc(x.label)}</option>`).join('');
      inited = true;
    }
    sel.value = cfg.source || 'auto';
    prefixInp.value = cfg.custom_prefix || '';
    syncPrefix();
    tokenInp.placeholder = cfg.has_token ? '已保存 Token（留空保持原值）' : '未设置（可选，留空即可）';
    const lc = d.last_check, st = d.state || {}, job = d.job || {};
    if (lc && lc.ok && lc.latest) {
      latestEl.textContent = lc.latest.version || '—';
      const sha = lc.latest.sha ? lc.latest.sha.slice(0, 8) : '';
      commitEl.textContent = lc.latest.message ? ((sha ? sha + ' · ' : '') + lc.latest.message) : (sha || '—');
      checkedEl.textContent = lc.checked_at || '—';
    } else if (lc && !lc.ok) {
      latestEl.textContent = '—'; commitEl.textContent = '—'; checkedEl.textContent = lc.checked_at || '—';
    } else {
      latestEl.textContent = '—';
      commitEl.textContent = st.commit ? ('当前同步提交 ' + st.commit.slice(0, 8)) : '尚未检查';
      checkedEl.textContent = st.updated_at || '—';
    }
    const busy = !!job.running;
    btnCheck.disabled = busy;
    btnCheck.textContent = busy ? '更新进行中…' : '检查更新';
    btnApply.hidden = !(!busy && lc && lc.ok && lc.has_update);
    btnForce.hidden = !(!busy && lc && lc.ok && lc.newer_local);
    btnRollback.hidden = !(!busy && (st.backups || []).length);
    if ((st.backups || []).length) {
      const b = st.backups[0];
      btnRollback.title = `回滚到 ${b.from_version}（备份于 ${b.created_at}）`;
    }
    // 提示：任务进行中/失败/完成优先，其次检查结果
    if (job.running || job.restarting) {
      showProgress(job);
      if (job.restarting) setMsg('更新完成，正在重启服务…');
      else if (job.kind === 'rollback') setMsg('正在回滚，请勿关闭页面…');
      else setMsg('正在更新，请勿关闭页面…');
    } else if (job.phase === 'error') {
      progEl.hidden = true;
      setMsg('更新失败：' + (job.error || job.message || ''), true);
    } else if (lc && lc.ok) {
      if (lc.has_update) setMsg(`发现新版本 ${lc.latest.version}${lc.warning ? '（' + lc.warning + '）' : ''}：点「立即更新」拉取。`);
      else if (lc.newer_local) setMsg(`仓库版本 ${lc.latest.version} 低于当前 ${lc.current_version}：本机可能有尚未发布的改动；如确要覆盖请用「强制覆盖」。`, true);
      else setMsg(`当前已是最新版本（${lc.current_version || d.current_version}）${lc.warning ? ' · ' + lc.warning : ''}。`);
    } else if (lc && lc.error) {
      setMsg('检查失败：' + lc.error, true);
    } else if (d.current_version) {
      setMsg('尚未检查更新：选好更新源后点「检查更新」。');
    }
  };

  const stopPoll = () => { if (pollTimer) { clearInterval(pollTimer); pollTimer = null; } };
  const startPing = oldVer => {
    if (pinging) return;
    pinging = true;
    let sawDown = false, tries = 0;
    setMsg('服务正在重启，等待新版本就绪…');
    const tick = async () => {
      tries++;
      try {
        const r = await fetch('/api/version?t=' + Date.now());
        const d = await r.json().catch(() => ({}));
        if (r.ok && d && d.version) {
          if (sawDown || (oldVer && d.version !== oldVer)) { location.reload(); return; }
        } else { sawDown = true; }
      } catch (e) { sawDown = true; }
      if (tries > 60) { pinging = false; setMsg('等待重启超时，请手动刷新页面确认版本。', true); return; }
      setTimeout(tick, 1200);
    };
    setTimeout(tick, 1500);
  };

  const pollJob = () => {
    stopPoll();
    let fails = 0;
    pollTimer = setInterval(async () => {
      try {
        const d = await API('/api/admin/update/status');
        fails = 0;
        render(d);
        const job = d.job || {};
        if (job.restarting) { stopPoll(); startPing(runningVersion || d.current_version); return; }
        if (!job.running) stopPoll();
      } catch (e) {
        // 服务正在重启：接口短暂不可用，连续失败即转入版本探测
        fails++;
        if (fails >= 2) { stopPoll(); startPing(runningVersion); }
      }
    }, 1000);
  };

  btnCheck.onclick = async () => {
    btnCheck.disabled = true;
    setMsg('正在检查更新…');
    try {
      const res = await updPost('/api/admin/update/check', withToken(baseCfg()));
      tokenInp.value = '';
      const d = await API('/api/admin/update/status');
      render(d, true);
      if (!res.ok) setMsg('检查失败：' + (res.error || '未知错误'), true);
      else if (res.has_update) setMsg(`发现新版本 ${res.latest.version}${res.warning ? '（' + res.warning + '）' : ''}：点「立即更新」拉取。`);
      else if (res.newer_local) setMsg(`仓库版本 ${res.latest.version} 低于当前 ${res.current_version}：本机可能有尚未发布的改动；如确要覆盖请用「强制覆盖」。`, true);
      else setMsg(`当前已是最新版本（${res.current_version}）${res.warning ? ' · ' + res.warning : ''}。`);
    } catch (e) {
      setMsg('检查失败：' + (e.message || e), true);
      btnCheck.disabled = false;
    }
  };

  const doApply = async force => {
    const lc = status && status.last_check;
    const v = (lc && lc.latest && lc.latest.version) || '';
    const txt = force
      ? `强制用仓库版本 ${v} 覆盖当前代码（${status.current_version}）？\n\n这会丢弃本机尚未发布的改动；账号数据与题库不受影响。`
      : `确认更新到 ${v}？\n\n将下载仓库更新包、替换程序文件并自动重启服务，页面约有几秒短暂断线后自动刷新。账号数据与题库不受影响。`;
    if (!confirm(txt)) return;
    runningVersion = (status && status.current_version) || '';
    try {
      const r0 = await updPost('/api/admin/update/apply', withToken(Object.assign(baseCfg(), { force: !!force })));
      tokenInp.value = '';
      setMsg('更新任务已启动…');
      progEl.hidden = false;
      fillEl.style.width = '0%';
      if (r0 && r0.job) showProgress(r0.job);
      pollJob();
    } catch (e) { setMsg('启动更新失败：' + (e.message || e), true); }
  };
  btnApply.onclick = () => doApply(false);
  btnForce.onclick = () => doApply(true);

  btnRollback.onclick = async () => {
    const b = status && (status.state || {}).backups && status.state.backups[0];
    if (!b) return;
    if (!confirm(`确认回滚到 ${b.from_version}？\n\n将把程序文件恢复为该版本并重启服务；账号数据不变。`)) return;
    runningVersion = (status && status.current_version) || '';
    try {
      const r0 = await updPost('/api/admin/update/rollback', {});
      setMsg('正在回滚…');
      progEl.hidden = false;
      fillEl.style.width = '0%';
      if (r0 && r0.job) showProgress(r0.job);
      pollJob();
    } catch (e) { setMsg('启动回滚失败：' + (e.message || e), true); }
  };

  (async () => {
    try {
      const d = await API('/api/admin/update/status');
      render(d, true);
      const job = d.job || {};
      if (job.running) { runningVersion = d.current_version || ''; pollJob(); }
    } catch (e) {
      setMsg('读取更新状态失败：' + (e.message || e), true);
    }
  })();
}

/* ---------- settings ---------- */
async function viewSettings() {
  const routeHash = location.hash;
  const paceD = await API('/api/review/plan').catch(() => null);
  if (location.hash !== routeHash) return;
  const pacing = (paceD && paceD.pacing) || 'std';
  REVIEW_PREFS = (paceD && paceD.review_settings) || REVIEW_PREFS;
  const reviewCfg = REVIEW_PREFS;
  const palette = getPalette();
  const settingsSections = [
    ['appearance', '外观', 'sun'], ['study', '学习', 'study'],
    ['backup', '数据与备份', 'materials'],
    ...(ME?.role === 'admin' ? [['admin', '管理', 'settings']] : []),
    ['account', '账号与同步', 'coach'],
  ];
  const sectionHead = (id, description) => {
    const [, title, icon] = settingsSections.find(entry => entry[0] === id);
    return `<header class="settings-heading"><span class="work-icon">${uiIcon(icon)}</span>
      <div><h2 tabindex="-1">${title}</h2><p class="sub">${description}</p></div></header>`;
  };
  const PACE_TIP = {
    tight: '紧凑 ×0.7：间隔更短，重见频率高，适合考前冲刺期。',
    std: '标准 ×1.0：首次间隔按设置值（当前默认忘记 1 天、困难 1 天、一般 3 天、熟悉 5 天），之后按掌握度指数增长。',
    loose: '舒缓 ×1.6：间隔更长，每天复习压力小，适合时间紧张的备考期。',
  };
  const settingsNav = `<nav class="settings-index" aria-label="设置分类">
    ${settingsSections.map(([id, label, icon]) => `<button type="button" data-setting-target="prefs-${id}"${id === 'appearance' ? ' aria-current="location"' : ''}>${uiIcon(icon)}<span>${label}</span></button>`).join('')}
  </nav>`;
  app.innerHTML = `
  <div class="folio workspace folio-settings">
  ${workspaceHead('设置', '', '', '', settingsNav)}
  <div class="settings-layout">
  <div class="settings-content">
  <section class="settings-section" id="prefs-appearance" aria-label="外观">
    ${sectionHead('appearance', '调整主题、字号和页面布局。')}
    <div class="settings-grid">
    <div class="workspace-panel settings-panel">
    <fieldset class="settings-fieldset" id="st-theme">
      <legend>显示模式</legend>
      <div class="settings-options">
        ${[['light', '浅色'], ['dark', '深色'], ['auto', '跟随系统']].map(([id, label]) => `<label><input type="radio" name="settings-theme" value="${id}"${id === getTheme() ? ' checked' : ''}><span>${label}</span></label>`).join('')}
      </div>
    </fieldset>
    <div class="settings-preview" aria-hidden="true">
      <span class="settings-preview-rail">${uiIcon('home')}${uiIcon('study')}${uiIcon('settings')}</span>
      <div class="settings-preview-body"><span class="settings-preview-label">界面预览</span>
        <strong>开始练习</strong><small>选择模块，继续备考</small>
        <span class="settings-preview-chip">新题练习 ${uiIcon('arrow')}</span>
      </div>
    </div>
    <fieldset class="settings-fieldset" id="st-fonts">
      <legend>界面字号</legend>
      <div class="settings-options settings-font-options">
        ${[14, 15, 16, 17, 18, 19].map(px => `<label><input type="radio" name="settings-font" value="${px}" aria-label="${px} 像素"${px === getFont() ? ' checked' : ''}><span>${px}</span></label>`).join('')}
      </div>
    </fieldset>
    </div>
    <div class="workspace-panel settings-panel">
    <fieldset class="palette-picker" id="st-palette">
      <legend>界面配色</legend>
      <p class="sub settings-palette-note">8 个色系 × 3 档墨色（清 / 雅 / 浓）。只改主题墨色，纸面与墨字保持稳定；选择后立即预览。</p>
      <div class="palette-family-tabs" role="tablist" aria-label="配色色系">
        ${PALETTE_FAMILIES.map(([family, items]) => {
          const active = items.some(([id]) => id === palette);
          return `<button type="button" class="palette-family-tab${active ? ' is-active' : ''}" role="tab" aria-selected="${active}" data-palette-family="${family}">${family}</button>`;
        }).join('')}
      </div>
      <div class="palette-panels">
        ${PALETTE_FAMILIES.map(([family, items]) => {
          const active = items.some(([id]) => id === palette);
          return `<div class="palette-family-panel" role="tabpanel" aria-label="${family}色系配色" data-palette-panel="${family}"${active ? '' : ' hidden'}>
            <div class="palette-family-row" role="group" aria-label="${family}配色">
              ${items.map(([id, name]) => `
                <label class="palette-choice" data-palette-swatch="${id}" title="${name}">
                  <input type="radio" name="interface-palette" value="${id}" aria-label="${name}"${id === palette ? ' checked' : ''}>
                  <span class="palette-option">
                    <span class="palette-preview" aria-hidden="true"></span>
                    <span class="palette-caption">${name}</span>
                    <span class="palette-check" aria-hidden="true"></span>
                  </span>
                </label>`).join('')}
            </div>
          </div>`;
        }).join('')}
      </div>
    </fieldset>
    </div>
    <div class="workspace-panel settings-wide settings-toggle-panel">
      <div class="settings-toggle-row"><div><h3 id="st-focus-title">专注模式</h3><p class="sub">隐藏侧栏，正文居中。</p></div>
        <button type="button" class="settings-switch" id="st-focus" role="switch" aria-labelledby="st-focus-title" aria-checked="false"></button></div>
      <div class="settings-toggle-row" id="st-navfit-row"><div><h3 id="st-navfit-title">收起桌面侧栏</h3><p class="sub">为内容区腾出空间 · Ctrl+B</p></div>
        <button type="button" class="settings-switch" id="st-navfit" role="switch" aria-labelledby="st-navfit-title" aria-checked="false"></button></div>
      </div>
    </div>
  </section>
  <section class="settings-section" id="prefs-study" aria-label="学习">
    ${sectionHead('study', '设置每日目标、答题习惯与复习节奏。')}
    <div class="settings-grid">
    <form class="workspace-panel settings-wide settings-goal" id="st-num-form">
      <h3>做题数量</h3>
      <p class="sub">每组题量用于新练习，每日目标统计全天完成的题量。</p>
      <div class="settings-goal-fields">
        <label class="fld">每组题量<input id="st-size" type="number" min="1" max="200" required value="${loadSessionSize()}"></label>
        <label class="fld">每日目标<input id="st-goal" type="number" min="1" max="500" required></label>
        <button class="btn" id="st-num-save" type="submit" disabled>保存题量</button>
      </div>
      <p class="sub" id="st-goal-cur" role="status">正在读取每日目标…</p>
    </form>
    <div class="workspace-panel settings-panel">
    <h3>答题模式</h3>
    <div class="seg" id="st-amode" role="radiogroup" aria-label="答题模式">
      <button type="button" class="seg-btn ${getAnswerMode() === 'instant' ? 'on' : ''}" data-m="instant" role="radio" aria-checked="${getAnswerMode() === 'instant'}">边答边对</button>
      <button type="button" class="seg-btn ${getAnswerMode() === 'deferred' ? 'on' : ''}" data-m="deferred" role="radio" aria-checked="${getAnswerMode() === 'deferred'}">先答后对</button>
    </div>
    <p class="sub" id="st-amode-tip" style="margin:10px 0 0">${ANSWER_MODE_TIP[getAnswerMode()]}</p>
  </div>
  <div class="workspace-panel settings-panel">
    <h3>复习节奏</h3>
    <div class="seg" id="st-pace" role="radiogroup" aria-label="复习节奏">
      ${[['tight', '紧凑'], ['std', '标准'], ['loose', '舒缓']].map(([v, n]) =>
      `<button type="button" class="seg-btn ${pacing === v ? 'on' : ''}" data-p="${v}" role="radio" aria-checked="${pacing === v}">${n}</button>`).join('')}
    </div>
    <p class="sub" id="st-pace-tip" style="margin:10px 0 0">${PACE_TIP[pacing]}</p>
  </div>
  <form class="workspace-panel settings-wide settings-panel" id="st-review-settings">
    <h3>复习计划设置</h3>
    <p class="sub">先练新题不会占用复习额度；每天到期复习会按这个目标安排，未做的题留到后续日期。目标是进度参考，<b>达到后仍可继续复习</b>。0 表示暂停自动抽取。四档天数是新题首次评分及“忘记”后重新学习的间隔；之后每次复习会结合这题的历史表现逐步调整，按钮会显示本题预计的下次间隔。</p>
    <div class="settings-goal-fields">
      <label class="fld">每日复习目标<input name="daily_limit" type="number" min="0" max="500" value="${reviewCfg.daily_limit}" required></label>
      ${[['again','忘记'],['hard','困难'],['good','一般'],['easy','熟悉']].map(([key,label]) => `<label class="fld">${label}后几天再复习<input name="${key}" type="number" min="1" max="365" value="${reviewCfg.intervals[key]}" required></label>`).join('')}
      <button class="btn" type="submit">保存复习设置</button>
    </div>
    <p class="sub" style="margin:10px 0 0">当前默认：每日 40 题；忘记 1 天、困难 1 天、一般 3 天、熟悉 5 天。之后系统会按每题过往表现自动拉长或缩短间隔。</p>
    <p class="sub" id="st-review-settings-tip" role="status" style="margin:6px 0 0"></p>
  </form>
  <div class="workspace-panel settings-panel">
    <h3>答题区宽度</h3>
    <p class="sub" style="margin:0 0 10px">PC 端做题时内容列的宽度。屏幕较小或竖屏时会自动收窄，手机端不受影响。</p>
    <div class="seg" id="st-readw" role="radiogroup" aria-label="答题区宽度">
      ${READW_ORDER.map(w => `<button type="button" class="seg-btn ${getReadW() === w ? 'on' : ''}" data-w="${w}" role="radio" aria-checked="${getReadW() === w}">${READW_LABEL[w]}</button>`).join('')}
    </div>
  </div>
  <div class="workspace-panel settings-panel" id="st-rmouse-panel">
    <h3>右键快捷画笔</h3>
    <p class="sub" style="margin:0 0 12px">做题时不用再去点工具条：<b>右键单击</b>切到画笔，再单击一次切回鼠标；<b>右键双击</b>切到橡皮；<b>滚轮</b>调整当前工具的大小（按住 Ctrl / ⌘ 滚轮才是缩放画布）。该手势仅在鼠标设备上生效，手机端不受影响。</p>
    <div class="row" style="align-items:center;gap:12px">
      <button class="btn" id="st-rmouse">—</button>
      <span class="sub" id="st-rmouse-tip" style="margin:0"></span>
    </div>
  </div>
  </div>
  </section>
  <section class="settings-section" id="prefs-backup" aria-label="数据与备份">
    ${sectionHead('backup', '保存学习数据，或导出错题与笔记。')}
    <div class="settings-grid">
  <div class="workspace-panel settings-panel">
    <h3>云端快照</h3>
    <p class="sub" style="margin:0 0 10px">服务器每天 0 点自动为你的账号保存一份，账号下始终只保留最新这一份；也可以随时手动保存（覆盖上一份）。只有本账号能看到、下载和恢复。</p>
    <div class="row" style="gap:12px;align-items:center">
      <button class="btn ok" id="user-backup-now">立即保存到云端</button>
      <span class="sub" id="user-backup-tip" style="margin:0"></span>
    </div>
    <div id="user-backup-list" style="margin-top:12px"></div>
  </div>
  <div class="workspace-panel settings-panel">
    <h3>本地备份</h3>
    <p class="sub" style="margin:0 0 10px">导出成 JSON 文件保存。服务端数据万一出问题，或想搬到别的部署上，都靠这份文件找回。</p>
    <div class="row">
      <button class="btn ghost" id="st-bk-exp">导出到本机（.json）</button>
      <button class="btn ghost" id="st-bk-imp">从本机文件恢复</button>
      <input type="file" id="st-bk-file" accept=".json,application/json" style="display:none">
    </div>
    <p class="sub" id="st-bk-tip" style="margin:10px 0 0">恢复是「合并」：同一题以较新的记录为准，不会用旧备份盖掉更新的进度。</p>
  </div>
  <div class="workspace-panel settings-wide settings-panel">
    <h3>数据导出</h3>
    <p class="sub">将当前账号的错题与笔记导出为 Markdown。</p>
    <div class="row">
      <button class="btn ghost" id="st-exp-wb">导出错题本 (.md)</button>
      <button class="btn ghost" id="st-exp-note">导出笔记 (.md)</button>
    </div>
  </div>
  </div></section>
  ${(ME && ME.role === 'admin') ? `
  <section class="settings-section" id="prefs-admin" aria-label="管理">
  ${sectionHead('admin', '管理账号、发布公告及维护题库。')}
  <div class="settings-grid">
  <div class="workspace-panel settings-wide settings-panel">
    <h3>账号管理</h3>
    <p class="sub">可修改名称、用户名和密码。密码留空表示不修改；删除账号会同时删除该账号学习数据。管理员账号只有一个（就是当前登录账号），系统不会自动新建管理员。</p>
    <div id="admin-users">加载中…</div>
  </div>
  <div class="card" style="max-width:900px;margin-top:16px">
    <h2 style="margin-top:0">📢 管理员：发布更新公告</h2>
    <p class="sub">发布后，所有账号下次打开或刷新页面时会看到这个弹窗；点「知晓」后同一公告不再打扰，发布新公告会重新通知所有人。</p>
    <div class="grid" style="gap:10px">
      <label class="fld">标题<input id="admin-announcement-title" maxlength="120" placeholder="例如：本次更新内容"></label>
      <label class="fld">公告内容<textarea id="admin-announcement-content" rows="5" maxlength="12000" placeholder="填写更新说明或其他通知"></textarea></label>
      <div class="row" style="gap:10px">
        <button class="btn ok" id="admin-announcement-publish">发布公告</button>
        <button class="btn ghost" id="admin-announcement-preview">预览效果</button>
        <span class="sub" id="admin-announcement-count" style="margin:0 0 0 auto">0 字</span>
      </div>
    </div>
  </div>
  <div class="card" style="max-width:900px;margin-top:16px">
    <h2 style="margin-top:0">管理员：全库快照</h2>
    <p class="sub" style="margin:0 0 12px">每天 0 点自动为整个服务器数据库（所有账号、学习进度、公告）保存一份快照，存在服务端云端目录，保留最近 7 份。服务在 0 点停机也没关系，启动后会补做当天那份。需要本机副本请用「下载」。</p>
    <p class="sub" style="margin:0 0 10px">当前唯一管理员：<b id="admin-current">—</b>（程序不会自动新建管理员账号）</p>
    <div class="row" style="gap:12px;align-items:center">
      <button class="btn ok" id="admin-backup-now">立即创建快照</button>
      <span class="sub" id="admin-backup-tip" style="margin:0"></span>
    </div>
    <div id="admin-backup-list" style="margin-top:12px">加载中…</div>
  </div>
  <div class="card" style="max-width:900px;margin-top:16px" id="admin-update-card">
    <h2 style="margin-top:0">管理员：应用更新</h2>
    <p class="sub">从 GitHub 仓库 <code>BigDog2712/Shixizhi</code> 检查最新版本并直接更新：只替换程序文件与静态资源，账号库（data/）与题库（kaogong.db）不会被改动；更新完成后服务自动重启，页面会短暂断线后自动刷新。</p>
    <div class="upd-facts">
      <div><span>当前版本</span><b id="upd-cur">—</b></div>
      <div><span>最新版本</span><b id="upd-latest">—</b></div>
      <div><span>仓库提交</span><span id="upd-commit">—</span></div>
      <div><span>检查 / 同步时间</span><span id="upd-checked">—</span></div>
    </div>
    <div class="upd-form">
      <label class="fld">更新源<select id="upd-source"></select></label>
      <label class="fld" id="upd-prefix-field">自定义镜像前缀<input id="upd-prefix" placeholder="https://gh-proxy.com/"></label>
      <label class="fld">GitHub Token（可选）<input id="upd-token" type="password" autocomplete="new-password" placeholder="留空保持原值"></label>
    </div>
    <div class="row upd-actions">
      <button class="btn" id="upd-check" type="button">检查更新</button>
      <button class="btn ok" id="upd-apply" type="button" hidden>立即更新</button>
      <button class="btn danger" id="upd-force" type="button" hidden>强制覆盖</button>
      <button class="btn ghost" id="upd-rollback" type="button" hidden>回滚到上一版本</button>
    </div>
    <p class="sub" id="upd-msg"></p>
    <div class="upd-progress" id="upd-progress" hidden>
      <div class="upd-bar"><i id="upd-bar-fill"></i></div>
      <span class="sub" id="upd-progress-text"></span>
    </div>
    <pre class="upd-log" id="upd-log" hidden></pre>
    <p class="sub upd-note">更新包为仓库归档 zip，逐文件比对后只写入有差异的文件；旧文件备份在 <code>data/update/backups/</code>，校验失败会自动回滚，也可手动回滚到上一版本。接口限流时可填一个只读 GitHub Token。</p>
  </div>
  <div class="card" style="max-width:900px;margin-top:16px">
    <h2 style="margin-top:0">管理员：导入整卷试卷</h2>
    <p class="sub" style="margin:0 0 12px">上传一份试卷 JSON（含 paper 与 items），题目写入题库、卷序写入 <code>paper_items</code>，之后「模拟考试 → 整卷真题」就能直接选到这份卷。重复导入同一份卷子不会产生重复题（按题干认领已有题目）。格式见仓库根目录 <code>docs/试卷导入格式.md</code>。</p>
    <div class="row" style="gap:12px;align-items:center;flex-wrap:wrap">
      <button class="btn ok" id="admin-paper-pick">选择 JSON 文件</button>
      <input type="file" id="admin-paper-file" accept=".json,application/json" style="display:none">
      <span class="sub" id="admin-paper-tip" style="margin:0"></span>
    </div>
    <div id="admin-paper-result" style="margin-top:10px"></div>
  </div></div></section>` : ''}
  <div id="announcement-root"></div>
  <section class="settings-section" id="prefs-account" aria-label="账号与同步">
  ${sectionHead('account', '管理登录、跨设备偏好与陪伴关系。')}
  <div class="settings-grid">
  <div class="workspace-panel settings-wide settings-panel">
    <h3>当前账号</h3>
    <div class="row" style="justify-content:space-between;gap:16px;flex-wrap:wrap">
      <div>当前账号：<b id="st-user">—</b>${(ME && ME.username) ? '（用户名 ' + esc(ME.username) + '）' : ''}<br><span class="sub" style="margin:4px 0 0">${(ME && ME.anon) ? '游客模式：这是仅本设备独有的临时身份，和其它设备互不相通。要用手机和电脑同步进度，请点「升级为正式账号」设一个用户名密码，然后在另一台设备用「登录」输入同一个账号。' : '各账号的学习进度、收藏与笔记相互隔离；多台设备用同一个用户名 + 密码登录，看到的就是同一份进度（可同时在线，互不顶替）。'}</span></div>
      <div class="row">
        <button class="btn ghost" id="st-switch">切换账号</button>
        <button class="btn" id="st-pw">修改密码</button>
        <button class="btn" id="st-out">退出账号</button>
        <button class="btn ok" id="st-upgrade">升级为正式账号</button>
      </div>
    </div>
  </div>
  <div class="workspace-panel settings-panel">
    <h3>偏好同步</h3>
    <p class="sub" style="margin:0 0 12px">主题、字号、答题模式、限时、每次做题数、答题区宽度、右键手势和已做题目缓存会随正式账号同步；学习进度、错题、收藏、笔记和统计本身已保存在账号中。</p>
    <div class="row" style="justify-content:space-between;gap:16px;flex-wrap:wrap">
      <div>同步到账号：<b id="st-prefs-user">…</b><br><span class="sub" id="st-prefs-status" style="margin:4px 0 0">检查中…</span></div>
      <div class="row">
        <button class="btn" id="st-prefs-push">立即上传偏好</button>
        <button class="btn ghost" id="st-prefs-pull">从账号恢复偏好</button>
      </div>
    </div>
  </div>
  <div class="workspace-panel settings-panel">
    <h3>陪伴圈</h3>
    <p class="sub">通过用户名和链接码添加陪伴者，可互相推题、只读查看学习进度。</p>
    <div id="st-teacher-list" class="sub">加载中…</div>
    <a class="btn ghost" href="#/coach">管理陪伴关系 ${uiIcon('arrow')}</a>
  </div>
  <div class="workspace-panel settings-wide settings-danger">
    <h3>数据清理</h3>
    <p class="sub">清空会删除当前账号的做题记录。删除账号前可先导出备份。</p>
    <div class="row">
      <button class="btn danger" id="st-clear">清空做题信息</button>
      ${ME && !ME.anon && ME.role !== 'admin' ? '<button class="btn danger" id="st-del">删除当前账号</button>' : ''}
    </div>
  </div>
  </div></section>
  <footer class="settings-footer"><span>时习之 · ${BOOT.total.toLocaleString()} 道试题</span><span>${APP_VER}</span></footer>
  </div></div></div>`;
  const categoryButtons = [...app.querySelectorAll('[data-setting-target]')];
  const markCategory = id => categoryButtons.forEach(button => {
    if (button.dataset.settingTarget === id) button.setAttribute('aria-current', 'location');
    else button.removeAttribute('aria-current');
  });
  categoryButtons.forEach(button => {
    button.onclick = () => {
      const section = document.getElementById(button.dataset.settingTarget);
      markCategory(section.id);
      section.querySelector('h2').focus({ preventScroll: true });
      section.scrollIntoView({ block: 'start' });
    };
  });
  if (new URLSearchParams(routeHash.split('?')[1] || '').get('section') === 'daily-goal') {
    const dailyGoal = app.querySelector('#st-goal');
    markCategory('prefs-study');
    dailyGoal.focus({ preventScroll: true });
    dailyGoal.closest('form').scrollIntoView({ block: 'start' });
  }
  document.getElementById('st-theme').addEventListener('change', event => {
    if (event.target.name === 'settings-theme') setTheme(event.target.value);
  });
  const palettePicker = document.getElementById('st-palette');
  palettePicker.addEventListener('click', event => {
    const tab = event.target.closest('[data-palette-family]');
    if (!tab) return;
    const family = tab.dataset.paletteFamily;
    palettePicker.querySelectorAll('[data-palette-family]').forEach(button => {
      const selected = button === tab;
      button.classList.toggle('is-active', selected);
      button.setAttribute('aria-selected', String(selected));
    });
    palettePicker.querySelectorAll('[data-palette-panel]').forEach(panel => {
      panel.hidden = panel.dataset.palettePanel !== family;
    });
  });
  palettePicker.addEventListener('change', event => {
    if (event.target.name === 'interface-palette') setPalette(event.target.value);
  });
  document.getElementById('st-fonts').addEventListener('change', event => {
    if (event.target.name === 'settings-font') setFont(Number(event.target.value));
  });
  const fbtn = document.getElementById('st-focus');
  fbtn.setAttribute('aria-checked', String(isFocus()));
  fbtn.onclick = () => setFocus(!isFocus());
  const nfb = document.getElementById('st-navfit');
  nfb.setAttribute('aria-checked', String(isNavFit()));
  nfb.onclick = () => setNavFit(!isNavFit());
  if (ME && ME.role === 'admin') { initAdminSettings(); initAdminUpdate(); }
  initUserBackupSettings();
  try { renderTeacherBox(); } catch (e) { }   // 陪伴者督导：读我已绑定的陪伴者
  const goalInput = document.getElementById('st-goal');
  const goalNote = document.getElementById('st-goal-cur');
  const goalForm = document.getElementById('st-num-form');
  const goalSave = document.getElementById('st-num-save');
  API('/api/streak').then(s => {
    if (!goalInput.isConnected) return;
    if (!goalInput.value) goalInput.value = s.goal;
    goalNote.textContent = `今日已完成 ${s.today} / ${s.goal} 题`;
  }).catch(() => {
    goalNote.textContent = '暂时无法读取每日目标，可手动输入。';
  }).finally(() => { goalSave.disabled = false; });
  const reviewSettingsForm = document.getElementById('st-review-settings');
  if (reviewSettingsForm) reviewSettingsForm.onsubmit = async event => {
    event.preventDefault();
    const form = event.currentTarget, tip = document.getElementById('st-review-settings-tip');
    const daily_limit = Number(form.elements.daily_limit.value);
    const intervals = Object.fromEntries(['again','hard','good','easy'].map(key => [key, Number(form.elements[key].value)]));
    if (!Number.isInteger(daily_limit) || daily_limit < 0 || daily_limit > 500 || Object.values(intervals).some(x => !Number.isInteger(x) || x < 1 || x > 365)) {
      tip.textContent = '请检查题量（0–500）和间隔（1–365 天）。'; return;
    }
    const save = form.querySelector('button[type=submit]'); save.disabled = true; tip.textContent = '正在保存…';
    try {
      const result = await POST('/api/review/settings', { daily_limit, intervals });
      REVIEW_PREFS = result.review_settings; tip.textContent = '复习计划设置已保存。';
    } catch (error) { tip.textContent = '保存失败：' + (error.message || error); }
    finally { save.disabled = false; }
  };
  document.querySelectorAll('#st-amode .seg-btn').forEach(b => b.onclick = () => {
    setAnswerMode(b.dataset.m);
    document.querySelectorAll('#st-amode .seg-btn').forEach(x => { const on = x === b; x.classList.toggle('on', on); x.setAttribute('aria-checked', String(on)); });
    document.getElementById('st-amode-tip').textContent = ANSWER_MODE_TIP[getAnswerMode()];
  });
  document.querySelectorAll('#st-pace .seg-btn').forEach(b => b.onclick = async () => {
    const v = b.dataset.p;
    try { await POST('/api/pacing', { value: v }); } catch (e) { alert('保存失败：' + (e.message || e)); return; }
    document.querySelectorAll('#st-pace .seg-btn').forEach(x => { const on = x === b; x.classList.toggle('on', on); x.setAttribute('aria-checked', String(on)); });
    document.getElementById('st-pace-tip').textContent = PACE_TIP[v];
  });
  goalForm.onsubmit = async event => {
    event.preventDefault();
    if (goalSave.disabled) return;
    const size = Number(goalForm.querySelector('#st-size').value);
    const goal = Number(goalInput.value);
    goalSave.disabled = true;
    goalNote.textContent = '正在保存…';
    try {
      await POST('/api/goal', { value: goal });
      saveSessionSize(size);
      goalNote.textContent = `已保存 · 每组 ${size} 题 · 每日目标 ${goal} 题`;
    } catch (e) {
      goalNote.textContent = `保存失败，请重试。${e.message || ''}`;
    } finally {
      goalSave.disabled = false;
    }
  };
  document.querySelectorAll('#st-readw .seg-btn').forEach(b => b.onclick = () => {
    setReadW(b.dataset.w);
    document.querySelectorAll('#st-readw .seg-btn').forEach(x => { const on = x === b; x.classList.toggle('on', on); x.setAttribute('aria-checked', String(on)); });
  });
  const rbtn = document.getElementById('st-rmouse');
  if (rbtn) {
    syncRmouseBtn();
    rbtn.onclick = () => { setRmouse(!getRmouse()); syncRmouseBtn(); };
  }
  // 功能5：导出 / 功能6：账号管理
  document.getElementById('st-exp-wb').onclick = async () => {
    const d = await API('/api/export/wrongbook');
    if (!d.text) { alert('当前账号还没有错题'); return; }
    downloadMd(d.filename, d.text);
  };
  document.getElementById('st-exp-note').onclick = async () => {
    const d = await API('/api/export/notes');
    if (!d.text) { alert('当前账号还没有笔记'); return; }
    downloadMd(d.filename, d.text);
  };
  /* 完整备份：导出 / 恢复（换设备、误清空、换服务器都能救回来） */
  const bkExp = document.getElementById('st-bk-exp');
  if (bkExp) bkExp.onclick = async () => {
    try {
      const d = await API('/api/export/mydata');
      const c = d.counts || {};
      const blob = new Blob([JSON.stringify(d, null, 1)], { type: 'application/json' });
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = 'kaogong-backup-' + new Date().toISOString().slice(0, 10).replace(/-/g, '') + '.json';
      document.body.appendChild(a); a.click();
      setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 500);
      const tip = document.getElementById('st-bk-tip');
      if (tip) tip.textContent = `已导出：进度 ${c.srs || 0} 题 · 复习历史 ${c.reviews || 0} 条 · 笔记 ${c.notes || 0} 条 · 收藏 ${c.favorites || 0} 题`;
    } catch (e) { alert('导出失败：' + (e.message || e)); }
  };
  const bkImp = document.getElementById('st-bk-imp'), bkFile = document.getElementById('st-bk-file');
  if (bkImp && bkFile) {
    bkImp.onclick = () => bkFile.click();
    bkFile.onchange = async () => {
      const f = bkFile.files && bkFile.files[0]; if (!f) return;
      try {
        const data = JSON.parse(await f.text());
        const c = data.counts || {};
        if (!confirm(`将把备份合并到当前账号：进度 ${c.srs || 0} 题 · 复习历史 ${c.reviews || 0} 条 · 笔记 ${c.notes || 0} 条。\n同一题以较新的记录为准，不会覆盖更晚的进度。继续？`)) { bkFile.value = ''; return; }
        const r = await POST('/api/import/mydata', { data });
        const im = r.imported || {};
        const tip = document.getElementById('st-bk-tip');
        if (tip) tip.textContent = `已恢复 ${r.total || 0} 条：进度 ${im.srs || 0} 题 · 历史 ${im.reviews || 0} 条 · 笔记 ${im.notes || 0} 条`;
        toast('备份已恢复');
      } catch (e) { alert('恢复失败：' + (e.message || e)); }
      bkFile.value = '';
    };
  }
  const su = document.getElementById('st-user'); if (su) su.textContent = ME ? (ME.name || ME.username) : '未登录';
  const anon = !!(ME && ME.anon);
  if (document.getElementById('st-switch')) document.getElementById('st-switch').onclick = logoutUser;   // 切换账号 = 退出后用另一账号登录
  const pwBtn = document.getElementById('st-pw'); if (pwBtn) pwBtn.style.display = anon ? 'none' : '';
  const delBtn = document.getElementById('st-del');
  const upBtn = document.getElementById('st-upgrade'); if (upBtn) upBtn.style.display = anon ? '' : 'none';
  if (pwBtn) pwBtn.onclick = changePassword;
  document.getElementById('st-out').onclick = logoutUser;
  if (delBtn) delBtn.onclick = doDeleteUser;
  const clrBtn = document.getElementById('st-clear'); if (clrBtn) clrBtn.onclick = clearPracticeData;
  if (upBtn) upBtn.onclick = upgradeAccount;

  /* 偏好同步卡片（跟随应用账号，无额外授权） */
  const pu = document.getElementById('st-prefs-user'), ps = document.getElementById('st-prefs-status');
  const pPush = document.getElementById('st-prefs-push'), pPull = document.getElementById('st-prefs-pull');
  if (pu) pu.textContent = ME ? (ME.name || ME.username || '当前账号') : '未登录';
  if (ps) ps.textContent = ME ? '已连接：本机偏好变更会自动存到该账号' : '登录后即可跨设备同步偏好';
  if (pPush) pPush.onclick = async () => {
    pPush.disabled = true; ps.textContent = '正在上传…';
    const r = await prefsPushNow().catch(e => ({ ok: false, error: { message: String(e) } }));
    pPush.disabled = false;
    if (r && r.ok) ps.textContent = '已保存到账号 · ' + new Date().toLocaleTimeString();
    else { ps.textContent = '上传失败'; alert('上传失败：' + ((r && r.error && r.error.message) || '未知错误')); }
  };
  if (pPull) pPull.onclick = async () => {
    if (!confirm('从账号恢复会用账号里的记录覆盖本机偏好（主题、字号、答题模式、限时、题量、宽度、右键手势、已做题目缓存）。\n做题进度与每日目标不受影响。继续？')) return;
    pPull.disabled = true; ps.textContent = '正在恢复…';
    const r = await prefsPull().catch(e => ({ ok: false, error: { message: String(e) } }));
    pPull.disabled = false;
    if (!r || !r.ok) { ps.textContent = '恢复失败'; alert('恢复失败：' + ((r && r.error) || '网络异常')); return; }
    if (!r.prefs || !Object.keys(r.prefs).length) {
      ps.textContent = '账号里还没有偏好记录，已把当前设置作为初始值上传';
      prefsPushNow().catch(() => { });
      return;
    }
    applyPrefs(r.prefs);
    ps.textContent = '已从账号恢复：本机偏好已更新（做题进度未变）';
  };
}

/* 游客账号升级为正式账号：设定用户名 + 密码，解除匿名 */
function upgradeAccount() {
  const box = document.createElement('div');
  box.className = 'modal-mask';
  box.innerHTML = `<div class="modal card">
    <h2 style="margin-top:0">🛡️ 升级为正式账号</h2>
    <p class="sub" style="margin-bottom:14px">为游客身份设定用户名和密码后，即可在任何浏览器凭账号登录、继续你的学习进度（数据不变）。</p>
    <label class="fld" style="display:block;margin-bottom:8px">用户名<input id="up-user" size="20" autocomplete="username"></label>
    <label class="fld" style="display:block;margin-bottom:8px">密码（至少 6 位）<input id="up-pw" type="password" size="20" autocomplete="new-password"></label>
    <button class="btn ok" id="up-go" style="width:100%">升级并保存</button>
    <button class="btn ghost" id="up-cancel" style="width:100%;margin-top:8px">取消</button>
  </div>`;
  document.body.appendChild(box);
  const $ = id => box.querySelector('#' + id);
  const cancel = () => box.remove();
  box.querySelector('#up-cancel').onclick = cancel;
  box.onclick = e => { if (e.target === box) cancel(); };
  $('up-go').onclick = async () => {
    const username = $('up-user').value.trim();
    const password = $('up-pw').value;
    if (!username || password.length < 6) { alert('用户名不能为空，密码至少 6 位'); return; }
    try {
      const r = await POST('/api/auth/upgrade', { username, password });
      if (!r.ok) { alert(r.error || '升级失败'); return; }
      onLoginOk(r); box.remove(); location.reload();
    } catch (e) { alert('操作失败：' + e); }
  };
  $('up-user').focus();
}

/* ---------- 主题 / 字号 / 专注 ---------- */
const THEME_ORDER = ['dark', 'light', 'auto'];
/* 8 个色系 × 3 档墨色（清 / 雅 / 浓）= 24 种配色。
   只染「墨色」（--brand 及其衍生：选中、热力图、侧栏、封面），纸面 / 墨字 / 边框保持中性稳定。
   默认「松墨」即绿色系第 2 档；旧版 9 档（red-4…red-9 等）按 ceil(n/3) 就近迁移。
   增删条目时同步改 style.css 的「墨色色谱」与 index.html 的迁移脚本。 */
const PALETTE_FAMILIES = [
  ['红', [['red-1', '胭脂'], ['red-2', '朱砂'], ['red-3', '绛红']]],
  ['橙', [['orange-1', '杏橙'], ['orange-2', '琥珀'], ['orange-3', '赭石']]],
  ['黄', [['yellow-1', '麦黄'], ['yellow-2', '秋葵'], ['yellow-3', '姜黄']]],
  ['绿', [['green-1', '豆青'], ['green-2', '松墨'], ['green-3', '深松']]],
  ['青', [['cyan-1', '天青'], ['cyan-2', '黛青'], ['cyan-3', '深海']]],
  ['蓝', [['blue-1', '雾蓝'], ['blue-2', '靛蓝'], ['blue-3', '藏蓝']]],
  ['紫', [['purple-1', '丁香'], ['purple-2', '藤紫'], ['purple-3', '紫檀']]],
  ['灰', [['gray-1', '银灰'], ['gray-2', '石板'], ['gray-3', '墨黑']]],
];
const COLOR_PALETTES = PALETTE_FAMILIES.flatMap(([, items]) => items);
const PALETTE_IDS = new Set(COLOR_PALETTES.map(([id]) => id));
/* 旧版 12 色 / 9 档迁移到 3 档，避免升级后配色被重置 */
const PALETTE_LEGACY = {
  pine: 'green-2', ocean: 'blue-2', iris: 'purple-1', rose: 'red-1', amber: 'orange-1',
  slate: 'gray-2', glacier: 'cyan-1', indigo: 'blue-2', terracotta: 'red-2',
  olive: 'green-2', oat: 'yellow-1', mulberry: 'purple-1',
};
for (const family of ['red', 'orange', 'yellow', 'green', 'cyan', 'blue', 'purple', 'gray']) {
  for (let n = 4; n <= 9; n++) PALETTE_LEGACY[`${family}-${n}`] = `${family}-${Math.ceil(n / 3)}`;
}
function getPalette() {
  let id = document.documentElement.dataset.palette || '';
  if (!PALETTE_IDS.has(id)) id = PALETTE_LEGACY[id] || 'green-2';
  return PALETTE_IDS.has(id) ? id : 'green-2';
}
function getPalette() {
  let id = document.documentElement.dataset.palette || '';
  if (!PALETTE_IDS.has(id)) id = PALETTE_LEGACY[id] || 'green-2';
  return PALETTE_IDS.has(id) ? id : 'green-2';
}
function setPalette(id) {
  id = PALETTE_LEGACY[id] || id;
  if (!PALETTE_IDS.has(id)) return;
  document.documentElement.dataset.palette = id;
  try { localStorage.setItem('kg_palette', id); } catch (e) { }
}
function getTheme() {
  try {
    const theme = localStorage.getItem('kg_theme');
    return THEME_ORDER.includes(theme) ? theme : 'dark';
  } catch (e) { return 'dark'; }
}
function themeName(t) { return { dark: '暗色', light: '亮色', auto: '跟随系统' }[t] || t; }
function resolveReal(t) {
  if (t === 'auto') return (window.matchMedia && matchMedia('(prefers-color-scheme: light)').matches) ? 'light' : 'dark';
  return t;
}
function applyTheme(t) {
  const real = resolveReal(t);
  document.documentElement.setAttribute('data-theme', real);
  const selected = document.querySelector(`#st-theme input[value="${t}"]`);
  if (selected) selected.checked = true;
  const b = document.getElementById('theme-toggle');
  if (b) {
    b.innerHTML = uiIcon(real === 'light' ? 'moon' : 'sun');
    b.title = '主题：' + themeName(t) + '（点击切换）';
    b.setAttribute('aria-label', b.title);
  }
}
function setTheme(theme) {
  if (!THEME_ORDER.includes(theme)) return;
  try { localStorage.setItem('kg_theme', theme); } catch (e) { }
  applyTheme(theme);
  cloudSchedule();
}
function toggleTheme() {
  const index = THEME_ORDER.indexOf(getTheme());
  setTheme(THEME_ORDER[(index + 1) % THEME_ORDER.length]);
}
function getFont() { try { return +(localStorage.getItem('kg_fontscale')) || 15; } catch (e) { return 15; } }
function setFont(px) {
  try { localStorage.setItem('kg_fontscale', px); } catch (e) { }
  document.documentElement.style.fontSize = px + 'px';
  document.querySelectorAll('#st-fonts input').forEach(input => { input.checked = Number(input.value) === px; });
  cloudSchedule();
}
function isFocus() { return document.documentElement.getAttribute('data-focus') === '1'; }
/* 左侧功能栏收起/展开（桌面端）：状态存 localStorage，并随偏好同步到账号 */
function isNavFit() { return document.documentElement.getAttribute('data-navfit') === '1'; }
function setNavFit(on) {
  if (on) document.documentElement.setAttribute('data-navfit', '1');
  else document.documentElement.removeAttribute('data-navfit');
  try { localStorage.setItem('kg_navfit', on ? '1' : '0'); } catch (e) { }
  document.getElementById('st-navfit')?.setAttribute('aria-checked', String(on));
  cloudSchedule();
}
function toggleNavFit() { if (window.innerWidth <= 820) return; setNavFit(!isNavFit()); }   // 窄屏侧栏本就是顶部横条，不收
function setFocus(on) {
  if (on) document.documentElement.setAttribute('data-focus', '1'); else document.documentElement.removeAttribute('data-focus');
  try { localStorage.setItem('kg_focus', on ? '1' : '0'); } catch (e) { }
  document.getElementById('st-focus')?.setAttribute('aria-checked', String(on));
  cloudSchedule();
}

/* ---------- 陪伴者模式（只读督导） ----------
   陪伴者已融合为普通账号的功能：任何账号都能在「陪伴者」模块里互加（用户名 + 链接码）。
   role=teacher 仅作旧数据兼容，不再限制任何路由或写操作。 */

const ROUTE_GROUP_RULES = [
  [/^#\/(?:learn|study|review|exam|materials|stats|today)(?:$|[/?])/, '#/learn'],
  [/^#\/(?:bank|browse|kadian|doubts|wrongbook|favorites|detail)(?:$|[/?])/, '#/bank'],
  [/^#\/coach(?:$|[/?])/, '#/coach'],
  [/^#\/settings(?:$|[/?])/, '#/settings'],
];
function navHrefFor(hash) {
  if (VIEWAS && (hash.startsWith('#/coach') || hash === '#/stats')) return '#/';
  return ROUTE_GROUP_RULES.find(([pattern]) => pattern.test(hash))?.[1] || '#/';
}
const UI_ICON_PATHS = {
  home: '<rect x="3.5" y="3.5" width="7" height="7" rx="1.2"/><rect x="13.5" y="3.5" width="7" height="7" rx="1.2"/><rect x="3.5" y="13.5" width="7" height="7" rx="1.2"/><rect x="13.5" y="13.5" width="7" height="7" rx="1.2"/>',
  study: '<path d="m4 20 1.3-5 10-10a2.6 2.6 0 0 1 3.7 3.7l-10 10L4 20Zm9.5-13.2 3.7 3.7"/>',
  review: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
  exam: '<rect x="5" y="3.5" width="14" height="17" rx="2"/><path d="M8.5 8h7m-7 4h7m-7 4h4"/>',
  materials: '<path d="m3 8 9-4.5L21 8l-9 4.5L3 8Zm0 4.3 9 4.5 9-4.5M3 16.6l9 4.5 9-4.5"/>',
  bank: '<path d="M12 6.8C9 4.5 6.2 4 3 4.5v13c3.2-.5 6.2 0 9 2.3 2.8-2.3 5.8-2.8 9-2.3v-13c-3.2-.5-6 0-9 2.3v13"/>',
  lock: '<rect x="4.5" y="10" width="15" height="10.5" rx="2"/><path d="M8 10V7.4a4 4 0 0 1 8 0V10"/>',
  unlock: '<rect x="4.5" y="10" width="15" height="10.5" rx="2"/><path d="M8 10V7.4a4 4 0 0 1 7.7-1.4"/>',
  browse: '<circle cx="10.5" cy="10.5" r="6"/><path d="m15 15 5 5"/>',
  kadian: '<circle cx="12" cy="12" r="8.5"/><path d="m16 8-2.5 5.5L8 16l2.5-5.5L16 8Z"/>',
  doubts: '<circle cx="12" cy="12" r="8.5"/><path d="M9.5 9a2.6 2.6 0 1 1 3.7 2.3l-1.2 1V14m0 2.5h.01"/>',
  wrongbook: '<path d="M5 19V5.5A2.5 2.5 0 0 1 7.5 3H19v18H7a2 2 0 0 1 0-4h12m-9-9 4 4m0-4-4 4"/>',
  favorites: '<path d="m12 3.6 2.7 5.5 6 .9-4.3 4.2 1 6-5.4-2.8-5.4 2.8 1-6L3.3 10l6-.9z"/>',
  coach: '<circle cx="9" cy="8" r="3"/><path d="M3.5 20v-1.5a5.5 5.5 0 0 1 11 0V20m1.6-14.7a3 3 0 0 1 0 5.4m1.1 3a5 5 0 0 1 3.3 4.8V20"/>',
  stats: '<path d="M4 4v16h16M8 15v-3m4 3V7m4 8V9m4 6V5"/>',
  settings: '<path d="M4 6h16M4 12h16M4 18h16M10 3.5v5m6 1v5m-8 1v5"/>',
  arrow: '<path d="M4.5 12H19m-6-6 6 6-6 6"/>',
  play: '<path d="m8 5 11 7-11 7V5Z"/>',
  moon: '<path d="M20 15.5A8 8 0 0 1 8.5 4 8.5 8.5 0 1 0 20 15.5Z"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5"/>',
};
function uiIcon(name) {
  return `<svg class="ui-icon" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${UI_ICON_PATHS[name] || ''}</svg>`;
}
function navIcon(href) { return uiIcon(href.slice(2) || 'home'); }

const PRIMARY_NAV = [
  ['#/', '总览', 'home'], ['#/learn', '学习', 'study'], ['#/bank', '题库', 'bank'],
  ['#/coach', '陪伴圈', 'coach'], ['#/settings', '设置', 'settings'],
];
const BANK_HUB_GROUPS = [
  ['查找试题', [
    ['#/browse', '真题浏览', '按试卷、年份或关键词查题'],
    ['#/kadian', '考点导航', '按知识点查找题目'],
  ]],
  ['个人题目', [
    ['#/doubts', '疑点复核', '查看待核对的题目与解析'],
    ['#/wrongbook', '错题本', '回看错题和作答记录'],
    ['#/favorites', '我的收藏', '回看已收藏的题目'],
  ]],
  ['模拟考试习题', [
    ['#/papers', '整卷真题', '按试卷拆分，整卷作答'],
  ]],
];
function hubCount(value) {
  return (Number(value) || 0).toLocaleString('zh-CN');
}

function hubPanel(id, title, action, body, extra = '') {
  return `<section class="workspace-panel hub-panel ${extra}" aria-labelledby="${id}-title">
    <div class="workspace-panel-head"><h2 id="${id}-title">${title}</h2>${action}</div>${body}
  </section>`;
}

function hubLink(href, label) {
  return `<a class="work-text-link" href="${href}">${label} ${uiIcon('arrow')}</a>`;
}

function hubLoad(panel, request, render, after) {
  async function load() {
    panel.setAttribute('aria-busy', 'true');
    panel.innerHTML = '<p class="hub-data-message">加载中…</p>';
    try {
      const data = await request();
      if (panel.isConnected) {
        panel.innerHTML = render(data);
        if (after) after(panel, data);
      }
    } catch (e) {
      if (!panel.isConnected) return;
      panel.innerHTML = '<p class="hub-data-message">暂时无法读取数据。 <button type="button" class="work-text-link">重试</button></p>';
      panel.querySelector('button').onclick = load;
    } finally {
      if (panel.isConnected) panel.setAttribute('aria-busy', 'false');
    }
  }
  load();
}

function learnHubHtml() {
  const saved = loadSession();
  const resume = saved ? `<button type="button" class="hub-resume">
    <span class="work-icon">${uiIcon('play')}</span><span><strong>继续${esc(MODE_LABEL[saved.mode] || '练习')}</strong>
    <small>第 ${saved.idx + 1} / ${sessionCount(saved)} 题</small></span>${uiIcon('arrow')}
  </button>` : '';
  return `<div class="hub-feature-grid">
    ${hubPanel('hub-goal', '今日进度', hubLink('#/settings?section=daily-goal', '设置目标'), '<div id="hub-goal-data" class="hub-data" aria-live="polite"></div>', 'hub-goal-panel')}
    ${hubPanel('hub-start', '开始学习', '', `${resume}<div class="hub-start-actions">
      <a class="btn hub-start-new" href="#/study?mode=new">${uiIcon('study')}练习新题</a>
      <a class="btn ghost hub-start-review" href="#/review">${uiIcon('review')}到期复习<span class="nav-due" hidden></span></a>
      <a class="btn ghost" href="#/exam">${uiIcon('exam')}模拟考试</a>
      <a class="btn ghost" href="#/materials">${uiIcon('materials')}材料练习</a>
    </div>`, 'hub-start-panel')}
  </div>
  <section class="folio-stats" id="learning-stats" aria-label="按天查看首次正确率"><div class="folio-stats-body" aria-live="polite"></div></section>
  ${hubPanel('hub-recent', '今日练习记录', hubLink('#/today?from=learn', '查看回溯'), '<div id="hub-recent-data" class="hub-data" aria-live="polite"></div>')}
  ${hubPanel('hub-module-data', '模块正确率', '', '<div id="hub-module-data-body" class="hub-data" aria-live="polite"></div>')}`;
}

function learnModulesHtml({ stats, acc }) {
  const learned = new Map((stats.by_module || []).map(x => [x.m, x.learned]));
  const today = new Map(((acc && acc.today && acc.today.by_module) || []).map(x => [x.k, x]));
  const history = new Map(((acc && acc.history && acc.history.by_module) || []).map(x => [x.k, x]));
  return `<div class="hub-module-grid">${(BOOT.modules || []).map(({ module, n }) => {
    const t = today.get(module);
    const h = history.get(module);
    const pct = t && t.n ? Math.round(t.acc) : null;
    const hist = h && h.n ? Math.round(h.acc) + '%' : '—';
    return `<a class="hub-module-card" href="#/study?mode=new&module=${encodeURIComponent(module)}" aria-label="练习${esc(module)}新题，今日正确率 ${pct == null ? '暂无' : pct + '%'}">
      <span class="hub-module-name">${esc(module)}</span>
      <strong>${pct == null ? '—' : pct + '<small>%</small>'}</strong>
      <small>今日 ${t && t.n ? t.n + ' 题' : '未作答'} · 历史 ${hist}</small>
      <small>已学 ${(learned.get(module) || 0).toLocaleString()} / ${(n || 0).toLocaleString()}</small>
      <i aria-hidden="true"><b style="width:${pct == null ? 0 : pct}%"></b></i>
    </a>`;
  }).join('')}</div>`;
}

function learnGoalHtml({ stats, streak }) {
  // 与总览一致：今日目标按新题计，复习量单独看复习目标
  const done = Math.max(0, Number(stats.new_today ?? stats.studied_today) || 0);
  const goal = streak?.goal || 0;
  const due = stats.due_review || 0;
  const percent = goal ? Math.min(100, done / goal * 100) : 0;
  syncDueNav(due);
  return `<div class="hub-goal-main">
    <div class="hub-goal-ring" style="--hub-progress:${percent}%" aria-hidden="true"><span>${goal ? Math.floor(percent) + '%' : '—'}</span></div>
    <div><p class="hub-figure"><strong>${hubCount(done)}</strong><span>${goal ? '/ ' + hubCount(goal) + ' 题' : '题'}</span></p>
    <p class="hub-muted">${goal ? (done >= goal ? '已完成今日目标' : `距目标还差 ${hubCount(goal - done)} 题`) : '今日已完成'}</p></div>
  </div>
  <dl class="hub-goal-details">
    <div><dt>今日学习时长</dt><dd>${durHtml(stats.today_ms)}</dd></div>
    <div><dt>待复习</dt><dd>${hubCount(due)}<small> 题</small></dd></div>
    ${streak ? `<div><dt>连续练习</dt><dd>${hubCount(streak.current)}<small> 天</small></dd></div>` : ''}
  </dl>`;
}

function learnRecentHtml(data) {
  const groups = (data.groups || []).slice(0, 3);
  if (!groups.length) return `<div class="hub-blank">${uiIcon('study')}<p>今天还没有练习记录</p><a class="work-text-link" href="#/study?mode=new">开始第一组 ${uiIcon('arrow')}</a></div>`;
  return `<ul class="hub-detail-list">${groups.map(group => {
    const title = esc(group.title || RV_MODE[group.mode] || '练习');
    const status = group.state === 'done' ? '已完成' : group.state === 'aborted' ? '已放弃' : '未完成';
    const link = '#/today?' + buildQ({ date: data.date, gid: group.gid, from: 'learn' });
    return `<li><a href="${esc(link)}"><span class="work-icon">${uiIcon(group.mode === 'exam' ? 'exam' : group.mode === 'review' ? 'review' : 'study')}</span>
      <span><strong>${title}</strong><small>${group.scope ? esc(group.scope) + ' · ' : ''}${hubCount(group.answered)} / ${hubCount(group.n)} 题 · ${status}</small></span>${uiIcon('arrow')}</a></li>`;
  }).join('')}</ul>`;
}

const EXAM_TYPE_LABEL = { guokao: '国考', shengkao: '省考' };

function paperVariant(name) {
  const text = String(name || '');
  if (/副省级/.test(text)) return '副省级';
  if (/地市级|地市/.test(text)) return '地市级';
  if (/行政执法/.test(text)) return '行政执法';
  if (/联考/.test(text)) return '联考';
  if (/省考|省级/.test(text)) return '省考';
  return '';
}

/* 每套试卷的已学习 / 未学习题数：服务端按 srs_live 口径算好 learned，
   未学习 = 可学题数（items，缺省回退 total）− 已学习。旧接口没有 learned 时返回空串，不误报成 0。 */
function paperStudyCounts(p) {
  const total = Math.max(0, Math.trunc(Number(p.items) || Number(p.total) || 0));
  const learned = Math.min(total, Math.max(0, Math.trunc(Number(p.learned) || 0)));
  const unlearned = p.unlearned == null
    ? Math.max(0, total - learned)
    : Math.min(total - learned, Math.max(0, Math.trunc(Number(p.unlearned) || 0)));
  return { total, learned, unlearned: Math.max(0, unlearned) };
}
function paperStudyHtml(p, cls = 'paper-study-line') {
  if (p.learned == null) return '';
  const c = paperStudyCounts(p);
  return `<small class="${cls}">已学习 <b>${hubCount(c.learned)}</b> 题 · 未学习 <b>${hubCount(c.unlearned)}</b> 题</small>`;
}

/* 「全部题库」：只列年份，不在这里铺试卷——点某一年到试卷页按年筛选。
   一年一行（19 套 · 1,440 题 · 3 套可整卷），要具体卷名去「模拟考试习题」。
   试卷锁定入口已挪到「模拟考试习题」的完整试卷卡片上（viewPapers）。 */
function bankYearHtml(data) {
  const rows = data.rows || [];
  const filter = data.filter || 'all';
  const tools = `<div class="bank-paper-tools">
    <div class="seg bank-paper-filter" role="group" aria-label="试卷完整度">
      <button type="button" class="seg-btn ${filter === 'complete' ? 'on' : ''}" data-filter="complete">完整试卷</button>
      <button type="button" class="seg-btn ${filter === 'incomplete' ? 'on' : ''}" data-filter="incomplete">不完整试卷</button>
      <button type="button" class="seg-btn ${filter === 'all' ? 'on' : ''}" data-filter="all">全部试卷</button>
    </div>
  </div>`;
  if (!rows.length) return `${tools}<p class="hub-data-message">题库里还没有登记试卷。</p>`;
  const byYear = new Map();
  rows.forEach(p => {
    const year = String(p.year || '').trim() || '更早';
    if (!byYear.has(year)) byYear.set(year, []);
    byYear.get(year).push(p);
  });
  const years = [...byYear.keys()].sort((a, b) => String(b).localeCompare(String(a)));
  const opened = data.open || [];
  return `${tools}<ul class="bank-year-list">${years.map(year => {
    const list = byYear.get(year).filter(p => filter === 'all' || (filter === 'complete' ? p.complete : !p.complete));
    if (!list.length) return '';
    const total = list.reduce((n, p) => n + (Number(p.items) || Number(p.total) || 0), 0);
    const ready = list.filter(p => p.complete).length;
    const withProgress = list.filter(p => p.learned != null);
    const studied = withProgress.reduce((n, p) => n + paperStudyCounts(p).learned, 0);
    const unstudied = withProgress.reduce((n, p) => n + paperStudyCounts(p).unlearned, 0);
    const progress = withProgress.length ? ` · 已学习 ${hubCount(studied)} 题 · 未学习 ${hubCount(unstudied)} 题` : '';
    return `<li><details class="bank-year-details" data-year="${esc(year)}"${opened.includes(year) ? ' open' : ''}><summary class="bank-year-row">
      <span class="bank-year-title">${esc(year)}${year === '更早' ? '' : ' 年'}</span>
      <small>${list.length} 套 · ${hubCount(total)} 题${ready ? ` · ${ready} 套完整` : ''}${progress}</small>
      ${uiIcon('arrow')}
    </summary><div class="bank-year-papers">${list.map(p => `<article class="bank-paper-row">
      <span><strong>${esc(p.name)}</strong><small>${p.complete ? `完整试卷 · ${p.total} 题` : `不完整 · ${p.items || 0}/${p.total || 0} 题`} · ${p.minutes} 分钟${p.locked ? ' · 已锁定日常练习' : ''}</small>${paperStudyHtml(p, 'bank-paper-study')}</span>
      <span class="bank-paper-actions">
        ${p.complete ? `<button type="button" class="btn sm ok" data-paper="${esc(p.id)}" data-type="${esc(p.exam_type)}">整卷作答</button>` : ''}
      </span>
    </article>`).join('')}</div></details></li>`;
  }).filter(Boolean).join('')}</ul>`;
}
function bindPaperYearFilter(panel, data) {
  // 重绘前记住展开了哪些年份：切筛选后列表不该整片收起
  const openYears = () => [...panel.querySelectorAll('.bank-year-details[open]')].map(d => d.dataset.year).filter(Boolean);
  const rerender = (extra = {}) => {
    const next = { ...data, open: openYears(), ...extra };
    panel.innerHTML = bankYearHtml(next);
    bindPaperYearFilter(panel, next);
  };
  panel.querySelectorAll('[data-filter]').forEach(btn => btn.onclick = () => rerender({ filter: btn.dataset.filter }));
  panel.querySelectorAll('[data-paper]').forEach(btn => btn.onclick = () => {
    const paper = (data.rows || []).find(row => String(row.id) === btn.dataset.paper);
    if (paper) startSession({ mode: 'exam', examType: paper.exam_type, paper: paper.id, answerMode: 'deferred', title: paper.name });
  });
}

/* 「个性化题库」：自己建的按题库作答；共享题集单独一组，可练不可删。 */
function myBanksHtml(data) {
  const all = data.banks || [];
  const mine = all.filter(b => b.mine);
  const shared = all.filter(b => !b.mine);
  const row = b => `<li class="bank-row">
      <a class="bank-row-main" href="#/browse?bank=${encodeURIComponent(b.id)}">
        <span class="work-icon">${uiIcon('bank')}</span>
        <span class="bank-row-text"><strong>${esc(b.name)}</strong>
          <small>${hubCount(b.total)} 题${b.ignored ? ` · 已移出新题 ${hubCount(b.ignored)}` : ''}${b.off ? ' · 整库已关闭' : ''}</small>
          ${b.intro ? `<small class="bank-row-intro">${esc(b.intro)}</small>` : ''}</span>
      </a>
      <span class="bank-row-actions">
        <a class="btn sm" href="#/study?mode=new&bank=${encodeURIComponent(b.id)}">练本库</a>
        <a class="btn sm ghost" href="#/bank/manage?id=${encodeURIComponent(b.id)}">管理</a>
        ${b.mine ? `<button type="button" class="btn sm ghost danger" data-bank-drop="${esc(b.id)}" data-bank-name="${esc(b.name)}">删除</button>` : ''}
      </span>
    </li>`;
  const empty = `<div class="bank-empty"><p>还没有自己的题库。点右上角「新建题库」，把一套试卷收进来就能按库练习。</p></div>`;
  return `${mine.length ? `<div class="bank-group"><p class="bank-group-head">我的题库<small>${mine.length} 个</small></p>
      <ul class="bank-list">${mine.map(row).join('')}</ul></div>` : empty}
    ${shared.length ? `<div class="bank-group"><p class="bank-group-head">共享题集<small>${shared.length} 个</small></p>
      <ul class="bank-list">${shared.map(row).join('')}</ul></div>` : ''}`;
}

function bankOverviewHtml(data) {
  const banks = data.banks || [];
  const mine = banks.filter(b => b.mine).length;
  return `<dl class="hub-bank-totals">
    <div><dt>总题量</dt><dd>${hubCount(data.total)}<small> 题</small></dd></div>
    <div><dt>题集</dt><dd>${hubCount(banks.length)}<small> 个</small></dd></div>
    <div><dt>已移出新题</dt><dd>${hubCount(data.ignored_total)}<small> 题</small></dd></div>
  </dl>
  <div class="bank-overview-actions">
    <span class="hub-muted">${mine ? `其中 ${mine} 个是你的个性化题库` : '还没有个性化题库'}</span>
    <a class="work-text-link" href="#/bank/manage?view=ignored">查看已忽略题目 ${uiIcon('arrow')}</a>
  </div>`;
}

function paperBriefHtml(data) {
  const rows = (data.rows || []).filter(x => x.complete).slice(0, 8);
  if (!rows.length) return '<p class="hub-data-message">暂无完整试卷。</p>';
  return `<ul class="bank-paper-brief">${rows.map(p => `<li>
    <a href="#/papers"><span><strong>${esc(p.name)}</strong><small>${esc(p.year)} · ${p.total} 题 · ${p.minutes} 分钟</small></span>${uiIcon('arrow')}</a>
  </li>`).join('')}</ul>
  <p class="hub-muted" style="margin:8px 0 0">完整试卷共 ${(data.rows || []).filter(x => x.complete).length} 套，按年份分组查看。</p>`;
}

function bankHubHtml() {
  const modules = BOOT.modules || [];
  const max = Math.max(1, ...modules.map(({ n }) => Number(n) || 0));
  const search = `<p class="hub-figure"><strong>${hubCount(BOOT.total)}</strong><span>道行测试题</span></p>
    <form class="hub-search-form" role="search">
      <input type="search" name="q" aria-label="题干关键词" placeholder="输入题干关键词" maxlength="120" required>
      <button class="btn" type="submit">${uiIcon('browse')}搜索</button>
    </form>`;
  const distribution = modules.length ? `<ul class="hub-distribution">${modules.map(({ module, n }) => `
    <li><a href="#/browse?module=${encodeURIComponent(module)}"><span>${esc(module)}</span>
      <i aria-hidden="true"><b style="--hub-bar:${(Number(n) || 0) / max * 100}%"></b></i>
      <strong>${hubCount(n)}</strong>${uiIcon('arrow')}</a></li>`).join('')}</ul>` : '<p class="hub-data-message">暂无模块数据</p>';
  return `<div class="hub-feature-grid">
    ${hubPanel('hub-search', '搜索题干', hubLink('#/browse', '高级筛选'), search, 'hub-search-panel')}
    ${hubPanel('hub-bank-summary', '题库概况', '', '<div id="hub-bank-overview" class="hub-data" aria-live="polite">加载中…</div>')}
  </div>
  ${hubPanel('hub-all-banks', '全部题库', '',
    '<p class="hub-muted bank-panel-note">按年份分组，展开年份即可看到每套试卷小字显示的已学习 / 未学习题数；可筛选完整、不完整或全部试卷。锁定的试卷不进入日常新题，仍可整卷作答。</p><div id="hub-year-data" class="hub-data" aria-live="polite">加载中…</div>')}
  ${hubPanel('hub-my-banks', '个性化题库',
    '<button type="button" class="btn sm" data-bank-new>新建题库</button>',
    '<p class="hub-muted bank-panel-note">把一套试卷收进来，或粘贴题号清单自建；建好后可在「练习新题」里只练这个题库。</p><div id="hub-my-bank-data" class="hub-data" aria-live="polite">加载中…</div>')}
  ${hubPanel('hub-distribution', '按模块找题', '', distribution)}`;
}

function viewSectionHub(group, { openStats = false } = {}) {
  const isLearn = group === 'learn';
  const bankGroups = isLearn ? '' : `<div class="workspace-hubs">
    ${BANK_HUB_GROUPS.map(([title, groupEntries]) => {
      const entries = VIEWAS ? groupEntries.filter(([href]) => VIEWAS_NAV_OK.includes(href)) : groupEntries;
      if (!entries.length) return '';
      return `<section class="folio-hub-group"><h2>${title}</h2>
        <ul class="hub-grid">${entries.map(([href, label, description]) => `<li><a class="hub-entry" href="${href}">
          <span class="work-icon">${navIcon(href)}</span><span><strong>${label}</strong>
          <small>${description}</small></span>
          ${uiIcon('arrow')}
        </a></li>`).join('')}</ul>
      </section>`;
    }).join('')}
  </div>`;
  app.innerHTML = `<div class="work-hub folio workspace">
    ${workspaceHead(isLearn ? '学习' : '题库', '')}
    ${isLearn ? (VIEWAS ? '' : learnHubHtml()) : bankHubHtml()}
    ${bankGroups}
  </div>`;
  syncDueNav(navDue);
  if (isLearn && !VIEWAS) {
    const stats = app.querySelector('#learning-stats');
    const statsReady = viewAccuracy(stats.querySelector('.folio-stats-body'));
    if (openStats) statsReady.then(() => { if (stats.isConnected) stats.scrollIntoView({ block: 'start' }); });
  }
  if (isLearn && !VIEWAS) {
    const resume = app.querySelector('.hub-resume');
    if (resume) resume.onclick = () => loadSession() ? resumeSession() : viewSectionHub('learn');
    hubLoad(app.querySelector('#hub-goal-data'), async () => {
      const [stats, streak] = await Promise.all([
        stSettle().then(() => API('/api/stats')),
        API('/api/streak').catch(() => null),
      ]);
      return { stats, streak };
    }, learnGoalHtml);
    hubLoad(app.querySelector('#hub-recent-data'), () => API('/api/practice/today'), learnRecentHtml);
    hubLoad(app.querySelector('#hub-module-data-body'), async () => {
      const [stats, acc] = await Promise.all([
        stSettle().then(() => API('/api/stats')),
        API('/api/accuracy/summary').catch(() => null),
      ]);
      return { stats, acc };
    }, learnModulesHtml);
  }
  if (!isLearn) {
    const form = app.querySelector('.hub-search-form');
    form.onsubmit = event => {
      event.preventDefault();
      const query = form.elements.q.value.trim();
      if (query) goBrowse({ q: query });
      else form.elements.q.focus();
    };
    const banksRequest = () => API('/api/qbanks');
    const bindMyBanks = (panel, data) => {
      // 「新建题库」按钮在面板抬头里，不在 data 容器内，所以按页面范围绑定
      app.querySelectorAll('[data-bank-new]').forEach(btn => { btn.onclick = () => openBankImport(btn); });
      panel.querySelectorAll('[data-bank-drop]').forEach(btn => {
        btn.onclick = async () => {
          if (!confirm(`删除题库「${btn.dataset.bankName}」？里面的题目仍留在全部题库里，以后还能重新收进来。`)) return;
          btn.disabled = true;
          try {
            await POST('/api/qbanks/delete', { id: btn.dataset.bankDrop });
            BOOT = await API('/api/bootstrap').catch(() => BOOT);
            viewSectionHub('bank');
          } catch (e) {
            btn.disabled = false;
            alert(e.message || '删除失败');
          }
        };
      });
    };
    hubLoad(app.querySelector('#hub-bank-overview'), banksRequest, bankOverviewHtml);
    hubLoad(app.querySelector('#hub-year-data'), () => API('/api/exam/papers'), bankYearHtml, bindPaperYearFilter);
    hubLoad(app.querySelector('#hub-my-bank-data'), banksRequest, myBanksHtml, bindMyBanks);
  }
}

async function openBankImport(trigger) {
  if (!ME || document.getElementById('bank-import-dialog')) return;
  let papers = [];
  try { papers = (await API('/api/exam/papers')).rows || []; } catch (e) { papers = []; }
  if (!trigger.isConnected || document.getElementById('bank-import-dialog')) return;
  const byYear = new Map();
  papers.forEach(p => {
    const year = String(p.year || '').trim() || '更早';
    if (!byYear.has(year)) byYear.set(year, []);
    byYear.get(year).push(p);
  });
  const options = [...byYear.entries()]
    .sort((a, b) => String(b[0]).localeCompare(String(a[0])))
    .map(([year, list]) => `<optgroup label="${esc(year)}">${list.map(p => {
      const n = Number(p.items) || Number(p.total) || 0;
      return `<option value="${esc(p.id)}">${esc(p.name)}（${n} 题）</option>`;
    }).join('')}</optgroup>`).join('');
  const dialog = document.createElement('dialog');
  dialog.id = 'bank-import-dialog';
  dialog.className = 'workspace-editor bank-import-dialog';
  dialog.setAttribute('aria-labelledby', 'bank-import-title');
  dialog.innerHTML = `<form class="workspace-editor-form">
    <header><h2 id="bank-import-title">新建题库</h2><button type="button" class="btn ghost" data-close>取消</button></header>
    <p class="sub" style="margin:0">建成后属于你的「个性化题库」，在「练习新题」里可以只练这个库；题目仍与全部题库共用，不会复制一份。</p>
    <label class="fld">从试卷生成<select name="paper"><option value="">— 选择一套试卷 —</option>${options}</select></label>
    <label class="fld">题库名称<input name="name" maxlength="40" placeholder="留空则用试卷名"></label>
    <details class="bank-import-more"><summary>或者粘贴 JSON 自己指定题目</summary>
      <label class="fld">题库文件（.json）<input type="file" accept="application/json,.json"></label>
      <label class="fld">题库 JSON<textarea name="payload" rows="8" spellcheck="false" placeholder='{"id":"my-bank","name":"我的题库","group_label":"题集","groups":[{"key":"第一套","items":[{"qid":"123456789","no":1}]}]}'></textarea></label>
      <p class="hub-muted">题目必须已经在题库里；只登记归属，不新增题目。</p>
    </details>
    <p class="sub" role="status"></p>
    <div class="row"><button class="btn ok" type="submit">创建</button><button type="button" class="btn ghost" data-close>关闭</button></div>
  </form>`;
  const form = dialog.querySelector('form');
  const status = form.querySelector('[role=status]');
  const file = form.querySelector('input[type=file]');
  const more = form.querySelector('.bank-import-more');
  file.onchange = async () => {
    const picked = file.files[0];
    if (!picked) return;
    if (picked.size > 4 * 1024 * 1024) { status.textContent = '文件超过 4MB，请拆分后再导入。'; return; }
    form.elements.payload.value = await picked.text();
    more.open = true;
    status.textContent = '已读取文件，确认内容后点创建。';
  };
  form.querySelectorAll('[data-close]').forEach(b => b.onclick = () => dialog.close());
  dialog.addEventListener('close', () => { dialog.remove(); if (trigger && trigger.isConnected) trigger.focus(); });
  form.onsubmit = async event => {
    event.preventDefault();
    const submit = form.querySelector('[type=submit]');
    const payloadText = form.elements.payload.value.trim();
    const paper = form.elements.paper.value;
    if (!payloadText && !paper) { status.textContent = '请选择一套试卷，或粘贴题库 JSON。'; return; }
    submit.disabled = true;
    status.textContent = '正在创建…';
    try {
      let res;
      if (payloadText) {
        let payload;
        try { payload = JSON.parse(payloadText); }
        catch (e) { throw new Error('JSON 格式不对，请检查括号与逗号'); }
        res = await POST('/api/qbanks/import', { bank: payload });
      } else {
        res = await POST('/api/qbanks/from-paper', { paper, name: form.elements.name.value.trim() });
      }
      const boot = await API('/api/bootstrap').catch(() => null);
      if (boot) BOOT = boot;
      dialog.close();
      toast(`题库已创建：${(res.bank && res.bank.name) || form.elements.name.value || paper}（${res.total} 题）`);
      viewSectionHub('bank');
    } catch (e) {
      status.textContent = e.message || '创建失败';
    } finally {
      submit.disabled = false;
    }
  };
  document.body.append(dialog);
  dialog.showModal();
}

async function viewBankManage() {
  const q = new URLSearchParams(location.hash.split('?')[1] || '');
  const id = q.get('id') || '';
  const onlyIgnored = q.get('view') === 'ignored';
  loading('加载题库…');
  let data;
  try { data = await API('/api/qbanks'); } catch (e) { return fatal(e); }
  const bank = id === 'builtin'
    ? { ...data.builtin, id: 'builtin', name: '全部题库', intro: '没有归入任何题集的题目', groups: [] }
    : (data.banks || []).find(x => x.id === id);
  if (id && !bank) return fatal('没有这个题库');
  const ignoredReq = API('/api/qbanks/ignored' + (id ? '?bank=' + encodeURIComponent(id) : ''));
  let ignored;
  try { ignored = await ignoredReq; } catch (e) { ignored = { rows: [] }; }
  const admin = ME && ME.role === 'admin';
  const title = bank ? bank.name : '已忽略题目';
  app.innerHTML = `<div class="folio workspace bank-manage">
    ${workspaceHead(title, bank ? '题库设置与已移出新题的题目' : '所有题库里被移出「练习新题」的题目', '#/bank', '题库')}
    ${bank ? `<section class="workspace-panel bank-manage-head">
      <div class="bank-manage-facts">
        <div><span>题量</span><strong>${hubCount(bank.total)}</strong></div>
        <div><span>已移出新题</span><strong>${hubCount(bank.ignored)}</strong></div>
        <div><span>归属</span><strong class="bank-id">${bank.mine ? '我的题库' : '共享题集'}</strong></div>
      </div>
      <div class="row bank-manage-actions">
        <a class="btn sm" href="#/browse?bank=${encodeURIComponent(bank.id)}">浏览本库</a>
        <a class="btn sm ok" href="#/study?mode=new&bank=${encodeURIComponent(bank.id)}">练本库新题</a>
        ${bank.id !== 'builtin' ? `<button type="button" class="btn sm ghost" id="bank-toggle-off">${bank.ignored >= bank.total ? '整库恢复进新题' : '整库移出新题'}</button>` : ''}
        ${bank.mine ? '<button type="button" class="btn sm ghost danger" id="bank-drop">删除题库</button>' : ''}
      </div>
    </section>
    ${(admin || bank.mine) && bank.id !== 'builtin' ? `<section class="workspace-panel">
      <div class="workspace-panel-head"><h2>题库名称与页面内容</h2><span>只影响展示，不改题目</span></div>
      <form class="bank-edit-form">
        <label class="fld">名称<input name="name" maxlength="40" required value="${esc(bank.name)}"></label>
        <label class="fld">简介<textarea name="intro" rows="3" maxlength="600" placeholder="这套题库的说明、来源或使用建议">${esc(bank.intro || '')}</textarea></label>
        <div class="row"><button class="btn ok" type="submit">保存</button><span class="sub" role="status"></span></div>
      </form>
    </section>` : ''}` : ''}
    <section class="workspace-panel">
      <div class="workspace-panel-head"><h2>已忽略题目</h2><span>${ignored.rows.length} 条 · 不进练习新题，仍可浏览与复习</span></div>
      ${ignored.rows.length ? `<ul class="bank-ignored-list">${ignored.rows.map(r => `<li>
        <div><strong>${esc(r.stem || r.qid)}</strong><small>${esc(r.module || '')}${r.category ? ' / ' + esc(r.category) : ''} · ${esc(r.bank_name || '')}</small></div>
        <button type="button" class="btn sm ghost" data-restore="${esc(r.qid)}" data-bank="${esc(r.bank_id || '')}">恢复进新题</button>
      </li>`).join('')}</ul>` : '<p class="hub-data-message">没有忽略任何题目。</p>'}
    </section>
  </div>`;
  const toggle = app.querySelector('#bank-toggle-off');
  if (toggle && bank) toggle.onclick = async () => {
    toggle.disabled = true;
    try {
      await POST('/api/qbanks/ignore', { bank: bank.id, on: bank.ignored >= bank.total ? 0 : 1 });
      toast(bank.ignored >= bank.total ? '已恢复整库进入练习新题' : '已整库移出练习新题');
      viewBankManage();
    } catch (e) { toggle.disabled = false; toast('操作失败：' + (e.message || e)); }
  };
  const edit = app.querySelector('.bank-edit-form');
  const drop = app.querySelector('#bank-drop');
  if (drop && bank) drop.onclick = async () => {
    if (!confirm(`删除题库「${bank.name}」？题目仍留在全部题库里。`)) return;
    drop.disabled = true;
    try {
      await POST('/api/qbanks/delete', { id: bank.id });
      BOOT = await API('/api/bootstrap').catch(() => BOOT);
      toast('题库已删除');
      location.hash = '#/bank';
    } catch (e) {
      drop.disabled = false;
      toast('删除失败：' + (e.message || e));
    }
  };
  if (edit) edit.onsubmit = async event => {
    event.preventDefault();
    const status = edit.querySelector('[role=status]');
    const submit = edit.querySelector('[type=submit]');
    submit.disabled = true;
    status.textContent = '保存中…';
    try {
      const res = await POST('/api/qbanks/meta', { id: bank.id, name: edit.elements.name.value, intro: edit.elements.intro.value });
      const boot = await API('/api/bootstrap');
      BOOT = boot;
      toast('题库信息已保存');
      viewBankManage();
    } catch (e) {
      status.textContent = e.message || '保存失败';
      submit.disabled = false;
    }
  };
  app.querySelectorAll('[data-restore]').forEach(btn => btn.onclick = async () => {
    btn.disabled = true;
    try {
      await POST('/api/qbanks/ignore', { bank: btn.dataset.bank, qids: [btn.dataset.restore], on: 0 });
      toast('已恢复进练习新题');
      viewBankManage();
    } catch (e) { btn.disabled = false; toast('恢复失败：' + (e.message || e)); }
  });
}

async function viewPapers() {
  loading('加载试卷…');
  let data;
  try { data = await API('/api/exam/papers'); } catch (e) { return fatal(e); }
  const admin = !!(ME && ME.role === 'admin');
  let filter = 'all';
  const yearFilter = new URLSearchParams(location.hash.split('?')[1] || '').get('year') || '';
  let rows = (data.rows || []).filter(x => x.complete);      // 这里只列完整试卷：锁定入口也只放在完整试卷上
  app.innerHTML = `<div class="folio workspace papers-page">
    ${workspaceHead('模拟考试习题', '按试卷拆分，整卷作答；题量与题库共用。', '#/bank', '题库')}
    <section class="workspace-panel paper-summary">
      <div class="paper-summary-facts">
        <div><span>完整试卷</span><strong id="paper-complete-count">${rows.length}</strong></div>
      </div>
      ${admin ? `<div class="paper-lock-tools">
        <span class="paper-lock-count" id="paper-locked-count"></span>
        <button type="button" class="btn sm ghost" id="paper-unlock-all" hidden>全部解除</button>
      </div>` : ''}
      <div class="seg" id="paper-filter" role="radiogroup" aria-label="试卷类型">
        <button type="button" class="seg-btn on" data-v="all" role="radio" aria-checked="true">全部</button>
        <button type="button" class="seg-btn" data-v="guokao" role="radio" aria-checked="false">国考</button>
        <button type="button" class="seg-btn" data-v="shengkao" role="radio" aria-checked="false">省考</button>
      </div>
      ${yearFilter ? `<a class="tag" href="#/papers">${esc(yearFilter)} 年 · 查看全部年份</a>` : ''}
    </section>
    <div id="paper-list" aria-live="polite"></div>
  </div>`;
  const list = app.querySelector('#paper-list');
  const syncSummary = () => {
    const completeEl = app.querySelector('#paper-complete-count');
    if (completeEl) completeEl.textContent = String(rows.length);
    const lockedN = rows.filter(x => x.locked).length;
    const lc = app.querySelector('#paper-locked-count');
    if (lc) lc.textContent = `已锁定 ${lockedN} 套`;
    const ua = app.querySelector('#paper-unlock-all');
    if (ua) ua.hidden = !lockedN;
  };
  const lock = async (papers, locked, trigger) => {
    if (!papers.length) { toast('没有可操作的试卷'); return; }
    if (trigger) trigger.disabled = true;
    try {
      await POST('/api/admin/paper/lock', { papers, locked });
      toast(locked ? `已锁定 ${papers.length} 套试卷：不再进入日常练习` : `已解除 ${papers.length} 套试卷锁定`);
      try {
        const fresh = await API('/api/exam/papers');
        rows = (fresh.rows || []).filter(x => x.complete);
      } catch (e) { /* 刷新失败仍重画旧数据，用户可再点一次 */ }
      syncSummary();
      draw();
    } catch (e) {
      if (trigger) trigger.disabled = false;
      toast('操作失败：' + (e.message || e));
    }
  };
  const draw = () => {
    let picked = filter === 'all' ? rows : rows.filter(x => x.exam_type === filter);
    if (yearFilter) picked = picked.filter(x => String(x.year || '') === String(yearFilter));
    if (!picked.length) { list.innerHTML = '<div class="workspace-panel empty">没有符合条件的试卷。</div>'; return; }
    const byYear = new Map();
    picked.forEach(p => { const k = p.year || '其他'; if (!byYear.has(k)) byYear.set(k, []); byYear.get(k).push(p); });
    list.innerHTML = [...byYear.entries()].sort((a, b) => String(b[0]).localeCompare(String(a[0])))
      .map(([year, group]) => `<section class="paper-year">
        <h2>${esc(year)} 年<span>${group.length} 套</span></h2>
        <div class="paper-grid">${group.map(p => {
          const lockBtn = admin
            ? `<button type="button" class="paper-lock-btn${p.locked ? ' is-locked' : ''}" data-paper-lock="${esc(p.id)}" data-locked="${p.locked ? 1 : 0}" aria-pressed="${p.locked ? 'true' : 'false'}" title="${p.locked ? '已锁定：这套卷的题不进日常练习，点此解除' : '锁定：这套卷的题不进日常练习（仍可整卷作答）'}">${uiIcon(p.locked ? 'lock' : 'unlock')}<span class="sr-only">${p.locked ? '解除锁定' : '锁定这套试卷'}</span></button>`
            : (p.locked ? `<span class="paper-lock-mark" title="已锁定日常练习">${uiIcon('lock')}</span>` : '');
          return `<article class="paper-card${p.locked ? ' is-locked' : ''}">
            <div class="paper-card-top"><span class="tag ok">完整 ${p.total} 题</span>${p.locked ? '<span class="tag warn">已锁定日常练习</span>' : ''}<small>${p.minutes} 分钟</small></div>
            <strong>${esc(p.name)}</strong>
            <small>${esc(p.region || '')}${p.year ? ' · ' + esc(p.year) : ''} · 共 ${p.items || 0} 题</small>
            ${paperStudyHtml(p, 'paper-study-line')}
            <div class="paper-card-actions">
              <button type="button" class="btn sm ok" data-paper="${esc(p.id)}" data-type="${esc(p.exam_type)}">整卷作答</button>
              ${lockBtn}
            </div>
          </article>`;
        }).join('')}</div>
      </section>`).join('');
    list.querySelectorAll('[data-paper]').forEach(btn => btn.onclick = () => {
      const paper = rows.find(x => String(x.id) === btn.dataset.paper);
      if (!paper) return;
      startSession({ mode: 'exam', examType: btn.dataset.type, paper: paper.id,
        answerMode: 'deferred', title: paper.name });
    });
    list.querySelectorAll('[data-paper-lock]').forEach(btn => btn.onclick = () => {
      lock([btn.dataset.paperLock], btn.dataset.locked !== '1', btn);
    });
  };
  syncSummary();
  draw();
  const ua = app.querySelector('#paper-unlock-all');
  if (ua) ua.onclick = () => lock(rows.filter(x => x.locked).map(x => String(x.id)), false, ua);
  app.querySelectorAll('#paper-filter .seg-btn').forEach(btn => btn.onclick = () => {
    filter = btn.dataset.v;
    app.querySelectorAll('#paper-filter .seg-btn').forEach(x => {
      const on = x === btn; x.classList.toggle('on', on); x.setAttribute('aria-checked', String(on));
    });
    draw();
  });
}


let navDue = 0;
function syncDueNav(count) {
  navDue = Number(count) || 0;
  document.querySelectorAll('.nav-due').forEach(dot => {
    dot.hidden = true;
    dot.textContent = '';
    dot.removeAttribute('aria-label');
  });
}
function syncNavActive(hash) {
  const active = navHrefFor(hash);
  document.querySelectorAll('#nav a, #mobile-nav a').forEach(link => {
    const on = link.getAttribute('href') === active;
    link.classList.toggle('active', on);
    if (on) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  });
}

function isTeacher() { return false; }   // 陪伴者已融合为普通账号功能，不再有只读角色

function renderNav() {
  const navEl = document.getElementById('nav'); if (!navEl) return;
  const cur = (location.hash || '#/').split('?')[0];
  const visibleItems = PRIMARY_NAV.filter(([href]) => !VIEWAS || href === '#/' || href === '#/bank');
  navEl.innerHTML = visibleItems.map(([href, label, icon]) => `<a href="${href}" title="${label}">
    ${uiIcon(icon)}<span class="nav-name">${label}</span>
    ${href === '#/learn' ? '<span class="nav-due" hidden></span>' : ''}
    ${href === '#/coach' ? '<span class="nav-dot" id="nav-push-dot" style="display:none"></span>' : ''}
  </a>`).join('');
  const mobileNav = document.getElementById('mobile-nav');
  mobileNav.innerHTML = visibleItems
    .map(([href, label, icon]) => `<a href="${href}">
      <span class="mobile-nav-icon">${uiIcon(icon)}${href === '#/learn' ? '<span class="nav-due" hidden></span>' : ''}${href === '#/coach' ? '<span class="nav-dot" id="mobile-push-dot" style="display:none"></span>' : ''}</span>
      <span>${label}</span>
    </a>`).join('');
  syncNavActive(cur);
  syncDueNav(navDue);
  refreshEncDot();
  refreshPushDot();
}

function agoIso(ts) {
  if (!ts) return '—';
  const d = new Date(String(ts).replace(' ', 'T'));
  if (isNaN(d.getTime())) return '—';
  const sec = Math.floor((Date.now() - d.getTime()) / 1000);
  if (sec < 60) return '刚刚';
  if (sec < 3600) return Math.floor(sec / 60) + ' 分钟前';
  if (sec < 86400) return Math.floor(sec / 3600) + ' 小时前';
  const p = n => String(n).padStart(2, '0');
  return `${d.getMonth() + 1}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

function mmss(ms) {
  const s = Math.max(0, Math.round((ms || 0) / 1000));
  return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0');
}

function liveDot(live) {
  const on = !!(live && live.online);
  return `<span class="live-dot ${on ? 'on' : ''}"><i></i>${on ? '正在答题' : '未在答题'}</span>`;
}

/* 陪读卡片（列表里的一张）：指标分类与陪读自己的总览面板对齐 */
function tStuCard(s) {
  const lv = s.live || {};
  const line = s.online
    ? `第 ${lv.idx || '?'}/${lv.total || '?'} 题 · ${esc(lv.module || '')}${lv.paused ? ' · 已暂停' : ''}`
    : (s.last_ts ? '最近学习 ' + agoIso(s.last_ts) : '还没有答题记录');
  return `<a class="card tstu" href="#/coach/peer?uid=${encodeURIComponent(s.id)}" data-uid="${esc(s.id)}">
    <div class="tstu-top"><b>${esc(s.name || s.username || '陪读')}</b>${liveDot(lv)}</div>
    <div class="tstu-grid">
      <div><span class="sub">今日待复习</span><b style="color:var(--warn)">${s.due_review}</b></div>
      <div><span class="sub">未学新题</span><b style="color:var(--brand)">${(s.new || 0).toLocaleString()}</b></div>
      <div><span class="sub">今日已练习</span><b style="color:var(--ok)">${s.studied_today || 0}</b></div>
      <div><span class="sub">已纳入复习</span><b style="color:var(--purple)">${(s.learned || 0).toLocaleString()}</b></div>
    </div>
    <div class="tstu-grid" style="margin-top:8px">
      <div><span class="sub">错题本</span><b style="color:var(--bad)">${s.wrong || 0}</b></div>
      <div><span class="sub">我的收藏</span><b style="color:var(--purple)">${s.fav || 0}</b></div>
      <div title="今日学习时长（做题 + 看解析 + 复习）"><span class="sub">今日学习时长</span><b>${durTight(s.today_ms)}</b></div>
      <div title="累计学习时长（做题 + 看解析 + 复习）"><span class="sub">总学习时长</span><b>${durTight(s.total_ms)}</b></div>
    </div>
    <div class="tstu-live">${line}</div>
    <div class="tstu-go">进入他的视角看数据 →</div>
  </a>`;
}



/* ---------- 代看外壳：进入某人的视角后，页面顶部这一条 + 实时卡 ----------
   数据区完全复用他自己的视图（总览 / 统计 / 错题本 / 收藏 / 浏览 / 考点），
   这里只补两件他自己页面上没有的东西：只读提示条、他的实时答题状态。 */
let VAS_TIMER = null;

async function enterViewAs(uid) {
  if (!uid) { location.hash = '#/coach'; return; }
  loading('正在打开…');
  let name = '对方';
  try {
    const d = await API('/api/teacher/student?uid=' + encodeURIComponent(uid));
    const s = d.student || {};
    name = s.name || s.username || '对方';
  } catch (e) {
    fatal((e && e.message) || '打不开这位陪伴对象的视角');
    return;
  }
  setViewAs(uid, name);
  clearSession();                    // 不继承任何人的半套卷
  const before = (location.hash || '#/').split('?')[0];
  if (before === '#/') route();      // 已经在总览：hash 不会再变，手动补一次
  else location.hash = '#/';         // 交给 route() 渲染「他的总览」
}

function exitViewAs() {
  if (VAS_TIMER) { clearInterval(VAS_TIMER); VAS_TIMER = null; }
  setViewAs('', '');
  refreshSide().catch(() => { });    // 侧栏那六个数字换回我自己的，别留着对方的
  const before = (location.hash || '#/').split('?')[0];
  if (before === '#/') viewDashboard().catch(e => fatal((e && e.message) || e));
  else if (before === '#/coach') viewCoach();
  else location.hash = '#/coach';
}

function renderCoachShell() {
  const box = document.getElementById('coach-shell');
  if (!box) return;
  if (!VIEWAS) {
    box.hidden = true; box.innerHTML = ''; box.dataset.h = '';
    document.documentElement.removeAttribute('data-viewas');
    if (VAS_TIMER) { clearInterval(VAS_TIMER); VAS_TIMER = null; }
    return;
  }
  box.hidden = false;
  document.documentElement.setAttribute('data-viewas', '1');
  box.innerHTML = `
    <div class="vas-bar">
      <span class="vas-eye" aria-hidden="true">👁</span>
      <div class="vas-txt">
        <b>正在以「${esc(VIEWAS_NAME || '对方')}」的视角查看</b>
        <span class="vas-sub">数字全部来自对方账号 · 只读，不能替他答题、记笔记或改设置</span>
      </div>
      <button class="btn ghost sm" id="vas-exit" type="button">退出查看</button>
    </div>
    <div class="card tlive vas-live" id="vas-live"><div class="loading">读取对方的答题状态…</div></div>`;
  const ex = document.getElementById('vas-exit');
  if (ex) ex.onclick = exitViewAs;
  const live = document.getElementById('vas-live');
  if (live) live.addEventListener('click', ev => {
    const t = ev.target.closest('[data-open]');
    if (!t) return;
    const sel = window.getSelection();
    if (sel && !sel.isCollapsed && String(sel).trim()) return;   // 正在选字，不算点击
    tQPop(t.getAttribute('data-uid'), {
      id: t.getAttribute('data-id'), qid: t.getAttribute('data-qid'),
      choice: t.getAttribute('data-choice') || '',
    });
  });
  pollLiveAs();
}

/* 实时卡：只读服务端内存里的答题心跳，3 秒一次；内容没变不重绘（免得翻材料时被打断） */
async function pollLiveAs() {
  if (VAS_TIMER) { clearInterval(VAS_TIMER); VAS_TIMER = null; }
  if (!VIEWAS) return;
  const tick = async () => {
    if (document.hidden || !VIEWAS) return;
    try {
      const r = await API('/api/coach/live?uid=' + encodeURIComponent(VIEWAS));
      const box = document.getElementById('vas-live');
      if (!box) return;
      const name = (r.student && (r.student.name || r.student.username)) || VIEWAS_NAME;
      const html = tLiveHtml(r.live, name, VIEWAS);
      if (box.dataset.h === html) return;
      const prev = (box.querySelector('.tlive-mat-b') || {}).scrollTop || 0;
      box.innerHTML = html; box.dataset.h = html;
      const nb = box.querySelector('.tlive-mat-b');
      if (nb && prev) nb.scrollTop = prev;
    } catch (e) { /* 掉线就安静等下一轮 */ }
  };
  await tick();
  VAS_TIMER = setInterval(tick, 3000);
}

/* 陪伴者模块：普通账号的一个功能（不再是独立只读角色）
   - 我的陪伴圈：互相加的人（双向：都能看对方情况、互相推题）
   - 我的链接码：别人凭「用户名 + 链接码」加我，不用给密码
   - 推题收件箱：谁给我推了什么题 */
async function viewCoach() {
  loading();
  const [peersD, inD, outD] = await Promise.all([
    API('/api/coach/peers').catch(() => ({ peers: [], code: '' })),
    API('/api/push/list?box=in').catch(() => ({ items: [], unread: 0 })),
    API('/api/push/list?box=out').catch(() => ({ items: [] })),
  ]);
  const peers = peersD.peers || [], code = peersD.code || '';
  const inbox = inD.items || [], outbox = outD.items || [];
  const meName = (ME && (ME.name || ME.username)) || '我';

  app.innerHTML = `
  <div class="folio workspace folio-coach">
  ${workspaceHead('陪伴圈', '查看彼此的学习进度，互相推题。', '', '', `<a class="btn ghost" href="#/coach/encourage">鼓励信息 ${uiIcon('arrow')}</a>`)}
  <section class="folio-peers" aria-labelledby="folio-peers-title">
    <h2 id="folio-peers-title">我的陪伴对象 <small>${peers.length}</small></h2>
    ${peers.length ? `<div class="grid g3 tgrid">${peers.map(p => coachCard(p)).join('')}</div>`
      : '<p class="sub">还没有陪伴对象。分享自己的链接码，或用对方的用户名和链接码添加。</p>'}
  </section>
  <div class="folio-coach-forms">
  <div class="card">
    <h2>我的链接码</h2>
    <p class="sub" style="margin:0 0 10px">别人用「你的用户名 + 这个链接码」就能把你加为陪伴对象，<b>不需要密码</b>。链接码 2-8 位字母或数字，可随时改。</p>
    <div class="row" style="gap:10px;flex-wrap:wrap;align-items:flex-end">
      <label class="fld">我的用户名<input value="${esc((ME && ME.username) || '')}" readonly size="14" style="opacity:.75"></label>
      <label class="fld">链接码<input id="co-code" size="10" maxlength="8" placeholder="如 8K2M" value="${esc(code)}" autocomplete="off"></label>
      <button class="btn ok" id="co-code-save">保存链接码</button>
      ${code ? '<button class="btn ghost" id="co-code-clear">清除</button>' : ''}
    </div>
    <p class="sub" style="margin:10px 0 0">${code
      ? `把你的「用户名 + <b>${esc(code)}</b>」告诉对方即可。`
      : '还没有设置链接码，别人暂时不能加你。'}</p>
  </div>

  <div class="card">
    <h2>添加陪伴对象</h2>
    <p class="sub" style="margin:0 0 10px">填写对方的用户名和链接码。添加后，双方可以互看进度和推题。</p>
    <div class="row" style="gap:10px;flex-wrap:wrap;align-items:flex-end">
      <label class="fld">对方用户名<input id="co-u" size="16" autocomplete="off"></label>
      <label class="fld">对方的链接码<input id="co-c" size="10" maxlength="8" autocomplete="off"></label>
      <button class="btn ok" id="co-add">添加</button>
    </div>
  </div>

  </div>
  <div class="folio-coach-mail">
    <section class="workspace-panel"><h2>收到的推题 <small>${inbox.length} 条${inD.unread ? ` · ${inD.unread} 条未读` : ''}</small></h2>
      ${inbox.length ? inbox.map(x => pushRow(x, 'in')).join('') : '<p class="sub">对方推给你的题目会出现在这里。</p>'}
    </section>
    <section class="workspace-panel"><h2>我推出的题 <small>${outbox.length} 条</small></h2>
      ${outbox.length ? outbox.map(x => pushRow(x, 'out')).join('') : '<p class="sub">在题目详情点「推题」，就能把题目发给陪伴对象。</p>'}
    </section>
  </div>
  ${encHtml(enc.items)}
  <p class="sub" id="co-updated" style="margin-top:14px"></p></div>`;
  app.querySelectorAll('[data-pushback]').forEach(b => b.onclick = () => openPushDialog(+b.dataset.pushback, '', '把这道题推回去', b.dataset.to || ''));
  app.querySelectorAll('[data-pushdo]').forEach(b => b.onclick = async () => {
    const qn = +b.dataset.pushdo;
    if (!qn) return;
    try { await POST('/api/push/read', { id: +b.dataset.pid }); } catch (e) { }
    // 走与普通练习同一个答题入口：先作答，判分后才显示正确答案与解析
    startSession({ mode: 'ids', ids: [qn], size: 1, title: '陪伴者推题' });
  });

  const codeEl = document.getElementById('co-code');
  document.getElementById('co-code-save').onclick = async () => {
    const v = codeEl.value.trim();
    if (!/^[0-9A-Za-z]{2,8}$/.test(v)) { alert('链接码为 2-8 位字母或数字'); return; }
    try { await POST('/api/linkcode', { code: v }); toast('链接码已保存：' + v); viewCoach(); }
    catch (e) { alert('保存失败：' + (e.message || e)); }
  };
  const clearBtn = document.getElementById('co-code-clear');
  if (clearBtn) clearBtn.onclick = async () => {
    if (!confirm('清除后别人将不能用链接码加你，已建立的陪伴关系不受影响。确定吗？')) return;
    try { await POST('/api/linkcode', { code: '' }); viewCoach(); } catch (e) { alert('操作失败'); }
  };
  document.getElementById('co-add').onclick = async () => {
    const username = document.getElementById('co-u').value.trim();
    const cd = document.getElementById('co-c').value.trim();
    if (!username || !cd) { alert('请填写对方用户名和链接码'); return; }
    const btn = document.getElementById('co-add'); btn.disabled = true; btn.textContent = '添加中…';
    try {
      const r = await POST('/api/teacher/register', { username, code: cd });
      if (!r.ok) { alert(r.error || '添加失败'); }
      else { toast('已添加：' + ((r.peer && r.peer.name) || username)); viewCoach(); return; }
    } catch (e) { alert('添加失败：' + e.message); }
    btn.disabled = false; btn.textContent = '添加';
  };

  // 收到推题自动标已读（让角标归零）
  if (inD.unread) { POST('/api/push/read', {}).then(() => refreshPushDot()).catch(() => { }); }

  // 实时状态轮询：只更新在线圆点与进度文字
  state.tpoll = setInterval(async () => {
    if (document.hidden) return;
    if ((location.hash || '').split('?')[0] !== '#/coach') return;
    try {
      const r = await API('/api/coach/peers');
      (r.peers || []).forEach(p => {
        const card = document.querySelector(`.tstu[data-uid="${p.id}"]`); if (!card) return;
        const dot = card.querySelector('.live-dot'); const lv = p.live || {};
        if (dot) { dot.classList.toggle('on', !!p.online); dot.innerHTML = `<i></i>${p.online ? '正在答题' : '未在答题'}`; }
        const line = card.querySelector('.tstu-live');
        if (line) line.textContent = p.online
          ? `第 ${lv.idx || '?'}/${lv.total || '?'} 题 · ${lv.module || ''}${lv.paused ? ' · 已暂停' : ''}`
          : (p.last_ts ? '最近学习 ' + agoIso(p.last_ts) : '还没有答题记录');
      });
      const up = document.getElementById('co-updated');
      if (up) up.textContent = '实时状态更新于 ' + new Date().toLocaleTimeString();
    } catch (e) { }
  }, 5000);
}

/* 陪伴圈里的一张卡：技能等同原陪读卡，额外标明「我加的 / 加我的」 */
function coachCard(p) {
  const role = p.is_mine ? '我加的陪伴对象' : '加我为陪伴者';
  const html = tStuCard(p);
  return html.replace('<div class="tstu-top">', `<div class="tstu-top"><span class="tag" style="margin-right:auto;font-size:11px">${role}</span>`);
}

/* 推题记录行 */
function pushRow(x, dir) {
  const who = esc(x.peer_name || x.peer_username || '对方');
  const stem = esc((x.stem || '').slice(0, 46));
  const t = agoIso(x.ts);
  const dot = (dir === 'in' && !x.read_ts) ? '<span class="push-new">NEW</span>' : '';
  // 收到的推题：像正常答题一样先做题、再显示答案与解析，不直接跳到带答案的详情页
  const openBtn = x.qn
    ? (dir === 'in'
        ? `<button type="button" class="btn ok" data-pushdo="${x.qn}" data-pid="${x.id}">▶ 做题</button>`
        : `<a class="btn ghost" href="#/detail?id=${x.qn}">看这题</a>`)
    : '';
  const pushBack = (dir === 'in' && x.qn) ? `<button class="btn" data-pushback="${x.qn}" data-to="${esc(x.from_uid || '')}">↩ 推回去</button>` : '';
  return `<div class="push-row" data-pid="${x.id}">
    <div class="push-main">
      <div><b>${dir === 'in' ? '来自 ' + who : '推给 ' + who}</b>${dot}
        <span class="sub"> · ${t}</span></div>
      <div class="sub push-stem">${stem || '（题目已不可用）'}</div>
      ${x.note ? `<div class="push-note">💬 ${esc(x.note)}</div>` : ''}
    </div>
    <div class="row" style="gap:8px;flex-wrap:wrap">${openBtn}${pushBack}</div>
  </div>`;
}

/* 实时答题面板：尽量直接看到整道题（题干 + 选项），看不清再点开完整习题 */
function tLiveHtml(live, name, uid) {
  const lv = live || {};
  if (!lv.online) {
    return `<div class="tstu-top"><b>${esc(name || '')} 的答题状态</b><span class="live-dot"><i></i>未在答题</span></div>
      <p class="sub" style="margin:10px 0 0">此刻没有在答题。陪读开始做题后，这里会自动出现题目与进度。</p>`;
  }
  const pct = lv.total ? Math.min(100, Math.round((lv.idx || 0) * 100 / lv.total)) : 0;
  // 原文 HTML 优先（图表/公式都在 <img> 里，纯文本会变成一堆「［图］」）
  const matHtml = (lv.material_html || '').trim();
  const mat = (lv.material || '').trim();
  const stemHtml = (lv.stem_html || '').trim();
  const choice = String(lv.choice || '').toUpperCase();
  const opts = lv.options || [];
  const hasQ = !!(lv.qid || lv.id) && !!uid;
  const openAttr = hasQ
    ? `data-open="1" data-uid="${esc(String(uid))}" data-id="${esc(String(lv.id || ''))}" data-qid="${esc(String(lv.qid || ''))}" data-choice="${esc(choice)}"`
    : '';
  const optHtml = opts.length ? `<div class="tlive-opts">${opts.map(o => {
    const k = String(o.key || '').toUpperCase();
    const on = k && k === choice;
    return `<div class="tlive-opt${on ? ' on' : ''}"><span class="k">${esc(k)}</span>
      <span class="b">${optBody(o)}</span>${on ? '<span class="tlive-pick">陪读选</span>' : ''}</div>`;
  }).join('')}</div>` : '';
  return `<div class="tstu-top"><b>${esc(name || '')} 正在答题</b><span class="live-dot on"><i></i>实时</span></div>
    <div class="tlive-row">
      <span class="tag">${esc(lv.mode || '练习')}</span>
      <span class="sub">第 <b>${lv.idx || '?'}</b> / ${lv.total || '?'} 题</span>
      <span class="sub">已答 <b>${lv.answered || 0}</b> 题</span>
      ${lv.paused ? '<span class="tag vbadge" style="background:var(--paper-2);color:var(--warn)">已暂停</span>' : ''}
      ${hasQ ? `<button class="btn sm ghost tlive-open" type="button" ${openAttr}>📖 完整习题</button>` : ''}
    </div>
    <div class="pbar" style="margin:10px 0 12px"><i style="width:${pct}%"></i></div>
    ${(matHtml || mat) ? `<div class="tlive-mat">
        <div class="tlive-mat-h">📄 材料${lv.cut ? ' · 已截断，点开看全文' : ''}<span class="m-hint">（框内可上下滑动）</span></div>
        <div class="tlive-mat-b">${matHtml || esc(mat)}</div></div>` : ''}
    <div class="tlive-q${hasQ ? ' tlive-click' : ''}" ${openAttr}>
      <span class="sub">${esc(lv.module || '')}${lv.category ? ' · ' + esc(lv.category) : ''}</span>
      <div class="tlive-stem-body">${stemHtml || esc(lv.stem || '（题目加载中）')}${lv.cut && !stemHtml ? ' …' : ''}</div>
      ${hasQ ? '<div class="tlive-q-go">点这里看完整题干与选项 →</div>' : ''}
    </div>
    ${optHtml}
    <div class="tlive-row" style="margin-top:10px">
      <span class="sub">本题用时 <b>${mmss(lv.q_ms)}</b></span>
      <span class="sub">累计用时 <b>${mmss(lv.all_ms)}</b></span>
      ${choice ? `<span class="sub">陪读已选 <b>${esc(choice)}</b></span>` : '<span class="sub">还没选答案</span>'}
    </div>`;
}

/* 点开陪读正在做/做过的题：与练习页同一套排版，完整材料 + 题干 + 选项 + 答案 + 解析 */
async function tQPop(uid, opt) {
  if (!uid || !opt || (!opt.id && !opt.qid)) return;
  const choice = String(opt.choice || '').toUpperCase();
  const old = document.getElementById('tq-mask'); if (old) old.remove();
  const mask = document.createElement('div');
  mask.id = 'tq-mask'; mask.className = 'modal-mask';
  mask.innerHTML = `<div class="modal tq-modal tq-full" role="dialog" aria-modal="true" aria-label="完整习题">
    <div class="tq-bar"><b id="tq-title">完整习题</b>
      <span class="sub" style="margin:0" id="tq-sub"></span>
      <button class="btn ghost sm" id="tq-x" type="button">关闭</button></div>
    <div class="tq-body" id="tq-body"><div class="loading">加载中…</div></div>
  </div>`;
  document.body.appendChild(mask);
  const close = () => { mask.remove(); document.removeEventListener('keydown', onEsc); };
  const onEsc = e => { if (e.key === 'Escape') close(); };
  document.addEventListener('keydown', onEsc);
  mask.addEventListener('click', e => { if (e.target === mask) close(); });
  document.getElementById('tq-x').onclick = close;
  try {
    const q = new URLSearchParams({ uid });
    if (opt.id) q.set('id', opt.id); else q.set('qid', opt.qid);
    const d = await API('/api/teacher/question?' + q.toString());
    const c = d.card || {}; const srs = d.srs || null; const hist = d.history || [];
    const ansKey = String(c.answer || '').trim().toUpperCase();
    document.getElementById('tq-title').textContent = c.kadian || '完整习题';
    document.getElementById('tq-sub').textContent = [c.module, c.category, c.region, c.year]
      .filter(Boolean).join(' · ') + (choice ? ` · 陪读已选 ${choice}` : '');
    const optHtml = (c.options || []).map(o => {
      const k = String(o.key || '').toUpperCase();
      const isAns = !!o.is_answer || (!!ansKey && k === ansKey);
      const mine = !!choice && k === choice;
      const cls = 'opt' + (isAns ? ' show-ans' : '') + (mine && !isAns ? ' sel' : '');
      const tag = (mine && isAns) ? '<span class="tq-tag ok">✔ 陪读选对了</span>'
        : isAns ? '<span class="tq-tag ok">正确答案</span>'
          : mine ? '<span class="tq-tag bad">陪读选择</span>' : '';
      return `<div class="${cls}"><span class="k">${esc(k)}</span>
        <span class="body">${optBody(o)}</span>${tag}</div>`;
    }).join('');
    document.getElementById('tq-body').innerHTML = `
      <div class="qhead">
        ${srs ? `<span class="tag ${esc(srs.status || '')}">${{ new: '未学', learning: '学习中', review: '复习中' }[srs.status] || '已学'}</span>` : '<span class="tag">未学</span>'}
        ${srs && srs.wrong ? `<span class="tag" style="color:var(--bad)">错过 ${srs.wrong} 次</span>` : ''}
        ${srs && srs.due ? `<span class="tag">下次复习 ${esc(srs.due)}</span>` : ''}
        ${c.paper ? `<span class="tag">${esc(c.paper)}</span>` : ''}
      </div>
      ${c.material ? `<details open class="material-wrap"><summary style="cursor:pointer;color:var(--brand);margin-bottom:8px">📄 给定材料<span class="m-hint">（完整原文，含图片 · 框内可滚动）</span></summary><div class="material">${c.material}</div></details>` : ''}
      <div class="stem">${c.stem || ''}</div>
      <div class="opts">${optHtml}</div>
      <div class="answer-line right">正确答案：${esc(c.answer || '')}${choice ? ` · 陪读选择：${esc(choice)}` : ''}</div>
      ${c.note ? `<div class="tq-note"><b>陪读笔记</b><div>${esc(c.note)}</div></div>` : ''}
      ${revealHtml(c)}
      ${hist.length ? `<div class="tq-hist"><b>该陪读最近作答</b>
        <div class="tq-hist-row">${hist.map(h => `<span class="tag" title="${esc(h.ts)}">${agoIso(h.ts)} · ${h.right ? '对' : '错'}${h.timeout ? ' · 超时' : ''}</span>`).join('')}</div></div>` : ''}`;
  } catch (e) {
    document.getElementById('tq-body').innerHTML = `<p class="sub" style="margin:0;color:var(--bad)">加载失败：${esc(e.message || e)}</p>`;
  }
}

/* 鼓励信息：陪伴者发，陪读主页收 */
function fileToDataUrl(file, cb) {
  const fr = new FileReader();
  fr.onerror = () => cb('');
  fr.onload = () => {
    const img = new Image();
    img.onerror = () => cb('');
    img.onload = () => {
      const max = 1100;
      let w = img.width, h = img.height;
      if (w > max) { h = Math.round(h * max / w); w = max; }
      const cv = document.createElement('canvas'); cv.width = w; cv.height = h;
      cv.getContext('2d').drawImage(img, 0, 0, w, h);
      let q = 0.82, out = cv.toDataURL('image/jpeg', q);
      while (out.length > 1500000 && q > 0.4) { q -= 0.12; out = cv.toDataURL('image/jpeg', q); }
      cb(out);
    };
    img.src = fr.result;
  };
  fr.readAsDataURL(file);
}

async function viewTeacherEncourage() {
  loading();
  const [st, mine] = await Promise.all([
    API('/api/teacher/students').catch(() => ({ students: [] })),
    API('/api/teacher/encouragements').catch(() => ({ items: [] })),
  ]);
  const list = st.students || []; const items = mine.items || [];
  app.innerHTML = `
  <div class="folio workspace">
  ${workspaceHead('鼓励信息', '寄语会显示在对方的总览，可附一张照片。', '#/coach', '陪伴圈')}
  <div class="workspace-exam-grid">
  <section class="workspace-panel">
    <h2>写寄语</h2>
    <div class="row" style="margin:10px 0 12px">
      <label class="fld">发给
        <select id="te-target">
          <option value="*">全部陪读</option>
          ${list.map(s => `<option value="${esc(s.id)}">${esc(s.name || s.username)}</option>`).join('')}
        </select>
      </label>
    </div>
    <label class="fld" style="display:block">鼓励的话（最多 300 字）
      <textarea id="te-text" rows="3" maxlength="300" placeholder="例：今天的资料分析进步很大，继续保持这个节奏！" style="width:100%"></textarea>
    </label>
    <div class="row" style="margin:12px 0;gap:10px;align-items:center">
      <input type="file" id="te-file" accept="image/*" style="display:none">
      <button class="btn ghost" id="te-pick">📷 选择照片</button>
      <button class="btn ghost" id="te-clear" style="display:none">移除照片</button>
      <span class="sub" id="te-tip" style="margin:0">可不配图</span>
    </div>
    <div id="te-prev"></div>
    <button class="btn ok" id="te-send" style="margin-top:12px">发布到陪读主页</button>
  </section>
  <section class="workspace-panel">
    <h2>已发布</h2>
    <div id="te-list">${items.length ? items.map(e => `
      <div class="enc-box" data-id="${e.id}">
        <div class="enc-item">
          ${e.has_img ? `<img class="enc-thumb" src="${withU('/api/encourage/img?id=' + e.id)}" alt="">` : ''}
          <div class="enc-body">
            <div class="sub" style="margin:0 0 4px">${esc(e.target_name || '全部陪读')} · ${agoIso(e.ts)}
              ${e.unread ? `<span class="enc-dot">${e.unread} 条新回复</span>` : ''}</div>
            <div>${esc(e.text || '（仅图片）')}</div>
          </div>
          <button class="btn ghost te-del" data-id="${e.id}">删除</button>
        </div>
        ${e.threads && e.threads.length ? `<div class="enc-threads">${e.threads.map(t => `
          <div class="enc-th" onclick="openEncThread(${e.id},{sid:'${esc(t.sid)}',onclose:viewTeacherEncourage})" title="点开继续聊">
            <span class="enc-th-n">${esc(t.name || '陪读')}</span>
            <span class="enc-th-x">${esc(t.last_text || '')}</span>
            <span class="enc-th-d">${agoIso(t.last_ts)}</span>
            ${t.unread ? `<span class="enc-dot">${t.unread}</span>` : ''}
            <span class="enc-th-go">回复 →</span>
          </div>`).join('')}</div>`
      : `<div class="enc-threads"><div class="enc-th-none">还没有陪读回复过这条寄语。</div></div>`}
      </div>`).join('') : '<p class="sub" style="margin:0">还没有发布过鼓励信息。</p>'}
    </div>
  </section></div></div>`;

  let img = '';
  const prev = document.getElementById('te-prev');
  const clearBtn = document.getElementById('te-clear');
  const tip = document.getElementById('te-tip');
  document.getElementById('te-pick').onclick = () => document.getElementById('te-file').click();
  document.getElementById('te-file').onchange = (ev) => {
    const f = ev.target.files && ev.target.files[0]; if (!f) return;
    tip.textContent = '正在压缩…';
    fileToDataUrl(f, (d) => {
      img = d || '';
      if (!img) { tip.textContent = '这张图片读不出来，换一张试试'; return; }
      tip.textContent = '已选 1 张照片（' + Math.round(img.length / 1024) + ' KB）';
      prev.innerHTML = `<img class="enc-prev-img" src="${img}" alt="预览">`;
      clearBtn.style.display = 'inline-flex';
    });
  };
  clearBtn.onclick = () => {
    img = ''; prev.innerHTML = ''; clearBtn.style.display = 'none'; tip.textContent = '可不配图';
    document.getElementById('te-file').value = '';
  };
  document.getElementById('te-send').onclick = async () => {
    const text = document.getElementById('te-text').value.trim();
    if (!text && !img) { alert('写点文字或选一张照片吧'); return; }
    const btn = document.getElementById('te-send');
    btn.disabled = true; btn.textContent = '发布中…';
    try {
      const r = await POST('/api/teacher/encourage', { text, image: img, student_uid: document.getElementById('te-target').value });
      if (!r.ok) { alert(r.error || '发布失败'); btn.disabled = false; btn.textContent = '发布到陪读主页'; return; }
      viewTeacherEncourage();
    } catch (e) {
      alert('发布失败：' + e.message);
      btn.disabled = false; btn.textContent = '发布到陪读主页';
    }
  };
  document.querySelectorAll('.te-del').forEach(b => b.onclick = async () => {
    if (!confirm('删除这条鼓励信息？陪读主页上会同时消失。')) return;
    await POST('/api/teacher/encourage/delete', { id: +b.dataset.id });
    viewTeacherEncourage();
  });
}

/* 陪读总览：陪伴者寄语（可回复，点开就是一条对话） */
function encHtml(items) {
  if (!items || !items.length) return '';
  return `<div class="enc-wrap">${items.slice(0, 2).map(e => {
    const n = e.n || 0, unread = e.unread || 0;
    return `<div class="card enc-card enc-click" onclick="openEncThread(${e.id})" title="点开回复陪伴者">
      <div class="enc-head">
        <span class="enc-badge">💌 陪伴者寄语</span>
        ${unread ? `<span class="enc-dot">${unread} 条新回复</span>` : ''}
        <span class="sub">${esc(e.teacher_name || '陪伴者')} · ${agoIso(e.ts)}</span>
      </div>
      ${e.text ? `<p class="enc-text">${esc(e.text)}</p>` : ''}
      ${e.has_img ? `<img class="enc-img" loading="lazy" src="${withU('/api/encourage/img?id=' + e.id)}" alt="陪伴者寄语配图">` : ''}
      ${e.last_text ? `<div class="enc-last">
        <span class="enc-last-k">${e.last_role === 'teacher' ? '陪伴者' : '我'}</span>
        <span class="enc-last-t">${esc(e.last_text)}</span>
        <span class="enc-last-d">${agoIso(e.last_ts)}</span>
      </div>` : ''}
      <div class="enc-row">
        <span class="enc-n">${n ? `💬 ${n} 条往来` : '还没有回复'}</span>
        <span class="enc-go">${unread ? '有新的回复 →' : '回复 / 查看对话 →'}</span>
      </div>
    </div>`;
  }).join('')}</div>`;
}

/* 一条寄语 = 一条对话：陪伴者和陪读都能在这里继续说话 */
let ENC_CUR = null;
/* 点气泡里的图看大图（手机上错题照片要看得清） */
function encZoom(src) {
  const old = document.querySelector('.enc-zoom'); if (old) old.remove();
  const d = document.createElement('div');
  d.className = 'enc-zoom';
  d.innerHTML = `<img src="${src}" alt="查看大图">`;
  d.onclick = () => d.remove();
  document.body.appendChild(d);
}

async function openEncThread(rid, opt) {
  opt = opt || {};
  const old = document.getElementById('enc-mask'); if (old) old.remove();
  ENC_CUR = { rid, sid: opt.sid || '', isT: isTeacher(), onclose: opt.onclose || null };
  const mask = document.createElement('div');
  mask.id = 'enc-mask'; mask.className = 'modal-mask';
  mask.innerHTML = `<div class="modal enc-modal" role="dialog" aria-modal="true" aria-label="寄语对话">
    <div class="enc-bar"><b id="enc-title">💌 寄语对话</b>
      <span class="sub" id="enc-sub" style="margin:0"></span>
      <button class="btn ghost sm" id="enc-x" type="button">关闭</button></div>
    <div class="enc-thread" id="enc-thread"><div class="loading">加载中…</div></div>
    <div class="enc-foot">
      <div class="enc-attach" id="enc-attach">
        <img id="enc-attach-img" alt="待发送的图片">
        <button class="enc-attach-x" id="enc-attach-x" type="button" aria-label="移除图片" title="移除图片">×</button>
      </div>
      <input type="file" id="enc-file" accept="image/*" style="display:none">
      <div class="enc-foot-row">
        <button class="btn ghost enc-pick" id="enc-pick" type="button" title="附一张照片">📷</button>
        <textarea id="enc-input" rows="2" maxlength="1000" placeholder="${(ENC_CUR.isT ? '回复陪读…' : '回复陪伴者…') + (window.innerWidth <= 560 ? '' : '（Ctrl+Enter 发送）')}"></textarea>
        <button class="btn ok" id="enc-send" type="button">发送</button>
      </div>
    </div>
  </div>`;
  document.body.appendChild(mask);
  // 代看只读：寄语是两个人的私密对话，查看视角下既不能看别人收到的、也不能以他的名义发。
  if (VIEWAS) { try { mask.querySelector('.enc-foot').remove(); } catch (e) { } }
  const close = () => {
    mask.remove(); document.removeEventListener('keydown', onEsc);
    const cb = ENC_CUR && ENC_CUR.onclose; ENC_CUR = null;
    if (cb) { try { cb(); } catch (e) { } }
    else { refreshEncBlock(); refreshEncDot(); }
  };
  const onEsc = e => {
    if (e.key !== 'Escape') return;
    const z = document.querySelector('.enc-zoom');
    if (z) { z.remove(); return; }      // 先关大图，再关对话
    close();
  };
  document.addEventListener('keydown', onEsc);
  mask.addEventListener('click', e => { if (e.target === mask) close(); });
  document.getElementById('enc-x').onclick = close;

  const box = document.getElementById('enc-thread');
  const loadThread = async () => {
    let d;
    try {
      d = await API('/api/encourage/thread?id=' + rid + (ENC_CUR.sid ? '&sid=' + encodeURIComponent(ENC_CUR.sid) : ''));
    } catch (e) {
      box.innerHTML = `<p class="sub" style="margin:0;color:var(--bad)">加载失败：${esc(e.message || e)}</p>`;
      return;
    }
    ENC_CUR.sid = d.sid || ENC_CUR.sid;
    document.getElementById('enc-sub').textContent = d.is_teacher
      ? `与 ${d.partner || '陪读'} 的往来` : `与 ${d.partner || '陪伴者'} 的往来`;
    const msgs = d.messages || [];
    box.innerHTML = msgs.map((m, i) => {
      const mine = m.role === (d.is_teacher ? 'teacher' : 'student');
      return `<div class="enc-msg ${mine ? 'mine' : 'other'}${i === 0 ? ' first' : ''}">
        <div class="enc-bubble${m.has_img && !m.text ? ' only-img' : ''}">
          ${m.has_img ? `<img class="enc-bubble-img" loading="lazy" src="${withU('/api/encourage/img?id=' + m.id)}" alt="寄语配图" onclick="encZoom(this.src)">` : ''}
          ${m.text ? `<div class="enc-bubble-t">${esc(m.text)}</div>` : ''}
          <div class="enc-bubble-m">${esc(m.author_name || '')} · ${agoIso(m.ts)}</div>
        </div></div>`;
    }).join('') + (msgs.length < 2 ? `<p class="sub enc-tip">${d.is_teacher ? '这里只有你发的寄语，等陪读回一句。' : '想说点什么就回一句，陪伴者能看到。'}</p>` : '');
    box.scrollTop = box.scrollHeight;
  };

  /* 回复也能附图：选图 → 本地压缩成 dataURL → 预览 → 随文字一起发出 */
  let encAtt = '';
  const attachBox = document.getElementById('enc-attach');
  const attachImg = document.getElementById('enc-attach-img');
  const setAttach = (d) => {
    encAtt = d || '';
    if (encAtt) { attachImg.src = encAtt; attachBox.style.display = 'flex'; }
    else { attachBox.style.display = 'none'; attachImg.removeAttribute('src'); }
  };
  document.getElementById('enc-pick').onclick = () => document.getElementById('enc-file').click();
  document.getElementById('enc-file').onchange = (ev) => {
    const f = ev.target.files && ev.target.files[0]; if (!f) return;
    const pick = document.getElementById('enc-pick');
    pick.disabled = true; pick.textContent = '…';
    fileToDataUrl(f, (d) => {
      pick.disabled = false; pick.textContent = '📷';
      ev.target.value = '';
      if (!d) { alert('这张图片读不出来，换一张试试'); return; }
      setAttach(d);
      document.getElementById('enc-input').focus();
    });
  };
  document.getElementById('enc-attach-x').onclick = () => setAttach('');

  document.getElementById('enc-send').onclick = async () => {
    const ta = document.getElementById('enc-input');
    const text = (ta.value || '').trim();
    if (!text && !encAtt) { ta.focus(); return; }
    const btn = document.getElementById('enc-send');
    btn.disabled = true; btn.textContent = '发送中…';
    try {
      await POST('/api/encourage/reply', { id: rid, text, sid: ENC_CUR ? ENC_CUR.sid : '', image: encAtt });
      ta.value = '';
      setAttach('');
      await loadThread();
    } catch (e) {
      alert('发送失败：' + (e.message || e));
    }
    btn.disabled = false; btn.textContent = '发送';
  };
  document.getElementById('enc-input').addEventListener('keydown', e => {
    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); document.getElementById('enc-send').click(); }
  });
  document.getElementById('enc-input').focus();
  await loadThread();
}

/* 关掉对话后局部刷新总览的寄语区，不用整页重绘 */
async function refreshEncBlock() {
  const box = document.querySelector('.enc-wrap'); if (!box) return;
  let d;
  try { d = await API('/api/encourage'); } catch (e) { return; }
  const html = encHtml(d.items);
  if (!html) { box.remove(); return; }
  const tmp = document.createElement('div'); tmp.innerHTML = html;
  box.replaceWith(tmp.firstElementChild);
}

/* 侧栏未读角标：陪读看陪伴者回了几条，陪伴者看陪读回了几条 */
async function refreshEncDot() {
  const el = document.getElementById('nav-enc-dot'); if (!el) return;
  if (!tok() || VIEWAS) { el.style.display = 'none'; return; }
  try {
    const d = await API('/api/encourage/unread');
    if (d && d.n > 0) { el.textContent = d.n > 99 ? '99+' : d.n; el.style.display = 'inline-flex'; }
    else el.style.display = 'none';
  } catch (e) { el.style.display = 'none'; }
}

/* 侧栏推题未读角标 */
async function refreshPushDot() {
  if (!document.getElementById('nav-push-dot') || !tok() || VIEWAS) return;
  let count = 0;
  try { count = (await API('/api/push/list?box=in')).unread || 0; } catch (e) { }
  if (VIEWAS) return;
  document.querySelectorAll('#nav-push-dot, #mobile-push-dot').forEach(dot => {
    dot.textContent = count > 99 ? '99+' : count;
    dot.style.display = count ? 'inline-flex' : 'none';
    dot.setAttribute('aria-label', `${count} 条未读推题`);
  });
}

/* ---------- 推题：任意习题界面都能把当前题推给陪伴圈里的人 ---------- */
async function openPushDialog(qn, qidStr, label, presetTo) {
  let peers = [];
  try { const d = await API('/api/coach/peers'); peers = d.peers || []; } catch (e) { }
  if (!peers.length) {
    alert('还没有陪伴关系。\n先去侧栏「陪伴者」把你的链接码给对方，或填对方的用户名 + 链接码添加，再回来推题。');
    return;
  }
  document.querySelectorAll('.modal-mask.push-mask').forEach(m => m.remove());
  const box = document.createElement('div');
  box.className = 'modal-mask push-mask';
  box.innerHTML = `<div class="modal card" style="max-width:520px">
    <h2 style="margin-top:0">📤 推题给陪伴者</h2>
    <p class="sub" style="margin:0 0 12px">${esc(label || '')}</p>
    <label class="fld" style="display:block;margin-bottom:10px">推给谁
      <div class="push-pick" id="pu-who">
        ${peers.map(p => `<button type="button" class="qtool" data-uid="${esc(p.id)}">${esc(p.name || p.username)}</button>`).join('')}
      </div>
    </label>
    <label class="fld" style="display:block;margin-bottom:12px">留言（可选，200 字内）
      <input id="pu-note" size="30" maxlength="200" placeholder="比如：这题老是错，帮我看看">
    </label>
    <div class="row" style="justify-content:flex-end;gap:8px">
      <button class="btn ghost" id="pu-cancel">取消</button>
      <button class="btn ok" id="pu-go">推送</button>
    </div>
  </div>`;
  document.body.appendChild(box);
  let who = (presetTo && peers.some(p => p.id === presetTo)) ? presetTo
    : (peers.length === 1 ? peers[0].id : '');
  const btns = box.querySelectorAll('#pu-who .qtool');
  btns.forEach(b => {
    b.classList.toggle('on', b.dataset.uid === who);
    b.onclick = () => { who = b.dataset.uid; btns.forEach(x => x.classList.toggle('on', x === b)); };
  });
  box.querySelector('#pu-cancel').onclick = () => box.remove();
  box.onclick = e => { if (e.target === box) box.remove(); };
  box.querySelector('#pu-go').onclick = async () => {
    if (!who) { alert('请选择推给谁'); return; }
    const note = box.querySelector('#pu-note').value.trim();
    const btn = box.querySelector('#pu-go'); btn.disabled = true; btn.textContent = '推送中…';
    try {
      const r = await POST('/api/push', { to_uid: who, id: qn, qid: qidStr, note });
      if (!r.ok) { alert(r.error || '推送失败'); btn.disabled = false; btn.textContent = '推送'; return; }
      box.remove();
      toast('已推送，对方在「陪伴者」模块能看到');
    } catch (e) { alert('推送失败：' + e.message); btn.disabled = false; btn.textContent = '推送'; }
  };
}

/* 轻提示（页面底部浮一条，2 秒消失） */
function toast(msg) {
  let el = document.getElementById('kg-toast');
  if (!el) { el = document.createElement('div'); el.id = 'kg-toast'; document.body.appendChild(el); }
  el.textContent = msg; el.classList.add('show');
  clearTimeout(toast._t); toast._t = setTimeout(() => el.classList.remove('show'), 2200);
}

/* 设置页：我已绑定的陪伴者（陪读侧） */
async function renderTeacherBox() {
  const box = document.getElementById('st-teacher-list'); if (!box) return;
  const d = await API('/api/coach/peers').catch(() => ({ peers: [] }));
  const list = d.peers || [];
  box.innerHTML = list.length
    ? list.map(t => `<div class="enc-item"><div class="enc-body"><b>${esc(t.name || t.username)}</b>
        <span class="sub"> · 用户名 ${esc(t.username)} · 绑定于 ${agoIso(t.created)}</span></div>
        <button class="btn ghost st-t-del" data-id="${esc(t.id)}">解除</button></div>`).join('')
    : '还没有陪伴关系。点下方按钮进入「陪伴者」，用链接码互相添加。';
  box.querySelectorAll('.st-t-del').forEach(b => b.onclick = async () => {
    if (!confirm('解除后双方都看不到对方的学习记录，确定吗？')) return;
    try { await POST('/api/teacher/detach', { teacher_uid: b.dataset.id }); } catch (e) { }
    renderTeacherBox();
  });

}

/* ---------- 学习实时状态上报（给陪伴者端看） ---------- */
function liveSnapshot() {
  const S = state.session;
  const onAnswerPage = !!document.getElementById('qtimer');
  if (!S || S.submitted || !onAnswerPage) return { status: 'idle' };
  const c = S.queue[S.idx] || {};
  let right = 0, wrong = 0;
  if (S.fulls) {
    Object.keys(S.answers || {}).forEach(k => {
      const f = S.fulls[k];
      if (f && f.answer) { if (S.answers[k] === f.answer) right++; else wrong++; }
    });
  }
  // 边答边对用 S.chosen（选完即解析），先答后对用 S.answers 记账
  const deferredMode = S.mode === 'deferred';
  const answered = deferredMode
    ? Object.keys(S.answers || {}).length
    : Math.min(S.queue.length, S.idx + (S.chosen ? 1 : 0));
  return {
    status: 'answering', mode: MODE_LABEL[S.mode] || '练习',
    qid: String(c.qid || ''), id: c.id || 0,
    // 选项一起上报：陪伴者只看题干看不出孩子在四个选项里选哪个（带原文，图形题的选项就是图）
    options: (c.options || []).map(o => ({ key: o.key, label: o.html || o.label || '' })),
    idx: S.idx + 1, total: S.queue.length,
    answered, right, wrong,
    q_ms: Math.round(qElapsed(S)), all_ms: Math.round(allElapsed(S)),
    paused: isClockPaused(S) ? 1 : 0,
    choice: deferredMode ? (S.answers[c.id] || '') : (S.chosen || ''),
  };
}
const LIVE = { tick: null };
function liveStart() {
  if (LIVE.tick || isTeacher()) return;
  const beat = () => {
    if (!tok()) return;
    try {
      fetch('/api/live/ping', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(Object.assign(liveSnapshot(), { token: tok() })),
        keepalive: true,
      }).catch(() => { });
    } catch (e) { }
  };
  beat();
  LIVE.tick = setInterval(beat, 5000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) beat(); });
}

/* ---------- 账号：登录 / 注册 / 退出 / 密码 ---------- */
function syncUserChip() {
  const el = document.getElementById('user-name'); if (!el) return;
  const nm = ME ? (ME.name || ME.username) : '';
  el.setAttribute('aria-label', ME ? `切换账号，当前账号：${nm}` : '登录或新建账号');
  el.title = ME ? '切换账号' : '登录或新建账号';
  const brandName = document.getElementById('brand-name');
  brandName.textContent = nm || '时习之';
  const brand = brandName.closest('.brand');
  brand.querySelector('.brand-mark').textContent = nm ? (Array.from(nm.trim())[0] || '户') : '考';
  syncWorkspaceSignature();
}

function onLoginOk(d) {
  setTok(d.token); ME = d.user;
  try { localStorage.removeItem('kg_cur_user'); } catch (e) { }   // 老标识不再使用
  syncUserChip();
}

/* 登录 / 注册界面（未登录时全屏，不列出任何账号名，避免泄露他人昵称） */
function showLogin(msg) {
  document.querySelectorAll('.modal-mask').forEach(m => m.remove());
  const box = document.createElement('div');
  box.className = 'modal-mask auth-mask';
  box.innerHTML = `<div class="modal card auth-card" role="dialog" aria-modal="true" aria-labelledby="auth-title">
    <div class="auth-heading"><span class="brand-mark" aria-hidden="true">考</span><div>
      <h2 id="auth-title">时习之</h2><p>登录后可在不同设备继续学习</p>
    </div></div>
    ${msg ? `<p class="auth-notice" role="status">${esc(msg)}</p>` : ''}
    <div class="auth-tabs" aria-label="账号操作">
      <button type="button" class="qtool on" id="lg-tab-login" aria-pressed="true">登录</button>
      <button type="button" class="qtool" id="lg-tab-reg" aria-pressed="false">注册账号</button>
    </div>
    <label class="fld">用户名<input id="lg-user" autocomplete="username"></label>
    <label class="fld">密码<input id="lg-pw" type="password" autocomplete="current-password"></label>
    <label class="fld" id="lg-name-wrap" style="display:none">昵称（选填）<input id="lg-name" maxlength="12"></label>
    <p id="lg-reg-hint" class="auth-foot" hidden>用户名 2–20 字，密码至少 6 位。</p>
    <button type="button" class="btn ok" id="lg-go">登录</button>
    <div class="guest-sep"><span>或</span></div>
    <button type="button" class="btn ghost" id="lg-guest">以游客身份开始 ${uiIcon('arrow')}</button>
    <p class="auth-foot">游客的学习记录按设备保存，不会跨设备同步。</p>
  </div>`;
  document.body.appendChild(box);
  const $ = id => box.querySelector('#' + id);
  let mode = 'login';
  const setMode = m => {
    mode = m;
    const registering = m === 'reg';
    $('lg-tab-login').classList.toggle('on', !registering);
    $('lg-tab-reg').classList.toggle('on', registering);
    $('lg-tab-login').setAttribute('aria-pressed', String(!registering));
    $('lg-tab-reg').setAttribute('aria-pressed', String(registering));
    $('lg-go').textContent = registering ? '注册并进入' : '登录';
    $('lg-name-wrap').style.display = registering ? 'block' : 'none';
    $('lg-reg-hint').hidden = !registering;
    $('lg-pw').autocomplete = registering ? 'new-password' : 'current-password';
    const gb = $('lg-guest'); if (gb) gb.style.display = '';
    const sep = box.querySelector('.guest-sep'); if (sep) sep.style.display = '';
  };
  $('lg-tab-login').onclick = () => setMode('login');
  $('lg-tab-reg').onclick = () => setMode('reg');
  const submit = async () => {
    const username = $('lg-user').value.trim();
    const password = $('lg-pw').value;
    if (!username || !password) { alert('请输入用户名和密码'); return; }
    try {
      if (mode === 'reg') {
        const r = await fetch('/api/auth/register', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ username, password, name: $('lg-name').value.trim() }),
        }).then(r => r.json());
        if (!r.ok) { alert(r.error || '注册失败'); return; }
        onLoginOk(r); box.remove(); location.reload();
      } else {
        const r = await fetch('/api/auth/login', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ username, password }),
        }).then(r => r.json());
        if (r.need_password) { box.remove(); return showSetPassword(username); }
        if (!r.ok) { alert(r.error || '登录失败'); return; }
        onLoginOk(r); box.remove();
        location.reload();
      }
    } catch (e) { alert('操作失败：' + e); }
  };
  $('lg-go').onclick = submit;
  $('lg-pw').onkeydown = e => { if (e.key === 'Enter') submit(); };
  $('lg-guest').onclick = async () => {
    try {
      const r = await fetch('/api/auth/guest', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}',
      }).then(r => r.json());
      if (!r.ok) { alert(r.error || '进入游客模式失败'); return; }
      onLoginOk(r); box.remove(); location.reload();
    } catch (e) { alert('操作失败：' + e); }
  };
  $('lg-user').focus();
}

/* 老账号首次补设密码 */
function showSetPassword(username) {
  const box = document.createElement('div');
  box.className = 'modal-mask';
  box.innerHTML = `<div class="modal card">
    <h2 style="margin-top:0">🔑 为账号设置密码</h2>
    <p class="sub" style="margin-bottom:14px">账号「${esc(username)}」还没有设置密码。请设置一个密码来保护你的学习记录，设置后其他人就无法进入你的账号。</p>
    <label class="fld" style="display:block;margin-bottom:8px">用户名<input id="sp-user" size="20" value="${esc(username)}"></label>
    <label class="fld" style="display:block;margin-bottom:8px">新密码（至少 6 位）<input id="sp-pw" type="password" size="20" autocomplete="new-password"></label>
    <button class="btn ok" id="sp-go" style="width:100%">设置密码并进入</button>
    <p class="sub" style="margin:12px 0 0;font-size:12px">⚠️ 请尽快完成设置，在此之前任何知道你用户名的人都可能占用该账号。</p>
  </div>`;
  document.body.appendChild(box);
  const $ = id => box.querySelector('#' + id);
  const submit = async () => {
    const username2 = $('sp-user').value.trim();
    const password = $('sp-pw').value;
    if (!username2 || password.length < 6) { alert('密码至少 6 位'); return; }
    let legacy_id = '';
    try { legacy_id = localStorage.getItem('kg_cur_user') || ''; } catch (e) { }
    const r = await fetch('/api/auth/claim', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username: username2, password, legacy_id }),
    }).then(r => r.json());
    if (!r.ok) { alert(r.error || '设置失败'); return; }
    onLoginOk(r); box.remove(); location.reload();
  };
  $('sp-go').onclick = submit;
  $('sp-pw').onkeydown = e => { if (e.key === 'Enter') submit(); };
  $('sp-pw').focus();
}

/* 账号菜单：只显示自己，不列出他人账号 */
function openUserMenu() {
  const box = document.createElement('div');
  box.className = 'modal-mask';
  box.innerHTML = `<div class="modal card">
    <h2 style="margin-top:0">👤 账号</h2>
    <p class="sub" style="margin-bottom:14px">当前登录：<b>${esc((ME && ME.name) || '—')}</b>${(ME && ME.username) ? '（用户名 ' + esc(ME.username) + '）' : ''}</p>
    <button class="btn" id="um-pw" style="width:100%;margin-bottom:8px">🔑 修改密码</button>
    <button class="btn danger" id="um-out" style="width:100%;margin-bottom:8px">退出账号</button>${(ME && ME.anon) ? '<p class="sub" style="margin:0">游客模式：退出将清除本浏览器的全部学习数据。</p>' : ''}
    <a class="btn ghost" href="#/settings" style="width:100%;margin-bottom:8px" onclick="document.querySelector('.modal-mask').remove()">⚙ 账号管理</a>
    <button class="btn ghost" id="um-close" style="width:100%">关闭</button>
  </div>`;
  document.body.appendChild(box);
  const close = () => box.remove();
  box.querySelector('#um-close').onclick = close;
  box.onclick = e => { if (e.target === box) close(); };
  box.querySelector('#um-out').onclick = () => { close(); logoutUser(); };
  box.querySelector('#um-pw').onclick = () => { close(); changePassword(); };
  if (ME && ME.anon) {
    const pwBtn = box.querySelector('#um-pw');
    if (pwBtn) pwBtn.remove();
  }
}

function changePassword() {
  const box = document.createElement('div');
  box.className = 'modal-mask';
  box.innerHTML = `<div class="modal card">
    <h2 style="margin-top:0">🔑 修改密码</h2>
    <label class="fld" style="display:block;margin-bottom:8px">原密码<input id="cp-old" type="password" size="20"></label>
    <label class="fld" style="display:block;margin-bottom:12px">新密码（至少 6 位）<input id="cp-new" type="password" size="20" autocomplete="new-password"></label>
    <div class="row" style="justify-content:flex-end">
      <button class="btn ghost" id="cp-cancel">取消</button>
      <button class="btn ok" id="cp-go">确认修改</button>
    </div>
  </div>`;
  document.body.appendChild(box);
  const $ = id => box.querySelector('#' + id);
  $('cp-cancel').onclick = () => box.remove();
  $('cp-go').onclick = async () => {
    const old_password = $('cp-old').value, password = $('cp-new').value;
    if (password.length < 6) { alert('新密码至少 6 位'); return; }
    const r = await POST('/api/auth/password', { old_password, password });
    if (!r.ok) { alert(r.error || '修改失败'); return; }
    onLoginOk(r); box.remove(); alert('密码已修改 ✓');
  };
}

/* 退出账号：清除本机登录凭证，数据仍安全保存在服务端 */
async function logoutUser() {
  if (!confirm('退出当前账号？\n你的学习数据仍安全保存在服务器上，之后用用户名和密码即可重新登录。')) return;
  await fetch('/api/auth/logout', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ token: tok() }),
  }).catch(() => { });
  setTok(''); ME = null;
  try { setViewAs('', ''); } catch (e) { }   // 换了账号就别再停在上一个人的视角里
  location.reload();
}

/* 清空做题信息：清进度/作答/模考/统计，保留收藏、笔记、疑点 */
async function clearPracticeData() {
  if (!ME) return;
  const name = ME.name || '当前账号';
  if (!confirm(`清空「${name}」的全部做题信息？\n\n将清空：答题记录、复习进度与到期安排、错题本、模考历史、学习统计、学习时长、已做题目缓存\n保留不动：收藏的题目、笔记、疑点标记\n\n此操作不可撤销。`)) return;
  let r;
  try { r = await POST('/api/account/reset-practice', {}); }
  catch (e) { alert('清空失败：' + (e.message || '网络异常')); return; }
  if (!r || !r.ok) { alert('清空失败：' + ((r && r.error) || '未知错误')); return; }
  try { localStorage.setItem('kg_seen', '[]'); } catch (e) { }
  clearSession(); state.session = null;
  clearInkStore();
  clearUlStore();
  // 账号偏好里也存了「已做题目缓存」，不同步清掉的话换设备登录又会被拉回来
  await prefsFlush().catch(() => { });
  await refreshSide();
  const cur = document.getElementById('st-goal-cur');
  if (cur) { try { const s = await API('/api/streak'); cur.textContent = '今日 ' + s.today + '/' + s.goal; } catch (e) { } }
  alert(`已清空做题信息：${r.srs || 0} 条题目进度、${r.reviews || 0} 条作答记录、${r.exams || 0} 场模考。`);
  nav().catch(() => { });
}

async function doDeleteUser() {
  if (!ME) return;
  if (!confirm(`确定删除账号「${ME.name}」吗？\n该账号的复习进度、错题本、收藏和笔记将被永久清除，且无法恢复。`)) return;
  if (!confirm('再次确认：此操作不可撤销，真的要删除吗？')) return;
  const password = prompt('请输入当前密码以确认删除：');
  if (password === null) return;
  const r = await POST('/api/users/delete', { password });
  if (!r.ok) { alert(r.error || '删除失败'); return; }
  setTok(''); ME = null;
  location.reload();
}

/* ---------- 偏好同步（跟随应用账号，存在服务端 user_settings） ----------
   已下线 WorkBuddy 云账号同步：它需要额外一次 OAuth，且只在本机/线上两套域名之一可用，
   结果就是「一个应用两套同步入口、还经常点了没反应」。现在所有数据只认应用账号：
   做题进度、收藏、笔记、统计、每日目标是服务端表；本机偏好（主题、字号、答题模式、
   限时、题量、宽度、右键手势、已做缓存）也存在同一账号下，登录即自动拉取。 */
function collectPrefs() {
  return {
    limits: loadLimits(),
    limitOn: !!LIMIT_ON,
    theme: getTheme(),
    fontscale: getFont(),
    focus: isFocus() ? 1 : 0,
    navfit: isNavFit() ? 1 : 0,
    answerMode: getAnswerMode(),
    readw: getReadW(),
    sessionSize: loadSessionSize(),
    rmouse: getRmouse() ? 1 : 0,
    seen: loadSeen(),
  };
}
function applyPrefs(d) {
  if (!d || typeof d !== 'object') return false;
  let ok = false;
  try {
    if (d.limits && typeof d.limits === 'object' && Object.keys(d.limits).length) {
      localStorage.setItem('kg_limits', JSON.stringify(Object.assign({}, LIMIT_DEFAULT, d.limits)));
    }
    if (typeof d.limitOn === 'boolean') {
      LIMIT_ON = d.limitOn;
      try { localStorage.setItem('kg_limit_on', d.limitOn ? '1' : '0'); } catch (e) { }
    }
    if (d.theme && THEME_ORDER.indexOf(d.theme) >= 0) {
      try { localStorage.setItem('kg_theme', d.theme); } catch (e) { }
      applyTheme(d.theme);
    }
    if (+d.fontscale >= 12 && +d.fontscale <= 24) setFont(+d.fontscale);
    if (d.focus === 0 || d.focus === 1) setFocus(!!d.focus);
    // 侧栏收起是纯界面状态：本机已明确设置过就以本机为准，避免刚收起就被账号旧值拉回
    if ((d.navfit === 0 || d.navfit === 1) && localStorage.getItem('kg_navfit') === null) {
      setNavFit(!!d.navfit);
    }
    if (d.readw && READW_ORDER.indexOf(d.readw) >= 0) { setReadW(d.readw); syncReadWSeg(); }
    if (+d.sessionSize >= 1) { try { localStorage.setItem(SESSION_SIZE_KEY, String(clampSessionSize(d.sessionSize))); } catch (e) { } }
    if (d.rmouse === 0 || d.rmouse === 1) { try { localStorage.setItem(RMOUSE_KEY, d.rmouse ? '1' : '0'); } catch (e) { } syncRmouseBtn(); }
    if (d.answerMode === 'instant' || d.answerMode === 'deferred') {
      try { localStorage.setItem(ANSWER_MODE_KEY, d.answerMode); } catch (e) { }
      document.querySelectorAll('#st-amode .seg-btn, #s-amode .seg-btn').forEach(b => {
        const on = b.dataset.m === d.answerMode;
        b.classList.toggle('on', on);
        b.setAttribute('aria-checked', String(on));
      });
      ['st-amode-tip', 's-amode-tip'].forEach(id => {
        const tip = document.getElementById(id);
        if (tip) tip.textContent = ANSWER_MODE_TIP[d.answerMode];
      });
    }
    if (Array.isArray(d.seen) && d.seen.length) {
      const s = new Set(loadSeen());
      d.seen.forEach(q => s.add(String(q)));
      try { localStorage.setItem('kg_seen', JSON.stringify(Array.from(s).slice(-800))); } catch (e) { }
    }
    ok = true;
  } catch (e) { /* 云端数据格式异常时忽略该项，不影响本地 */ }
  return ok;
}

/* 偏好写回账号：变更后 1.2 秒合并推送，避免拖动滑块时刷请求 */
let PREFS_TIMER = null;
function cloudSchedule() {
  if (!ME || !tok()) return;
  clearTimeout(PREFS_TIMER);
  PREFS_TIMER = setTimeout(() => { prefsPushNow().catch(() => { }); }, 1200);
}
async function prefsPushNow() {
  if (!ME || !tok()) return { ok: false, error: { message: '未登录，偏好仅保存在本机' } };
  return POST('/api/prefs', { prefs: collectPrefs() });
}
async function prefsPull() { return API('/api/prefs'); }
async function prefsFlush() {
  if (PREFS_TIMER) { clearTimeout(PREFS_TIMER); PREFS_TIMER = null; }
  return prefsPushNow().catch(() => ({ ok: false }));
}

/* ---------- boot ---------- */
(async function boot() {
  // 注意：跳转中(HEALING)不 return。若 location.replace 因故未生效，
  // 页面还能继续正常渲染，避免永远停在"加载中…"。
  try { initGestureGuard(); } catch (e) { }   // 作答手势守卫：拖拽选字/划线不许作答
  applyTheme(getTheme());
  setFont(getFont());
  try { localStorage.removeItem('kg_preferred_years'); } catch (e) { }   // 已下线功能的遗留键

  const tb = document.getElementById('theme-toggle'); if (tb) tb.onclick = toggleTheme;
  const nb = document.getElementById('nav-toggle'); if (nb) nb.onclick = toggleNavFit;
  const nr = document.getElementById('nav-reveal'); if (nr) nr.onclick = toggleNavFit;
  const fe = document.getElementById('focus-exit'); if (fe) fe.onclick = () => { setFocus(false); };
  if (window.matchMedia) {
    try { matchMedia('(prefers-color-scheme: light)').addEventListener('change', () => { if (getTheme() === 'auto') applyTheme('auto'); }); } catch (e) { }
  }
  // bootstrap 与 auth/me 并行发起（省一个往返 RTT；me 依赖的 token 在 localStorage，无先后依赖）
  const bootP = API('/api/bootstrap').then(b => ({ ok: true, b }), e => ({ ok: false, e }));
  const meP = fetch('/api/auth/me?token=' + encodeURIComponent(tok()))
    .then(r => r.json()).catch(() => null);
  const br = await bootP;
  if (!br.ok) return fatal('后端未就绪：' + br.e);
  BOOT = br.b;

  // 判断是否已登录：未登录则显示登录 / 注册界面
  let me = (await meP) || { ok: false };
  if (me && me.ok && me.user) {
    ME = me.user;
  } else {
    setTok('');
    let legacy = '';
    try { legacy = localStorage.getItem('kg_cur_user') || ''; } catch (e) { }
    showLogin(legacy ? '检测到本机已有账号但尚未设置密码，请输入用户名登录后设置。' : '');
    return;   // 登录成功后会 reload
  }

  const un = document.getElementById('user-name'); if (un) un.onclick = () => openUserMenu();
  syncUserChip();
  const profile = document.getElementById('workspace-profile');
  profile.onclick = () => openWorkspaceEditor('signature', profile);
  loadWorkspacePrefs();
  renderNav();       // 陪伴者账号只显示「陪读看板 / 鼓励信息」，陪读显示原有导航
  if (VIEWAS) { try { renderCoachShell(); } catch (e) { } }   // 刷新后仍停在上次查看的那个人
  showAnnouncementIfNeeded();
  if (!isTeacher()) {
    stBoot();          // 学习时长心跳：登录后开始按秒累计（做题 / 看解析 / 复习 三段分开记）
    liveStart();       // 答题状态心跳：陪伴者端据此实时看进度
    refreshSide().catch(() => { });
    // 多端续做：和账号里的进度对一次。不 await —— 首屏不等这个请求；
    // 发现另一台设备更新了就重画一次总览，「继续上次刷题」立刻出现。
    sessionMergeFromCloud().then(changed => {
      if (!changed || state.session) return;
      const h = (location.hash || '#/').split('?')[0];
      if (h === '#/') nav().catch(() => { });
    }).catch(() => { });
  }
  nav().catch(() => { });

  if (isTeacher()) return;   // 陪伴者没有任何本地偏好/学习数据要同步

  // 偏好同步：账号里有记录就应用到本机；没有就把当前设置作为初始值上传
  try {
    const r = await prefsPull();
    if (r && r.ok && r.prefs && Object.keys(r.prefs).length) { applyPrefs(r.prefs); renderNav(); }
    else if (r && r.ok) await prefsPushNow().catch(() => { });
  } catch (e) { /* 偏好同步失败不影响主流程 */ }
})();
