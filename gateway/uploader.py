"""上云桥接：把采集快照打成 MQTT 消息，断网时落 SQLite 补传。

主题设计（一条批量 + 若干单点）：
  site/{site}/uplink          整包快照，下游平台解析这一个就够
  site/{site}/{area}/{key}    单点值，方便 Grafana / Node-RED 直接订阅
  site/{site}/alarm           报警事件，retain=False
  site/{site}/status/online   网关在线标志，retain=True（遗嘱的替代）

为什么同时发整包和单点：整包省消息数、单点省下游解析成本，
现场两种用法都有人要，多一路几乎没有成本。
"""

from __future__ import annotations

import json
import time
from typing import Callable

from .mqtt import Client
from .store import Store


class Uploader:
    def __init__(self, store: Store, client: Client, site: str = "hf-01",
                 publish_points: bool = True, persist: bool = True):
        self.store = store
        self.client = client
        self.site = site
        self.publish_points = publish_points
        self.persist = persist
        self.last_flush = 0.0

    # ── 主题 ────────────────────────────────────────────────
    def t_uplink(self) -> str:
        return f"site/{self.site}/uplink"

    def t_point(self, area_slug: str, key: str) -> str:
        return f"site/{self.site}/{area_slug}/{key}"

    def t_alarm(self) -> str:
        return f"site/{self.site}/alarm"

    def t_status(self) -> str:
        return f"site/{self.site}/status/online"

    # ── 组包 ────────────────────────────────────────────────
    def pack(self, snap) -> str:
        """把快照压成下游友好的扁平结构：点位全在 points[devId.key]。"""
        points = {}
        for r in snap.readings:
            points[f"{r.unit}.{r.key}"] = {
                "v": round(r.filtered, 3) if r.valid else None,
                "raw": r.raw,
                "q": "good" if r.valid else "bad",
                "u": r.unit_str,
            }
        return json.dumps({
            "site": self.site,
            "ts": round(snap.ts, 3),
            "seq": snap.stats.get("cycle", 0),
            "points": points,
            "alarms": snap.alarms,
            "interlocks": snap.interlocks,
            "outputs": snap.outputs,
            "link": {
                "errors": int(snap.stats.get("errors", 0)),
                "cost_ms": snap.stats.get("cost_ms", 0),
            },
        }, ensure_ascii=False)

    # ── 发送 ────────────────────────────────────────────────
    def push(self, snap) -> bool:
        if self.persist:
            self.store.save_snapshot(snap)
        payload = self.pack(snap)

        if not self.client.connected:
            self.client.connect()

        ok = self.client.connected and self.client.publish(
            self.t_uplink(), payload, retain=True)
        if not ok:
            # 断网时只落 SQLite，不再往内存里存一份——持久化只留一处，
            # 进程被重启也不会把积压丢掉。
            self.store.spool_add(self.t_uplink(), payload, retain=True)
            for a in snap.alarms:
                self.store.spool_add(
                    self.t_alarm(),
                    json.dumps({"ts": snap.ts, "text": a}, ensure_ascii=False))
            return False
        if self.publish_points:
            for r in snap.readings:
                if r.valid:
                    self.client.publish(
                        self.t_point(r.area_slug, r.key),
                        json.dumps({"v": round(r.filtered, 3), "u": r.unit_str}),
                        retain=True)
        for a in snap.alarms:
            self.client.publish(self.t_alarm(),
                                json.dumps({"ts": snap.ts, "text": a},
                                           ensure_ascii=False))

        # 在线标志用 retain，新订阅者一上来就知道网关活着
        self.client.publish(self.t_status(),
                            json.dumps({"online": True, "ts": snap.ts}), retain=True)
        return ok

    def flush_spool(self, limit: int = 50) -> int:
        """把本地积压补发出去，返回成功条数。"""
        if not self.client.connected and not self.client.connect():
            return 0
        rows = self.store.spool_pop(limit)
        if not rows:
            return 0
        done, failed = [], []
        for sid, topic, payload, retain in rows:
            if self.client.publish(topic, payload, retain=retain):
                done.append(sid)
            else:
                failed.append(sid)
                break                 # 一旦失败就停，保持顺序
        self.store.spool_ack(done)
        self.store.spool_fail(failed)
        self.last_flush = time.time()
        return len(done)

    def publish_offline(self) -> None:
        """主动声明掉线（retain 会被下一条 online=True 覆盖）。"""
        self.client.publish(self.t_status(),
                            json.dumps({"online": False, "ts": time.time()}),
                            retain=True)
