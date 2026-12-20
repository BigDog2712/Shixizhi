#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# Modified for Shixizhi: 本模块经历持续修改，当前复习间隔实现以本仓库代码为准。
# 早期参考项目见 README 与 NOTICE；保留 Apache-2.0 修改声明。
# 原项目以 Apache License 2.0 授权，见 LICENSE 与 NOTICE。
"""SM-2 间隔重复引擎 (Anki 风格)。四档评分：忘记(1)/困难(3)/一般(4)/熟悉(5)

间隔曲线——首次间隔四档可由用户设置，默认：忘记 1 天 / 困难 1 天 / 一般 3 天 / 熟悉 5 天。
  忘记(1/2)：interval 归零、记为学习中，但按忘记档天数到期；恢复后按新评分重新起算。
  困难(3) / 一般(4) / 熟悉(5)：首次按配置间隔；再次评分后乘 ease 与档位成长系数逐步拉长。
pacing（复习节奏，用户可调，乘在算出的间隔上）：
  tight 紧凑 ×0.7 / std 标准 ×1.0 / loose 舒缓 ×1.6

客观对错（选项答对/答错）与四档掌握程度是两件事，互不覆盖：
  - 掌握程度照旧走 SM-2，interval 只由它决定（本函数的 interval 始终是纯 SM-2 值，
    answer 传 True/False/None 都不改变 interval）；
  - 「选项是否答对」只乘在**本次到期日 due** 上：答对拉长、答错缩短，
    并带上有符号连击（连续答对越多倍率越温和，连续答错再打一档）；
  - 没选选项直接选掌握程度 -> answer=None -> 倍率 1.0，间隔一点不变。
  乘数不写回 interval：写回会与 ease × GROW_FACTOR 链式相乘造成复利（10→31→90→243），
  也会污染掌握度分桶（mastery_bucket 按 interval 分）与「逾期天数/间隔」排序的分母。
  - 答错时的 due 以「本次该档位 SM-2 算出的 interval」为基数再打折，而不是卡片的旧
    interval：旧写法用 cur 作基数时，cur=1 的题（新题首评、学习中的题、被压回过 1 的
    题）四档都会被压成 max(1, 1×0.6)=1 天，且困难/一般/熟悉三档塌成同一天；
  - 打折取整可能把相邻档压到同一天（如 SM-2 1/2/3 天 ×0.6 -> 1/1/2）：只要本档
    SM-2 interval 严格长于更低一档，到期日就至少晚它一天，且绝不超过未扣分的
    interval，保证「忘记 ≤ 困难 < 一般 < 熟悉」的梯度不被取整抹平。
"""
import datetime

PACING_MULT = {"tight": 0.7, "std": 1.0, "loose": 1.6}
# 首学间隔按档位区分（这是「无论哪种难度第二天都要复习」的根因修复）
FIRST_INTERVAL = {5: 4, 4: 2, 3: 1}
# 首次评分（含忘记后重新学习）的基准间隔，服务端可从用户设置覆盖。
GRADE_INTERVAL_KEYS = {1: "again", 3: "hard", 4: "good", 5: "easy"}
DEFAULT_GRADE_INTERVALS = {"again": 1, "hard": 1, "good": 3, "easy": 5}
# 评分对间隔增长的系数：必须满足 困难 < 一般 < 熟悉。
# 早期这张表写的是 3: 1.2 / 4: 1.0 —— 乘上 ease 之后，评「困难」反而比「一般」拉得更长
# （同一题 12 天间隔：困难 36 天、一般 30 天，两者还常常一样长），难题被越推越远，
# 下次回来照样困难。困难档按 Anki 的 1.25 倍左右取值，即 ease × 0.5。
GROW_FACTOR = {5: 1.3, 4: 1.0, 3: 0.5}

# ── 客观对错倍率（只作用于 due，不写回 interval）────────────────────────────
# 答对：首答 ×1.25，连续答对逐级收敛到 ×1.05 —— 答对是奖励，但连续答对时
# 再往上叠乘意义不大（题已经会了），反而会把到期日推到「一年后才见」。
ANSWER_RIGHT_MULT = ((1, 1.25), (2, 1.15), (3, 1.08))   # (连对档, 倍率)
ANSWER_RIGHT_MAX_MULT = 1.05                            # 连对 4 次及以上
# 答错：首答 ×0.60，连错 2 次及以上 ×0.50 —— 越连错越该早一点再来一遍。
# 倍率乘在「本次该档位 SM-2 算出的 interval」上（grade<3 乘在忘记档天数上），
# 不乘卡片旧 interval，也不写回 interval。
ANSWER_WRONG_MULT = ((1, 0.60), (2, 0.50))
ANSWER_WRONG_MIN_MULT = 0.50
# 答错时额外扣的 ease（SM-2 原版的<3 档本来就不加 ease，这里再压一档，
# 否则会出现「答错但选熟悉」反而 ease +0.1 的漏洞）。
ANSWER_WRONG_EASE_PENALTY = 0.15
# interval 出口封顶：365 天。此前只有用户配置的四档天数被封顶，grade_state
# 指数增长出来的 interval 无上限（多年后能算出上千天），这里统一在出口收紧。
MAX_INTERVAL = 365


def streak_after(streak, answer):
    """带符号连击的更新：答对 -> 正数累加（负数归 1）；答错 -> 负数累减（正数归 -1）；
    没作答(None) -> 原样不动。返回 (新 streak, 绝对值档位)。"""
    streak = int(streak or 0)
    if answer is True:
        nxt = 1 if streak < 0 else streak + 1
    elif answer is False:
        nxt = -1 if streak > 0 else streak - 1
    else:
        return streak, abs(streak)
    return nxt, abs(nxt)


def answer_multiplier(answer, streak=0):
    """客观对错在本次到期日上的倍率。answer=None / 非布尔 -> 1.0（完全不改变间隔）。"""
    if answer is None:
        return 1.0
    _, level = streak_after(streak, answer)
    if answer is True:
        for clamp_level, mult in ANSWER_RIGHT_MULT:
            if level <= clamp_level:
                return mult
        return ANSWER_RIGHT_MAX_MULT
    for clamp_level, mult in ANSWER_WRONG_MULT:
        if level <= clamp_level:
            return mult
    return ANSWER_WRONG_MIN_MULT

def add_days(days):
    return (datetime.date.today() + datetime.timedelta(days=days)).isoformat()

def first_intervals(intervals=None):
    """四档首学天数，并强制 困难 < 一般 < 熟悉。

    用户可以在设置里自行填四档天数，填反了（困难 5 / 一般 3）就会出现
    「越难推得越远」的选项。这里在算出结果前就归一，而不是相信用户填的顺序。"""
    configured = dict(DEFAULT_GRADE_INTERVALS)
    if isinstance(intervals, dict):
        for key in configured:
            try:
                configured[key] = max(1, min(365, int(intervals.get(key, configured[key]))))
            except (TypeError, ValueError):
                pass
    first = {5: configured["easy"], 4: configured["good"], 3: configured["hard"]}
    first[3] = max(1, min(first[3], first[4] - 1))     # 困难必须早于一般
    first[5] = max(first[4] + 1, first[5])             # 熟悉必须晚于一般
    return configured, first

def _sm2_step(state, grade, pacing="std", intervals=None):
    """纯 SM-2 推进一步（与客观对错无关）：返回新 interval/reps/ease/lapses/status。

    只依赖 state / grade / pacing / intervals：客观对错倍率与「答错扣 ease」都在
    grade_state 外层处理，因此同一 state 同一档位算出的 SM-2 interval 与 answer 无关。
    """
    configured, first_interval = first_intervals(intervals)
    ease = float(state.get("ease") or 2.5)
    interval = int(state.get("interval") or 0)
    reps = int(state.get("repetitions") or 0)
    lapses = int(state.get("lapses") or 0)
    status = state.get("status") or "new"
    grade = int(grade)
    mult = PACING_MULT.get(pacing, 1.0)

    if grade < 3:  # 忘记 / relearn：按忘记档设定的天数再次到期
        reps = 0
        interval = configured["again"]
        if status == "review":
            lapses += 1
        status = "learning"
    else:
        cur = interval
        reps += 1
        if reps == 1:
            # 首学（含 relearn 后恢复）：档位直接决定起点，具体天数由四档设置决定
            interval = first_interval[grade]
        elif reps == 2:
            # 第二次：按当前 ease 放开，从此开始指数增长
            interval = max(first_interval[grade] + 1, round(cur * ease * GROW_FACTOR[grade]))
        else:
            interval = max(cur + 1, round(cur * ease * GROW_FACTOR[grade]))
        # 首次间隔由用户设置精确决定；复习过一次后，节奏档才影响后续自动增长。
        if reps > 1:
            interval = max(1, round(interval * mult))
            if grade == 3:
                # 兜底：困难档无论在什么 ease、怎么取整、哪种节奏下，都要比一般档更早回来。
                # 否则界面上会出现「困难 36 天后 · 一般 30 天后」这种反直觉的选项。
                good_iv = (max(first_interval[4] + 1, round(cur * ease)) if reps == 2
                           else max(cur + 1, round(cur * ease)))
                good_iv = max(1, round(good_iv * mult))
                interval = max(1, min(interval, good_iv - 1))
        # SM-2 ease 更新：选项答错时由 grade_state 改回原值（不加 ease 也不额外扣），
        # 其余情况按原版公式。纯自评（没选选项）不惩罚，与今天行为一致。
        ease = ease + (0.1 - (5 - grade) * (0.08 + (5 - grade) * 0.02))
        if ease < 1.3:
            ease = 1.3
        status = "review" if reps >= 2 else "learning"

    # 今日题目今日不复习：即便评为「忘记」(interval=0)，到期日也排到明天，
    # 不让当天做过的题立刻回到「今日待复习」与复习池里（想重做请走「错题重练」）。
    interval = max(1, min(MAX_INTERVAL, interval))
    return dict(interval=interval, repetitions=reps, ease=ease,
                lapses=lapses, status=status)


def _wrong_due_days(state, grade, pacing, intervals, interval, ans_mult):
    """答错时的到期天数：本次该档 SM-2 interval × 答错倍率，至少 1 天。

    取整可能把相邻两档压成同一天（如 SM-2 1/2/3 天 ×0.6 -> 1/1/2）。只要本档的
    SM-2 interval 严格长于更低一档的，到期日就至少晚它一天；上限是本次未扣分的
    interval，所以绝不会因为兜底反而比「没选选项」更晚。
    """
    due = max(1, round(interval * ans_mult))
    if grade <= 3:
        return due
    prev_grade = 4 if grade == 5 else 3
    prev_interval = _sm2_step(state, prev_grade, pacing, intervals)["interval"]
    prev_due = _wrong_due_days(state, prev_grade, pacing, intervals, prev_interval, ans_mult)
    if interval > prev_interval:
        # 本档 SM-2 更长：到期日至少晚一天，防止取整把相邻档压成同一天
        return min(interval, max(due, prev_due + 1))
    if interval == prev_interval:
        # SM-2 自己两档一样长（如 ease 很低时一般=熟悉）：只保持不逆序
        return min(interval, max(due, prev_due))
    return due


def grade_state(state, grade, pacing="std", intervals=None, answer=None, streak=0):
    """state: dict(ease,interval,repetitions,lapses,status). grade in {1,3,4,5}。
    返回新的 dict 含 due。interval 单位=天。intervals 可覆盖四档首次复习天数。
    answer: True=选项答对 / False=选项答错 / None=没选选项（间隔完全不变）。
    streak: 修改前的带符号连击数（srs.ans_streak），决定本次倍率档位。
    返回里额外带 ans_streak（结算后连击）/ due_days（实际到期天数）/ answer_mult（本次倍率）。
    注意：返回的 interval 始终是纯 SM-2 值（与 answer 无关），客观对错只乘在 due 上；
    答错时 due 以本次该档 SM-2 算出的 interval 为基数打折，而不是卡片旧 interval。"""
    grade = int(grade)
    step = _sm2_step(state, grade, pacing, intervals)
    ans_streak, _ = streak_after(streak, answer)
    base_ease = float(state.get("ease") or 2.5)
    if answer is False and grade < 3:
        # 答错时 SM-2 本来就不加 ease；自评忘记又答错再额外压一档，让「记不住又答错」
        # 的题下次回来得更早。答对但自评忘记 -> 照常（grade<3 不更新 ease）。
        ease = max(1.3, base_ease - ANSWER_WRONG_EASE_PENALTY)
    elif answer is False:
        # grade>=3 但选项答错：不承认 SM-2 的 ease 增长（保持原 ease，也不额外扣），
        # 否则会出现「答错但选熟悉」反而 ease +0.1 的漏洞。
        ease = base_ease
    else:
        ease = step["ease"]

    interval = step["interval"]
    ans_mult = answer_multiplier(answer, streak)
    if answer is False:
        due_days = _wrong_due_days(state, grade, pacing, intervals, interval, ans_mult)
    else:
        due_days = round(interval * ans_mult)
    due_days = max(1, min(MAX_INTERVAL, int(due_days)))
    due = add_days(due_days)
    return dict(ease=round(ease, 3), interval=interval, repetitions=step["repetitions"],
                lapses=step["lapses"], status=step["status"], due=due,
                ans_streak=ans_streak, due_days=due_days, answer_mult=ans_mult)

# 掌握度分桶（用于总览统计），基于 interval
def mastery_bucket(interval):
    if interval <= 0:
        return "学习中"
    if interval < 7:
        return "初记"
    if interval < 21:
        return "短期"
    if interval < 60:
        return "长期"
    return "稳固"
