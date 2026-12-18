"""记忆曲线四档的顺序约束 + 客观对错倍率（只作用于 due，不写回 interval）。

上半部分：线上反馈「复习里点『困难』，下次复习天数却比『一般』更远」——早期
GROW_FACTOR 里困难(3)=1.2 > 一般(4)=1.0，乘上 ease 之后困难档反而拉得更长，
难题被越推越远。这里把「困难 < 一般 < 熟悉」锁成回归测试，避免以后调曲线又调反。

下半部分（2026-12-18 复习间隔奖惩）：选项答对拉长到期日、答错缩短、没选不变；
interval 必须始终是纯 SM-2 值（倍率不写回，否则复利增长会污染掌握度分桶与
「逾期天数 ÷ 间隔」的排序分母），答错还要把虚高的 interval 收回到 due 以内。
"""

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.migration import sm2  # noqa: E402


GRADES = (1, 3, 4, 5)
CUSTOM = {"again": 2, "hard": 1, "good": 3, "easy": 5}


def intervals(state, pacing="std", cfg=CUSTOM):
    return {g: sm2.grade_state(state, g, pacing, cfg)["interval"] for g in GRADES}


class GradeOrderTest(unittest.TestCase):
    def test_hard_never_longer_than_good(self):
        """困难档在任何 ease / 间隔 / 次数 / 节奏下都不能长过一般档。"""
        for pacing in ("tight", "std", "loose"):
            for step in range(0, 20):
                ease = round(1.3 + step * 0.1, 2)
                for interval in range(0, 61):
                    for reps in (0, 1, 2, 3, 5, 9):
                        state = {"ease": ease, "interval": interval,
                                 "repetitions": reps, "lapses": 0, "status": "review"}
                        got = intervals(state, pacing)
                        with self.subTest(pacing=pacing, ease=ease, interval=interval, reps=reps):
                            self.assertLessEqual(got[3], got[4])
                            self.assertLessEqual(got[4], got[5])

    def test_hard_is_meaningfully_shorter_after_mature_review(self):
        """间隔已经拉长的题，改评困难必须明显提前，而不是继续往后推。"""
        state = {"ease": 2.5, "interval": 12, "repetitions": 3, "lapses": 0, "status": "review"}
        got = intervals(state)
        self.assertLess(got[3], got[4])
        self.assertGreaterEqual(got[3], 1)

    def test_forgot_stays_shortest(self):
        state = {"ease": 2.5, "interval": 20, "repetitions": 4, "lapses": 1, "status": "review"}
        got = intervals(state)
        self.assertEqual(got[1], CUSTOM["again"])
        self.assertLessEqual(got[1], got[3])

    def test_first_rating_uses_configured_days(self):
        fresh = {"ease": 2.5, "interval": 0, "repetitions": 0, "lapses": 0, "status": "new"}
        self.assertEqual(intervals(fresh)[3], CUSTOM["hard"])
        self.assertEqual(intervals(fresh)[4], CUSTOM["good"])
        self.assertEqual(intervals(fresh)[5], CUSTOM["easy"])

    def test_due_is_never_today(self):
        """今日题目今日不复习：任何档位的到期日都至少是明天。"""
        for grade in GRADES:
            got = sm2.grade_state({"ease": 2.5, "interval": 3, "repetitions": 2}, grade)
            self.assertGreater(got["interval"], 0)
            self.assertTrue(got["due"] > sm2.add_days(0))

    def test_inverted_custom_days_are_normalized(self):
        """用户在设置里把四档填反（困难 9 / 一般 3 / 熟悉 4）也要按顺序生效。"""
        broken = {"again": 1, "hard": 9, "good": 3, "easy": 4}
        for reps in (0, 1, 2, 4):
            for interval in (0, 2, 9):
                state = {"ease": 2.5, "interval": interval, "repetitions": reps,
                         "lapses": 0, "status": "review"}
                got = intervals(state, "std", broken)
                with self.subTest(reps=reps, interval=interval):
                    self.assertLessEqual(got[3], got[4])
                    self.assertLessEqual(got[4], got[5])


MATURE = {"ease": 2.5, "interval": 10, "repetitions": 2, "lapses": 0, "status": "review"}


class AnswerStreakTest(unittest.TestCase):
    """带符号连击：答对正累加（负数归 1）、答错负累减（正数归 -1）、没作答原样不动。"""

    def test_right_accumulates_and_flips_from_negative(self):
        self.assertEqual(sm2.streak_after(0, True), (1, 1))
        self.assertEqual(sm2.streak_after(2, True), (3, 3))
        # 之前连错（-3），答对一次从 1 重新起算，不做 +1 递减
        self.assertEqual(sm2.streak_after(-3, True), (1, 1))

    def test_wrong_accumulates_and_flips_from_positive(self):
        self.assertEqual(sm2.streak_after(0, False), (-1, 1))
        self.assertEqual(sm2.streak_after(-2, False), (-3, 3))
        # 之前连对（+4），答错一次从 -1 重新起算
        self.assertEqual(sm2.streak_after(4, False), (-1, 1))

    def test_none_keeps_streak_untouched(self):
        for s in (-5, -1, 0, 3, 9):
            self.assertEqual(sm2.streak_after(s, None), (s, abs(s)))

    def test_grade_state_reports_streak(self):
        got = sm2.grade_state(MATURE, 4, "std", None, answer=True, streak=0)
        self.assertEqual(got["ans_streak"], 1)
        got = sm2.grade_state(MATURE, 4, "std", None, answer=False, streak=0)
        self.assertEqual(got["ans_streak"], -1)
        # 没选选项时连击保持原值，不受本次自评影响
        got = sm2.grade_state(MATURE, 4, "std", None, answer=None, streak=3)
        self.assertEqual(got["ans_streak"], 3)


class AnswerMultiplierTest(unittest.TestCase):
    """倍率档位：连对越多次越温和、连错越多次越狠，没作答恒为 1.0。"""

    def test_right_multiplier_decays_with_streak(self):
        self.assertAlmostEqual(sm2.answer_multiplier(True, 0), 1.25)
        self.assertAlmostEqual(sm2.answer_multiplier(True, 1), 1.15)
        self.assertAlmostEqual(sm2.answer_multiplier(True, 2), 1.08)
        # 连对 3 次以上一律 1.05，不再继续叠乘
        for s in (3, 4, 10):
            self.assertAlmostEqual(sm2.answer_multiplier(True, s), 1.05)

    def test_wrong_multiplier_tightens_with_streak(self):
        self.assertAlmostEqual(sm2.answer_multiplier(False, 0), 0.60)
        for s in (-1, -2, -5):
            self.assertAlmostEqual(sm2.answer_multiplier(False, s), 0.50)

    def test_none_multiplier_is_identity(self):
        for s in (-3, 0, 5):
            self.assertAlmostEqual(sm2.answer_multiplier(None, s), 1.0)


class AnswerAffectsDueNotIntervalTest(unittest.TestCase):
    """核心约束：客观对错只改 due_days，interval 始终是纯 SM-2 值。"""

    def test_interval_identical_regardless_of_answer(self):
        """同一 state + 同一档位，无论答对答错没选，interval 都一致（答错档另有收回，见下）。"""
        for grade in (4, 5):
            base = sm2.grade_state(MATURE, grade, "std", None, answer=None, streak=0)
            right = sm2.grade_state(MATURE, grade, "std", None, answer=True, streak=0)
            self.assertEqual(right["interval"], base["interval"])
            self.assertGreater(right["due_days"], base["due_days"])

    def test_right_extends_due(self):
        base = sm2.grade_state(MATURE, 4, "std", None, answer=None)
        right = sm2.grade_state(MATURE, 4, "std", None, answer=True)
        self.assertEqual(right["due_days"], round(base["interval"] * 1.25))

    def test_none_keeps_due_equal_to_interval(self):
        base = sm2.grade_state(MATURE, 4, "std", None, answer=None, streak=0)
        self.assertEqual(base["due_days"], base["interval"])
        # 连击无论多少，倍率都是 1.0，due 仍等于 interval
        got = sm2.grade_state(MATURE, 4, "std", None, answer=None, streak=-4)
        self.assertEqual(got["due_days"], got["interval"])

    def test_wrong_shrinks_due_and_pulls_interval_down(self):
        """答错：due 从「原本的间隔」打折起算，且 interval 收回到 due 以内。

        否则会出现「interval=195 却 36 天就复习」的错位，把掌握度分桶与
        「逾期天数 ÷ 间隔」的排序分母一起带偏。"""
        for grade in (3, 4, 5):
            got = sm2.grade_state(MATURE, grade, "std", None, answer=False, streak=0)
            with self.subTest(grade=grade):
                self.assertEqual(got["due_days"], round(MATURE["interval"] * 0.60))
                self.assertLessEqual(got["interval"], got["due_days"])
                self.assertLessEqual(got["interval"], MATURE["interval"])

    def test_wrong_never_pushes_due_beyond_original(self):
        """无论连对多少次，答错一次都必须把到期日拉回原间隔以内（连击被 -1 重置）。"""
        for streak in (0, 5, 20):
            got = sm2.grade_state(MATURE, 5, "std", None, answer=False, streak=streak)
            with self.subTest(streak=streak):
                self.assertLessEqual(got["due_days"], MATURE["interval"])

    def test_wrong_ease_penalty_only_when_grade_low(self):
        """答错额外扣 ease 只发生在 grade<3；grade>=3 答错不加 ease 也不额外扣。"""
        low = sm2.grade_state(MATURE, 1, "std", None, answer=False, streak=0)
        self.assertAlmostEqual(low["ease"], round(MATURE["ease"] - sm2.ANSWER_WRONG_EASE_PENALTY, 3))
        high = sm2.grade_state(MATURE, 5, "std", None, answer=False, streak=0)
        self.assertAlmostEqual(high["ease"], MATURE["ease"])


class MaxIntervalTest(unittest.TestCase):
    """365 天双重封顶：interval 出口与 due_days 出口都收紧。"""

    def test_interval_capped(self):
        huge = {"ease": 3.0, "interval": 900, "repetitions": 12, "lapses": 0, "status": "review"}
        got = sm2.grade_state(huge, 5, "loose", None, answer=None)
        self.assertLessEqual(got["interval"], sm2.MAX_INTERVAL)

    def test_due_days_capped_on_right_answer(self):
        huge = {"ease": 3.0, "interval": 900, "repetitions": 12, "lapses": 0, "status": "review"}
        got = sm2.grade_state(huge, 5, "loose", None, answer=True, streak=0)
        self.assertLessEqual(got["due_days"], sm2.MAX_INTERVAL)

    def test_due_days_never_below_one(self):
        """任何组合下到期日至少 1 天（今日题目今日不复习）。"""
        states = [
            {"ease": 1.3, "interval": 1, "repetitions": 0, "lapses": 3, "status": "learning"},
            {"ease": 2.5, "interval": 10, "repetitions": 2, "lapses": 0, "status": "review"},
        ]
        for state in states:
            for grade in GRADES:
                for answer in (None, True, False):
                    for streak in (-2, 0, 4):
                        got = sm2.grade_state(state, grade, "tight", None, answer=answer, streak=streak)
                        with self.subTest(grade=grade, answer=answer, streak=streak):
                            self.assertGreaterEqual(got["due_days"], 1)
                            self.assertGreaterEqual(got["interval"], 1)


if __name__ == "__main__":
    unittest.main()
