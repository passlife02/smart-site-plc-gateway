"""MQTT 协议单测：变长长度编码、主题匹配、Broker 路由、客户端断线缓存。"""

import json
import socket
import time
import unittest

from gateway import mqtt


class TestRemainingLength(unittest.TestCase):
    def test_boundaries(self):
        cases = {0: b"\x00", 127: b"\x7f", 128: b"\x80\x01",
                 16383: b"\xff\x7f", 16384: b"\x80\x80\x01",
                 2097151: b"\xff\xff\x7f", 2097152: b"\x80\x80\x80\x01",
                 268435455: b"\xff\xff\xff\x7f"}
        for value, expect in cases.items():
            self.assertEqual(mqtt.encode_length(value), expect, f"{value} 编码错")
            got, pos = mqtt.decode_length(expect, 0)
            self.assertEqual(got, value, f"{value} 解码错")
            self.assertEqual(pos, len(expect))

    def test_out_of_range(self):
        with self.assertRaises(mqtt.MQTTError):
            mqtt.encode_length(268435456)

    def test_truncated(self):
        with self.assertRaises(mqtt.MQTTError):
            mqtt.decode_length(b"\x80", 0)


class TestTopicMatch(unittest.TestCase):
    def test_exact(self):
        self.assertTrue(mqtt.topic_matches("a/b/c", "a/b/c"))
        self.assertFalse(mqtt.topic_matches("a/b/c", "a/b/d"))

    def test_single_level(self):
        self.assertTrue(mqtt.topic_matches("a/+/c", "a/b/c"))
        self.assertFalse(mqtt.topic_matches("a/+/c", "a/b/d/e"))
        self.assertFalse(mqtt.topic_matches("a/+", "a"))

    def test_multi_level(self):
        self.assertTrue(mqtt.topic_matches("a/#", "a"))
        self.assertTrue(mqtt.topic_matches("a/#", "a/b/c/d"))
        self.assertTrue(mqtt.topic_matches("#", "any/thing"))

    def test_wrong_depth(self):
        self.assertFalse(mqtt.topic_matches("a/b", "a/b/c"))


def _dead_port() -> int:
    """占一个端口再放掉，拿到一个几乎肯定没人监听的端口。"""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class TestBrokerClient(unittest.TestCase):
    def setUp(self):
        self.broker = mqtt.Broker(port=0)
        self.broker.start()
        self.port = self.broker.port
        self.clients = []

    def tearDown(self):
        for c in self.clients:
            c.stop()
        self.broker.stop()

    def _client(self, cid, **kw):
        c = mqtt.Client(cid, port=self.port, **kw)
        self.clients.append(c)
        return c

    def test_pub_sub(self):
        got = []
        sub = self._client("sub")
        self.assertTrue(sub.connect())
        sub.subscribe("site/+/uplink", handler=lambda m: got.append(m.text()))
        sub.start()
        time.sleep(0.2)

        pub = self._client("pub")
        pub.connect()
        pub.publish("site/hf-01/uplink", json.dumps({"v": 1}))
        time.sleep(0.4)
        self.assertEqual(len(got), 1)
        self.assertEqual(json.loads(got[0])["v"], 1)

    def test_retained_replayed(self):
        pub = self._client("pub")
        pub.connect()
        pub.publish("site/x/status/online", '{"online":true}', retain=True)
        time.sleep(0.2)

        got = []
        sub = self._client("late")
        sub.connect()
        sub.subscribe("site/x/status/#", handler=lambda m: got.append(m.text()))
        sub.start()
        time.sleep(0.4)
        # 后订阅的人一上来就应该拿到最后的状态
        self.assertEqual(len(got), 1)

    def test_no_match_no_delivery(self):
        got = []
        sub = self._client("sub")
        sub.connect()
        sub.subscribe("site/a/#", handler=lambda m: got.append(m.topic))
        sub.start()
        time.sleep(0.2)
        pub = self._client("pub")
        pub.connect()
        pub.publish("other/b", "x")
        time.sleep(0.3)
        self.assertEqual(got, [])

    def test_offline_buffer_and_flush(self):
        # 先指向一个没人监听的端口，制造真正的断网
        dead = _dead_port()
        c = mqtt.Client("gw", port=dead, max_pending=10)
        self.clients.append(c)
        ok = c.publish("site/a/uplink", "x")
        self.assertFalse(ok)
        self.assertEqual(c.stats["buffered"], 1)
        # 端口改回真实 Broker，连上后应自动补发
        c.port = self.port
        self.assertTrue(c.connect())
        self.assertEqual(c.stats["buffered"], 0)
        self.assertEqual(c.stats["sent"], 1)

    def test_buffer_disabled(self):
        dead = _dead_port()
        c = mqtt.Client("gw2", port=dead, max_pending=0)
        self.clients.append(c)
        c.publish("site/a/uplink", "x")
        self.assertEqual(c.stats["dropped"], 1)
        self.assertEqual(c.stats["buffered"], 0)

    def test_connect_refused(self):
        c = mqtt.Client("bad", port=1)      # 没有服务在监听
        self.assertFalse(c.connect())

    def test_broker_stats(self):
        pub = self._client("pub")
        pub.connect()
        pub.publish("a/b", "1")
        time.sleep(0.2)
        self.assertGreaterEqual(self.broker.stats["published"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
