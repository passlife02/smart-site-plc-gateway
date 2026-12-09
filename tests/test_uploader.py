"""上云层单测：组包格式、主题设计、断网落库、恢复补传。"""

import json
import os
import shutil
import socket
import time
import unittest

from gateway import mqtt
from gateway.poller import Reading, Snapshot
from gateway.store import Store
from gateway.uploader import Uploader

_TMPROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".tmp")


def _dead_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _snap(alarms=None):
    return Snapshot(
        ts=1700000000.0,
        readings=[
            Reading(1, "温湿度", "环境监测区", "temp", "环境温度", "℃",
                    raw=225, eng=22.5, filtered=22.5, area_slug="env"),
            Reading(4, "塔机", "塔机安全区", "load", "起吊重量", "t",
                    raw=300, eng=3.0, filtered=3.0, area_slug="tower"),
        ],
        alarms=alarms or [],
        interlocks=[],
        outputs={"hoist_enable": True, "trolley_enable": True},
        stats={"cycle": 7, "errors": 0, "cost_ms": 11.0},
    )


class TestUploader(unittest.TestCase):
    def setUp(self):
        os.makedirs(_TMPROOT, exist_ok=True)
        _seq = getattr(TestUploader, "_seq", 0) + 1
        TestUploader._seq = _seq
        self.dir = os.path.join(_TMPROOT, f"up{_seq}")
        os.makedirs(self.dir, exist_ok=True)
        self.store = Store(os.path.join(self.dir, "u.db"))
        self.clients = []
        self.broker = None

    def tearDown(self):
        for c in self.clients:
            c.stop()
        if self.broker:
            self.broker.stop()
        self.store.close()
        shutil.rmtree(self.dir, ignore_errors=True)

    def _up(self, port):
        c = mqtt.Client("gw", port=port, max_pending=0)
        self.clients.append(c)
        return Uploader(self.store, c, site="hf-01")

    def test_pack_shape(self):
        payload = json.loads(self._up(_dead_port()).pack(_snap()))
        self.assertEqual(payload["site"], "hf-01")
        self.assertEqual(payload["seq"], 7)
        # 下游按 "设备号.通道" 取点位
        self.assertIn("1.temp", payload["points"])
        self.assertEqual(payload["points"]["1.temp"]["value"] if "value" in payload["points"]["1.temp"] else payload["points"]["1.temp"]["v"], 22.5)
        self.assertEqual(payload["points"]["1.temp"]["q"], "good")
        self.assertIn("link", payload)

    def test_pack_bad_quality(self):
        snap = _snap()
        snap.readings[0].valid = False
        payload = json.loads(self._up(_dead_port()).pack(snap))
        self.assertEqual(payload["points"]["1.temp"]["q"], "bad")
        self.assertIsNone(payload["points"]["1.temp"]["v"])

    def test_topic_scheme(self):
        up = self._up(_dead_port())
        self.assertEqual(up.t_uplink(), "site/hf-01/uplink")
        self.assertEqual(up.t_point("env", "temp"), "site/hf-01/env/temp")
        self.assertEqual(up.t_alarm(), "site/hf-01/alarm")
        self.assertEqual(up.t_status(), "site/hf-01/status/online")

    def test_offline_goes_to_spool(self):
        up = self._up(_dead_port())
        ok = up.push(_snap(alarms=["temp 越限"]))
        self.assertFalse(ok)
        # 一条 uplink + 一条 alarm
        self.assertEqual(self.store.spool_size(), 2)

    def test_flush_after_reconnect(self):
        up = self._up(_dead_port())
        up.push(_snap())
        self.assertEqual(self.store.spool_size(), 1)

        self.broker = mqtt.Broker(port=0)
        self.broker.start()
        up.client.port = self.broker.port
        n = up.flush_spool()
        self.assertEqual(n, 1)
        self.assertEqual(self.store.spool_size(), 0)

    def test_online_push_persists_history(self):
        self.broker = mqtt.Broker(port=0)
        self.broker.start()
        up = self._up(self.broker.port)
        self.assertTrue(up.push(_snap()))
        self.assertEqual(self.store.spool_size(), 0)
        self.assertIsNotNone(self.store.latest())
        self.assertEqual(len(self.store.history("temp")), 1)

    def test_alarm_published(self):
        self.broker = mqtt.Broker(port=0)
        self.broker.start()
        got = []
        sub = mqtt.Client("sub", port=self.broker.port)
        self.clients.append(sub)
        sub.connect()
        sub.subscribe("site/hf-01/alarm", handler=lambda m: got.append(m.text()))
        sub.start()
        time.sleep(0.2)

        up = self._up(self.broker.port)
        up.push(_snap(alarms=["temp 越限"]))
        time.sleep(0.4)
        self.assertEqual(len(got), 1)
        self.assertIn("越限", got[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
