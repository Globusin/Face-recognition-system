"""Регрессии экспериментального режима без камер."""
import unittest
from scripts.benchmark_stereo_motion import make_schedule
from utils.stereo.motion_measurement import recorded_pairs, select_pairs
from utils.stereo.motion_analysis import summarize


class MotionExperimentTests(unittest.TestCase):
    def test_schedule(self):
        plan=make_schedule(20,42)
        self.assertEqual(len(plan),120)
        self.assertEqual(plan,make_schedule(20,42))
        self.assertEqual(plan.count('slow_turn_left'),10)
        self.assertEqual(plan.count('fast_turn_right'),10)

    def test_recorded_pairing_and_selection(self):
        streams={role:[dict(sequence=i+1,timestamp_ns=i*100_000_000+offset)
                       for i in range(10)]
                 for role,offset in [('primary',0),('secondary',5_000_000)]}
        pairs=recorded_pairs(streams,10)
        self.assertEqual(len(pairs),10)
        self.assertEqual(pairs[0].delta_ms,5)
        selected=list(select_pairs(pairs,0,1,5))
        self.assertEqual(len(selected),5)
        self.assertEqual(len({p.number for _,p in selected}),5)
        self.assertEqual(list(select_pairs([],0,1,2)),[(250_000_000,None),(750_000_000,None)])

    def test_trial_weighting_and_missing_geometry(self):
        def row(trial,decision,vector=None):
            return dict(trial=trial,condition='static',decision=decision,
                        diagnostics={'vertical_errors_px':vector})
        result=summarize([row(1,'UNKNOWN',[9]*31),row(1,'UNKNOWN',[9]*31),
                          row(2,'LIVE',[1]*31),row(3,'UNKNOWN')],8)
        group=result['groups'][0]
        self.assertEqual(group['trials'],3)
        self.assertEqual(group['geometry_trials'],2)
        self.assertAlmostEqual(group['mean_unknown_fraction'],2/3)
        self.assertEqual(group['point_exceedance'][0],0.5)


if __name__=='__main__':
    unittest.main()
