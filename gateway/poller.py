"""采集主站：轮询 6 台从站 → 换算工程量 → 滤波 → 报警 → 联锁。

只用标准库 socket，把整条链路显式实现出来，
任何一步出问题都能从日志里定位到具体是哪台从站的哪个寄存器。
"""

from __future__ import annotations

import socket
import struct
import time
from dataclasses import dataclass, field

from . import modbus as mb
from .devices import SLAVES, Slave
from .plc_logic import Alarm, FirstOrderFilter, TowerCrane

# 报警阈值（工程量）。真机上这些值来自 HMI 参数页，可以改。
ALARM_RULES: dict[str, tuple[float | None, float | None]] = {
    "temp":  (45.0, -5.0),
    "humi":  (95.0, 10.0),
    "pm25":  (75.0, None),
    "pm10":  (150.0, None),
    "noise": (70.0, None),
    "torque": (110.0, None),
    "wind":  (12.0, None),
    "volt":  (None, 340.0),
    "curr":  (120.0, None),
}


@dataclass
class Reading:
    unit: int
    slave: str
    area: str
    key: str
    name: str
    unit_str: str
    raw: int
    eng: float
    filtered: float
    valid: bool = True
    error: str = ""
    area_slug: str = ""      # MQTT 主题用的 ascii 分区号


@dataclass
class Snapshot:
    ts: float
    readings: list[Reading] = field(default_factory=list)
    alarms: list[str] = field(default_factory=list)
    interlocks: list[str] = field(default_factory=list)
    outputs: dict[str, bool] = field(default_factory=dict)
    stats: dict[str, float] = field(default_factory=dict)

    def by_key(self) -> dict[str, float]:
        return {r.key: r.filtered for r in self.readings if r.valid}

    def as_dict(self) -> dict:
        return {
            "ts": self.ts,
            "points": {
                r.key: {
                    "unit": r.unit, "slave": r.slave, "area": r.area,
                    "name": r.name, "raw": r.raw, "value": round(r.eng, 3),
                    "filtered": round(r.filtered, 3), "unit_str": r.unit_str,
                    "valid": r.valid, "error": r.error,
                }
                for r in self.readings
            },
            "alarms": self.alarms,
            "interlocks": self.interlocks,
            "outputs": self.outputs,
            "stats": self.stats,
        }


class ModbusTcpMaster:
    """极简 Modbus TCP 主站，每次请求用短连接。

    现场长连接更省事，但短连接能自动从「从站掉电后连接僵死」里恢复，
    调试阶段更不容易卡住。
    """

    def __init__(self, host: str, port: int, unit: int,
                 timeout: float = 0.5, retries: int = 2):
        self.host, self.port, self.unit = host, port, unit
        self.timeout, self.retries = timeout, retries
        self._tid = 0

    def _transact(self, pdu: bytes) -> bytes:
        self._tid = (self._tid + 1) & 0xFFFF
        last: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                with socket.create_connection((self.host, self.port),
                                              timeout=self.timeout) as s:
                    s.sendall(mb.MBAP(self._tid, 0, len(pdu) + 1, self.unit).pack() + pdu)
                    head = self._recv_exact(s, 7)
                    h = mb.MBAP.unpack(head)
                    body = self._recv_exact(s, max(0, h.length - 1))
                    return body
            except (socket.timeout, OSError) as e:
                last = mb.ModbusTimeout(f"从站 {self.unit} 无响应（第 {attempt + 1} 次）：{e}")
        raise last  # type: ignore[misc]

    @staticmethod
    def _recv_exact(sock: socket.socket, n: int) -> bytes:
        buf = b""
        while len(buf) < n:
            chunk = sock.recv(n - len(buf))
            if not chunk:
                raise mb.ModbusTimeout("连接被对端关闭")
            buf += chunk
        return buf

    def read_holding(self, addr: int, count: int) -> list[int]:
        return mb.PDU.decode_registers(
            self._transact(mb.PDU.read_holding(addr, count))
        )


class Poller:
    """一个采集周期：读全部从站 → 滤波 → 报警 → 联锁。"""

    def __init__(self, host: str = "127.0.0.1", base_port: int = 5020,
                 filter_k: float = 0.25):
        self.masters = {
            s.unit: ModbusTcpMaster(host, base_port + s.unit - 1, s.unit) for s in SLAVES
        }
        self.filters = {
            a.key: FirstOrderFilter(filter_k)
            for s in SLAVES for a in s.analogs
        }
        self.alarms = {
            k: Alarm(k, hi=hi, lo=lo, hysteresis=max(0.5, (hi or 10) * 0.02), delay_s=1.0)
            for k, (hi, lo) in ALARM_RULES.items()
        }
        self.crane = TowerCrane()
        self.cycle_count = 0
        self.error_count = 0

    def cycle(self, now: float | None = None) -> Snapshot:
        now = now if now is not None else time.time()
        snap = Snapshot(ts=now)
        t0 = time.perf_counter()

        for slave in SLAVES:
            master = self.masters[slave.unit]
            try:
                regs = master.read_holding(0, slave.max_reg + 1)
            except mb.ModbusError as e:
                self.error_count += 1
                snap.stats["last_error"] = 1
                for a in slave.analogs:
                    snap.readings.append(Reading(
                        slave.unit, slave.name, slave.area, a.key, a.name, a.unit,
                        raw=0, eng=0.0, filtered=self.filters[a.key].value or 0.0,
                        valid=False, error=str(e), area_slug=slave.area_slug,
                    ))
                continue
            for a in slave.analogs:
                raw = regs[a.reg]
                eng = a.raw_to_eng(raw)
                filt = self.filters[a.key].step(eng)
                snap.readings.append(Reading(
                    slave.unit, slave.name, slave.area, a.key, a.name, a.unit,
                    raw=raw, eng=eng, filtered=filt, area_slug=slave.area_slug,
                ))

        values = snap.by_key()
        for key, alarm in self.alarms.items():
            if key in values and alarm.evaluate(values[key], now):
                snap.alarms.append(f"{key} 越限（当前 {values[key]:.1f}）")

        snap.outputs = self.crane.evaluate(
            wind=values.get("wind", 0.0),
            torque=values.get("torque", 0.0),
            load=values.get("load", 0.0),
            wind_alarm=any(a.startswith("wind") for a in snap.alarms),
        )
        snap.interlocks = [f"{i.name}：{i.reason}" for i in self.crane.interlocks]

        self.cycle_count += 1
        snap.stats.update({
            "cycle": self.cycle_count,
            "errors": self.error_count,
            "cost_ms": round((time.perf_counter() - t0) * 1000, 2),
        })
        return snap
