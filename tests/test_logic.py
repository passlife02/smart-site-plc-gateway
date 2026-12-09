"""PLC 逻辑镜像的单测：滤波、报警回差、联锁。

这三个 FB 在 TIA 里和 plc/*.scl 一一对应，
所以这里的断言就是「FAT 单机测试」的一部分。
"""

import unittest

from gateway.plc_logic import Alarm, FirstOrderFilter, TowerCrane


class TestFilter(unittest.TestCase):
    def test_first_sample_adopted(self):
        f = FirstOrderFilter(0.25)
        # 上电首采样直接采用，不能从 0 慢慢爬
        self.assertEqual(f.step(20.0), 20.0)

    def test_converges(self):
        f = FirstOrderFilter(0.25)
        f.step(0.0)
        for _ in range(60):
            y = f.step(100.0)
        self.assertAlmostEqual(y, 100.0, delta=0.5)

    def test_smoothing_suppresses_spike(self):
        f = FirstOrderFilter(0.25)
        for _ in range(30):
            f.step(20.0)
        y = f.step(80.0)
        # 一个尖峰不能让输出跟着跳到 80，否则报警会误动作
        self.assertLess(y, 40.0)

    def test_k_bounds(self):
        with self.assertRaises(ValueError):
            FirstOrderFilter(0.0)
        with self.assertRaises(ValueError):
            FirstOrderFilter(1.5)

    def test_reset(self):
        f = FirstOrderFilter(0.5)
        f.step(10.0)
        f.reset()
        self.assertIsNone(f.value)


class TestAlarm(unittest.TestCase):
    def test_delay_required(self):
        a = Alarm("t", hi=50.0, hysteresis=1.0, delay_s=1.0)
        # 第一次超限还不报，要维持到延时结束
        self.assertFalse(a.evaluate(60.0, now=0.0))
        self.assertFalse(a.evaluate(60.0, now=0.5))
        self.assertTrue(a.evaluate(60.0, now=1.0))

    def test_transient_spike_filtered(self):
        a = Alarm("t", hi=50.0, hysteresis=1.0, delay_s=1.0)
        a.evaluate(60.0, now=0.0)
        # 0.5s 后回落 → 尖峰被滤掉，不应报警
        self.assertFalse(a.evaluate(30.0, now=0.5))

    def test_hysteresis_holds(self):
        a = Alarm("t", hi=50.0, hysteresis=2.0, delay_s=0.0)
        self.assertTrue(a.evaluate(55.0, now=0.0))
        # 回落到 49 仍在回差区内（>48），保持报警，避免阈值附近抖动
        self.assertTrue(a.evaluate(49.0, now=1.0))
        # 掉到 47 才解除
        self.assertFalse(a.evaluate(47.0, now=2.0))

    def test_low_limit(self):
        a = Alarm("v", lo=340.0, hysteresis=5.0, delay_s=0.0)
        self.assertTrue(a.evaluate(300.0, now=0.0))
        self.assertFalse(a.evaluate(380.0, now=1.0))


class TestTowerCrane(unittest.TestCase):
    def test_all_normal(self):
        c = TowerCrane()
        out = c.evaluate(wind=5.0, torque=50.0, load=2.0)
        self.assertTrue(out["hoist_enable"])
        self.assertTrue(out["trolley_enable"])
        self.assertEqual(c.interlocks, [])

    def test_wind_blocks_hoist_only(self):
        c = TowerCrane()
        out = c.evaluate(wind=14.0, torque=50.0, load=2.0)
        self.assertFalse(out["hoist_enable"])
        self.assertTrue(out["trolley_enable"])
        self.assertEqual(len(c.interlocks), 1)
        self.assertIn("风速联锁", c.interlocks[0].name)
        self.assertIn("14.0", c.interlocks[0].reason)

    def test_torque_blocks_both(self):
        c = TowerCrane()
        out = c.evaluate(wind=5.0, torque=120.0, load=2.0)
        self.assertFalse(out["hoist_enable"])
        self.assertFalse(out["trolley_enable"])

    def test_overload(self):
        c = TowerCrane()
        out = c.evaluate(wind=5.0, torque=50.0, load=7.5)
        self.assertFalse(out["hoist_enable"])
        self.assertIn("超载联锁", c.interlocks[0].name)

    def test_multiple_interlocks(self):
        c = TowerCrane()
        out = c.evaluate(wind=20.0, torque=130.0, load=8.0)
        self.assertFalse(out["hoist_enable"])
        self.assertFalse(out["trolley_enable"])
        self.assertGreaterEqual(len(c.interlocks), 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
