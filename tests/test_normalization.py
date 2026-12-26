"""Policy, attenuation-only gain rule and decisions (ADR 0022, spec 7.3, A13, SP-22). Pure: no audio, no subprocess."""
import itertools
import math
import unittest

from cue.loudness import Kind, Measurement
from cue.normalization import (GainDecision, GainPlan, GainState, NormalizationPolicy, compute_gain, decide,
                               is_number)

D = 'a' * 64
P = NormalizationPolicy(True, -18.0, -2.0)


def valid(lufs, tp):
    return Measurement(Kind.VALID, D, lufs, tp, 10.0, tool='ffmpeg 7')


class GainRule(unittest.TestCase):
    def test_the_three_required_examples(self):
        self.assertEqual(compute_gain(-12, -0.5, P), -6.0)        # loudness is the stricter limit
        self.assertEqual(compute_gain(-23, -5, P), 0.0)           # quiet material is never amplified
        self.assertEqual(compute_gain(-20, -0.5, P), -1.5)        # the peak ceiling is the stricter limit

    def test_the_stricter_constraint_wins_and_exact_boundaries_need_no_gain(self):
        self.assertEqual(compute_gain(-18, -2, P), 0.0)           # exactly on both limits
        self.assertEqual(compute_gain(-18.0, -1.0, P), -1.0)      # loudness fine, peak over by 1 dB
        self.assertEqual(compute_gain(-15, -10, P), -3.0)         # peak fine, loudness over by 3 LU
        self.assertEqual(compute_gain(-12.4, -3.0, P), -5.6)      # float noise must not move the grid

    def test_never_positive_over_a_wide_sweep_of_valid_inputs_and_policies(self):
        lufs = [-69.9, -60, -40, -23, -18, -14, -6, 0, 6, 29.9]
        peaks = [-100, -40, -10, -2, -1, 0, 0.5, 3, 29]
        targets = [-50, -30, -23, -18, -14, -1, 0]
        ceilings = [-20, -6, -2, -1, 0]
        n = 0
        for m, t, tg, c in itertools.product(lufs, peaks, targets, ceilings):
            try:
                g = compute_gain(m, t, NormalizationPolicy(True, tg, c))
            except ValueError:
                continue                                           # only the documented -60 dB limit may refuse
            n += 1
            self.assertLessEqual(g, 0.0, (m, t, tg, c))
            self.assertNotEqual(repr(g), '-0.0')
            if g < 0:                                              # applied attenuation satisfies BOTH limits
                self.assertLessEqual(m + g, tg + 1e-6, (m, t, tg, c))
                self.assertLessEqual(t + g, c + 1e-6, (m, t, tg, c))
        self.assertGreater(n, 1000)

    def test_rounding_goes_toward_more_attenuation_never_over_the_ceiling(self):
        g = compute_gain(-18, -0.123, P)                           # raw -1.877: must not round up to -1.87
        self.assertEqual(g, -1.88)
        self.assertLessEqual(-0.123 + g, -2.0 + 1e-9)

    def test_invalid_numbers_are_rejected_never_coerced(self):
        for bad in (math.nan, math.inf, -math.inf, True, False, None, '−12', '-12', [], -70.0, -70.5, 31, 1e308):
            with self.assertRaises(ValueError, msg=repr(bad)):
                compute_gain(bad, -3, P)
        for bad in (math.nan, math.inf, -math.inf, True, None, '-3', -300, 31):
            with self.assertRaises(ValueError, msg=repr(bad)):
                compute_gain(-20, bad, P)

    def test_excessive_attenuation_is_refused_rather_than_applied(self):
        with self.assertRaises(ValueError):
            compute_gain(29, 29, NormalizationPolicy(True, -50, -20))

    def test_is_number_excludes_booleans_and_non_finite(self):
        self.assertTrue(is_number(1) and is_number(-0.5))
        self.assertFalse(any(is_number(x) for x in (True, math.nan, math.inf, None, 'x')))

    def test_stereo_balance_is_preserved_because_there_is_exactly_one_gain(self):
        # SP-22: a decision carries ONE scalar; applying it to both channels multiplies their ratio by 1.
        d = decide('x.wav', valid(-12, -0.5), P)
        self.assertIsInstance(d.gain_db, float)
        left, right = 10 ** (-20 / 20), 10 ** (-30 / 20)
        k = 10 ** (d.gain_db / 20)
        self.assertAlmostEqual(20 * math.log10((left * k) / (right * k)), 10.0, places=9)


class PolicyValidation(unittest.TestCase):
    def test_defaults_are_disabled_and_exploratory_values(self):
        p = NormalizationPolicy()
        self.assertFalse(p.enabled)
        self.assertEqual((p.target_lufs, p.true_peak_ceiling_dbtp, p.bypass), (-18.0, -2.0, ()))
        self.assertEqual(p.problems(), [])
        self.assertEqual(p.revision, 'off')

    def test_invalid_values_are_all_reported(self):
        for kw in ({'enabled': 1}, {'enabled': 'yes'}, {'target_lufs': 1.0}, {'target_lufs': -51}, {'target_lufs': math.nan},
                   {'target_lufs': True}, {'target_lufs': '-18'}, {'true_peak_ceiling_dbtp': 0.5},
                   {'true_peak_ceiling_dbtp': -25}, {'true_peak_ceiling_dbtp': math.inf},
                   {'bypass': ('a/b.wav',)}, {'bypass': ('',)}, {'bypass': (' a.wav',)}, {'bypass': ('a.wav', 'a.wav')},
                   {'bypass': ('..',)}, {'bypass': ['a.wav']}, {'bypass': (5,)}):
            self.assertTrue(NormalizationPolicy(**{'enabled': True, **kw}).problems(), kw)

    def test_revision_identifies_everything_that_changes_a_decision(self):
        base = NormalizationPolicy(True, -18, -2).revision
        self.assertTrue(base.startswith('n1-'))
        self.assertEqual(base, NormalizationPolicy(True, -18.0, -2.0).revision)
        self.assertNotEqual(base, NormalizationPolicy(True, -19, -2).revision)
        self.assertNotEqual(base, NormalizationPolicy(True, -18, -3).revision)
        self.assertNotEqual(base, NormalizationPolicy(True, -18, -2, ('a.wav',)).revision)
        self.assertEqual(NormalizationPolicy(True, -18, -2, ('b.wav', 'a.wav')).revision,
                         NormalizationPolicy(True, -18, -2, ('a.wav', 'b.wav')).revision)
        self.assertEqual(NormalizationPolicy(False, -30, -9).revision, 'off')


class Decisions(unittest.TestCase):
    def test_disabled_policy_is_unity_and_claims_nothing(self):
        d = decide('a.wav', valid(-5, 0), NormalizationPolicy(False))
        self.assertEqual((d.state, d.gain_db, d.playable, d.ceiling_verified), (GainState.DISABLED, 0.0, True, False))
        self.assertIsNone(d.lufs)

    def test_valid_loud_quiet_and_compliant(self):
        a = decide('a.wav', valid(-12, -0.5), P)
        self.assertEqual((a.state, a.gain_db, a.ceiling_verified, a.lufs, a.true_peak_dbtp, a.digest, a.tool),
                         (GainState.APPLIED, -6.0, True, -12, -0.5, D, 'ffmpeg 7'))
        q = decide('q.wav', valid(-23, -5), P)
        self.assertEqual((q.state, q.gain_db, q.ceiling_verified), (GainState.UNITY, 0.0, True))
        self.assertTrue(a.playable and q.playable)
        self.assertEqual(a.policy_revision, P.revision)

    def test_unmeasurable_failed_and_missing_never_become_unity_or_numbers(self):
        for kind, state in ((Kind.UNMEASURABLE, GainState.UNMEASURABLE), (Kind.UNSUPPORTED, GainState.FAILED),
                            (Kind.INVALID, GainState.FAILED), (Kind.FAILED, GainState.FAILED),
                            (Kind.TIMEOUT, GainState.FAILED), (Kind.CANCELLED, GainState.FAILED),
                            (Kind.DEFERRED, GainState.FAILED)):
            d = decide('x.wav', Measurement(kind, D, reason='why', tool='t'), P)
            self.assertEqual(d.state, state, kind)
            self.assertFalse(d.playable, kind)
            self.assertFalse(d.ceiling_verified, kind)
            self.assertIsNone(d.lufs)
        m = decide('x.wav', None, P)
        self.assertEqual((m.state, m.playable), (GainState.MISSING, False))

    def test_bypass_is_deliberate_visible_and_never_claims_the_ceiling_is_verified(self):
        p = NormalizationPolicy(True, -18, -2, ('loud.wav',))
        d = decide('loud.wav', valid(-5, 0), p)        # even with a measurement available: bypass wins, unity
        self.assertEqual((d.state, d.gain_db, d.playable, d.ceiling_verified), (GainState.BYPASSED, 0.0, True, False))
        self.assertIn('bypass', d.reason)
        self.assertIsNone(d.lufs)                       # nothing claimed about the level

    def test_a_decision_can_never_be_positive_or_carry_gain_unless_applied(self):
        for bad in (0.5, math.nan, math.inf):
            with self.assertRaises(ValueError):
                GainDecision('a.wav', GainState.APPLIED, bad)
        with self.assertRaises(ValueError):
            GainDecision('a.wav', GainState.UNITY, -1.0)

    def test_measurement_model_rejects_unknown_values_dressed_as_numbers(self):
        for kw in ({'lufs': -70.0, 'true_peak_dbtp': -3}, {'lufs': math.nan, 'true_peak_dbtp': -3},
                   {'lufs': -20, 'true_peak_dbtp': math.inf}, {'lufs': None, 'true_peak_dbtp': -3},
                   {'lufs': -20, 'true_peak_dbtp': None}):
            with self.assertRaises(ValueError):
                Measurement(Kind.VALID, D, **kw)
        for kind in (Kind.UNMEASURABLE, Kind.FAILED, Kind.TIMEOUT, Kind.CANCELLED, Kind.DEFERRED, Kind.INVALID,
                     Kind.UNSUPPORTED):
            with self.assertRaises(ValueError):
                Measurement(kind, D, lufs=0.0, true_peak_dbtp=0.0)    # a zero is not "unknown"

    def test_policy_change_rederives_from_the_same_measurement(self):
        m = valid(-12, -0.5)
        self.assertEqual(decide('a.wav', m, NormalizationPolicy(True, -18, -2)).gain_db, -6.0)
        self.assertEqual(decide('a.wav', m, NormalizationPolicy(True, -14, -2)).gain_db, -2.0)
        self.assertEqual(decide('a.wav', m, NormalizationPolicy(True, -14, 0)).gain_db, -2.0)
        self.assertEqual(decide('a.wav', m, NormalizationPolicy(True, 0, 0)).gain_db, 0.0)   # quiet vs 0 LUFS: no boost


class Plans(unittest.TestCase):
    def test_plan_satisfaction_completeness_and_refusal_text(self):
        ok = decide('a.wav', valid(-12, -0.5), P)
        bad = decide('s.wav', Measurement(Kind.UNMEASURABLE, D, reason='silent', tool='t'), P)
        miss = decide('m.wav', None, P)
        plan = GainPlan('id', P.revision, (ok, bad, miss))
        self.assertFalse(plan.satisfied)
        self.assertFalse(plan.complete)
        self.assertEqual([d.filename for d in plan.blocked()], ['s.wav', 'm.wav'])
        self.assertIn('s.wav: unmeasurable (silent)', plan.refusal())
        self.assertIs(plan.for_file('a.wav'), ok)
        self.assertIsNone(plan.for_file('nope.wav'))
        good = GainPlan('id', P.revision, (ok,))
        self.assertTrue(good.satisfied and good.complete)
        self.assertTrue(GainPlan('id', P.revision, (bad,)).complete)      # analysed and refused is complete


if __name__ == '__main__':
    unittest.main()
