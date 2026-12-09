"""tests/test_web.py —— 网页看板的四个约定。

看板是只读观察者，所以测试只验证「读得对、读不到不崩」，
不去测前端渲染细节（那是浏览器的事，不是单元测试的事）。
"""

from __future__ import annotations

import json
import threading
import time
import unittest
import urllib.request
from pathlib import Path

from gateway import web

# 复用 Store 建库，保证表结构与采集进程写出来的一模一样
try:
    from gateway.store import Store
    from gateway.poller import Reading, Snapshot
    HAS_STORE = True
except Exception:          # pragma: no cover - 单独跑 web 测试时的兜底
    HAS_STORE = False


def make_db(path: str) -> None:
    store = Store(path)
    snap = Snapshot(ts=time.time())
    snap.readings = [
        Reading(unit=1, slave="1", area="env", key="env.temp", name="环境温度",
                unit_str="℃", raw=2410, eng=24.1, filtered=24.1),
        Reading(unit=2, slave="2", area="tower", key="tower.wind", name="风速",
                unit_str="m/s", raw=63, eng=6.3, filtered=6.3),
        Reading(unit=3, slave="3", area="tower", key="tower.load", name="力矩比",
                unit_str="%", raw=0, eng=0.0, filtered=0.0, valid=False, error="timeout"),
    ]
    snap.alarms = ["风速 6.3 m/s，接近 10 m/s 预警线"]
    snap.stats = {"cycle_ms": 11.6}
    store.save_snapshot(snap)


@unittest.skipUnless(HAS_STORE, "需要 gateway.store 与 gateway.poller")
class PanelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        # 库文件固定在仓库根目录，用绝对路径：
        # 1) 别的测试可能 chdir 走了不回；2) 受控环境下"新建子目录 + 在里面建库"
        #    会报 unable to open database file。跑完在 tearDownClass 删掉。
        root = Path(__file__).resolve().parents[1]
        cls.db = str(root / "out-panel-test.db")
        if Path(cls.db).exists():
            Path(cls.db).unlink()
        make_db(cls.db)
        web._DB[0] = cls.db
        cls.srv = web.ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        cls.port = cls.srv.server_address[1]
        cls.th = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.th.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.srv.shutdown()
        cls.srv.server_close()
        try:
            Path(cls.db).unlink()
        except OSError:
            pass

    def get(self, path: str):
        url = f"http://127.0.0.1:{self.port}{path}"
        with urllib.request.urlopen(url, timeout=3) as r:
            return r.status, r.headers.get("Content-Type", ""), r.read()

    def test_index_is_html(self) -> None:
        code, ctype, body = self.get("/")
        self.assertEqual(code, 200)
        self.assertIn("text/html", ctype)
        text = body.decode("utf-8")
        self.assertIn("点位实时值", text)
        self.assertIn("api/status", text)          # 页面会自取数据

    def test_status_shape(self) -> None:
        code, ctype, body = self.get("/api/status?points=10")
        self.assertEqual(code, 200)
        self.assertIn("application/json", ctype)
        s = json.loads(body)
        self.assertTrue(s["ok"])
        self.assertEqual(set(s["snapshot"]["points"]),
                         {"env.temp", "tower.wind", "tower.load"})
        self.assertEqual(len(s["alarms"]), 1)
        # 趋势按 key 归组，坏点也有历史（有写入才可能有，这里只验结构）
        self.assertIn("env.temp", s["series"])

    def test_health_counts_spool(self) -> None:
        code, _, body = self.get("/api/health")
        self.assertEqual(code, 200)
        h = json.loads(body)
        self.assertTrue(h["ok"])
        self.assertGreaterEqual(h["samples"], 2)   # 两个有效点各一条历史
        self.assertEqual(h["spool"], 0)

    def test_unknown_path_404_json(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.get("/nope")
        self.assertEqual(ctx.exception.code, 404)
        err = json.loads(ctx.exception.read())
        self.assertFalse(err["ok"])

    def test_missing_db_does_not_crash(self) -> None:
        web._DB[0] = str(Path("out-no-such.db"))
        try:
            code, _, body = self.get("/api/health")
            self.assertEqual(code, 200)
            self.assertFalse(json.loads(body)["ok"])
        finally:
            web._DB[0] = self.db

    def test_once_renders_inline_snapshot(self) -> None:
        html = web.render(self.db)
        self.assertIn("__BOOT__", html)
        self.assertIn("环境温度", html)            # 数据已内联，静态页也能看
        self.assertNotIn("__TITLE__", html)


if __name__ == "__main__":
    unittest.main()
