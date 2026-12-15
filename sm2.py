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

def grade_state(state, grade, pacing="std", intervals=None):
    """state: dict(ease,interval,repetitions,lapses,status). grade in {1,3,4,5}。
    返回新的 dict 含 due。interval 单位=天。intervals 可覆盖四档首次复习天数。"""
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
        # SM-2 ease 更新
        ease = ease + (0.1 - (5 - grade) * (0.08 + (5 - grade) * 0.02))
        if ease < 1.3:
            ease = 1.3
        status = "review" if reps >= 2 else "learning"

    # 今日题目今日不复习：即便评为「忘记」(interval=0)，到期日也排到明天，
    # 不让当天做过的题立刻回到「今日待复习」与复习池里（想重做请走「错题重练」）。
    due = add_days(max(1, interval))
    return dict(ease=round(ease, 3), interval=interval, repetitions=reps,
                lapses=lapses, status=status, due=due)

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
