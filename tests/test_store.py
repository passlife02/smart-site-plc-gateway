import os
import shutil
import time
import unittest

# 用仓库内的临时目录：系统 temp 在沙箱下可能不可写
_TMPROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".tmp")

from gateway.poller import Reading, Snapshot
from gateway.store import Store


def _snap(ts=None, alarms=None):
    ts = ts or time.time()
    return Snapshot(
        ts=ts,
        readings=[Reading(1, "温湿度", "环境监测区", "temp", "环境温度", "℃",
                          raw=225, eng=22.5, filtered=22.5, area_slug="env")],
        alarms=alarms or [],
        stats={"cycle": 1, "errors": 0, "cost_ms": 12.0},
    )


class TestStore(unittest.TestCase):
    def setUp(self):
        os.makedirs(_TMPROOT, exist_ok=True)
        # 不用 mkdtemp：Windows 下它建出来的目录 ACL 不允许再写入
        _seq = getattr(TestStore, "_seq", 0) + 1
        TestStore._seq = _seq
        self.dir = os.path.join(_TMPROOT, f"case{_seq}")
        os.makedirs(self.dir, exist_ok=True)
        self.path = os.path.join(self.dir, "t.db")
        self.st = Store(self.path)

    def tearDown(self):
        self.st.close()
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_snapshot_round_trip(self):
        self.st.save_snapshot(_snap())
        latest = self.st.latest()
        self.assertIsNotNone(latest)
        self.assertIn("temp", latest["points"])
        self.assertEqual(latest["points"]["temp"]["value"], 22.5)

    def test_history(self):
        for i in range(5):
            self.st.save_snapshot(_snap(ts=1000 + i))
        rows = self.st.history("temp", limit=10)
        self.assertEqual(len(rows), 5)
        # 返回按时间正序，方便直接画曲线
        self.assertLess(rows[0][0], rows[-1][0])

    def test_alarm_log(self):
        self.st.save_snapshot(_snap(alarms=["temp 越限"]))
        rows = self.st.alarms()
        self.assertEqual(len(rows), 1)
        self.assertIn("越限", rows[0][1])

    def test_spool(self):
        self.st.spool_add("site/a/uplink", '{"v":1}')
        self.st.spool_add("site/a/uplink", '{"v":2}')
        self.assertEqual(self.st.spool_size(), 2)

        rows = self.st.spool_pop()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0][2], '{"v":1}')

        self.st.spool_ack([rows[0][0]])
        self.assertEqual(self.st.spool_size(), 1)

    def test_spool_fail_keeps_row(self):
        self.st.spool_add("t", "p")
        rows = self.st.spool_pop()
        self.st.spool_fail([rows[0][0]])
        self.assertEqual(self.st.spool_size(), 1)
        # 重试次数被累加，便于发现一直发不出去的消息
        tries = self.st.conn.execute("SELECT tries FROM spool").fetchone()[0]
        self.assertEqual(tries, 1)

    def test_purge(self):
        self.st.save_snapshot(_snap(ts=time.time() - 10 * 86400))
        self.st.save_snapshot(_snap())
        self.st.purge(keep_days=7)
        self.assertEqual(len(self.st.history("temp", 100)), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
