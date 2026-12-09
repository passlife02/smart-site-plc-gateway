"""采集层单测：真实 TCP 往返、工程量换算、滤波、报警、联锁。"""

import time
import unittest

from gateway.devices import SLAVES, point_summary
from gateway.poller import Poller
from gateway.simulator import SimFarm


class TestDevices(unittest.TestCase):
    def test_point_summary(self):
        s = point_summary()
        self.assertEqual(s["total"], s["DI"] + s["DO"] + s["AI"])
        self.assertEqual(len(SLAVES), 6)

    def test_units_unique(self):
        units = [s.unit for s in SLAVES]
        self.assertEqual(len(units), len(set(units)))

    def test_area_slug_ascii(self):
        for s in SLAVES:
            self.assertTrue(s.area_slug.isascii(), s.area_slug)
            self.assertNotIn("/", s.area_slug)

    def test_eng_conversion(self):
        from gateway.devices import S1
        temp = S1.analogs[0]
        self.assertAlmostEqual(temp.raw_to_eng(225), 22.5, places=3)
        self.assertEqual(temp.eng_to_raw(22.5), 225)


class TestPoller(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.farm = SimFarm(base_port=16020)
        try:
            cls.farm.start()
        except OSError as e:
            raise unittest.SkipTest(f"端口不可用：{e}")
        time.sleep(0.3)
        cls.poller = Poller(base_port=16020)

    @classmethod
    def tearDownClass(cls):
        cls.farm.stop()

    def test_reads_all_points(self):
        snap = self.poller.cycle()
        self.assertEqual(len(snap.readings), point_summary()["AI"])
        self.assertTrue(all(r.valid for r in snap.readings))

    def test_values_in_range(self):
        snap = self.poller.cycle()
        for r in snap.readings:
            a = next(x for s in SLAVES for x in s.analogs if x.key == r.key)
            self.assertGreaterEqual(r.eng, a.lo - 1e-6, r.key)
            self.assertLessEqual(r.eng, a.hi + 1e-6, r.key)

    def test_filter_active(self):
        snap = self.poller.cycle()
        r = next(x for x in snap.readings if x.key == "temp")
        # 第一次采样滤波值等于原始值
        self.assertAlmostEqual(r.filtered, r.eng, places=6)

    def test_snapshot_serialisable(self):
        snap = self.poller.cycle()
        d = snap.as_dict()
        self.assertIn("points", d)
        self.assertIn("outputs", d)
        import json
        json.dumps(d, ensure_ascii=False)      # 不抛异常即合法

    def test_slave_failure_marked_invalid(self):
        self.farm.banks[3].mute = True
        snap = self.poller.cycle()
        bad = [r for r in snap.readings if not r.valid]
        self.assertGreaterEqual(len(bad), 1)
        self.assertTrue(all(r.unit == 3 for r in bad))
        self.farm.banks[3].mute = False

    def test_interlock_on_high_wind(self):
        # 把风速寄存器写成 200（20.0 m/s）。
        # 一阶滤波 K=0.25，要跑若干周期才跟上，所以这里连跑 12 次。
        bank = self.farm.banks[5]
        bank.freeze = True
        bank.holding[1] = 200
        snap = None
        for _ in range(12):
            snap = self.poller.cycle()
        self.assertFalse(snap.outputs["hoist_enable"])
        self.assertTrue(any("风速联锁" in s for s in snap.interlocks))
        bank.freeze = False


if __name__ == "__main__":
    unittest.main(verbosity=2)
