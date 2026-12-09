"""从站仿真器：不接任何硬件，就能把整条采集链路跑起来。

每台从站是一个独立的 Modbus TCP 服务（默认 5020+unit），
数据按真实传感器的行为生成：正弦基线 + 噪声 + 偶发尖峰，
并支持按需注入故障——这是排障演练的基础。
"""

from __future__ import annotations

import math
import random
import socket
import struct
import threading
import time

from . import modbus as mb
from .devices import SLAVES, Slave

BASE_PORT = 5020


class SlaveBank:
    """一台从站的寄存器/线圈存储与数值生成。"""

    def __init__(self, slave: Slave, seed: int | None = None):
        self.slave = slave
        self.rng = random.Random(seed if seed is not None else slave.unit * 977)
        self.holding: dict[int, int] = {}
        self.coils: dict[int, bool] = {}
        self._t0 = time.time()
        # 故障注入开关
        self.mute = False           # 静默：不响应（模拟断线/掉电）
        self.freeze = False         # 卡死：数值不再变化（SCADA 死值检测会报警）
        self.force_error: int | None = None
        self.refresh()

    def _wave(self, a, t: float) -> float:
        """围绕典型工况值波动，偶发尖峰用来触发报警。

        基线取 a.nominal 而不是量程中点——量程中点对电压、风速这类
        通道是错的（380V 的母线不会跑到 225V，工地的风也不会常年 20m/s）。
        """
        span = a.hi - a.lo
        amp = span * 0.035                       # 正常波动幅度 ±3.5%
        w = 0.15 + (a.reg % 5) * 0.07            # 每通道不同角速度，避免曲线同步
        val = (a.nominal
               + amp * math.sin(w * t + a.reg)
               + self.rng.uniform(-span * 0.004, span * 0.004))
        if self.rng.random() < 0.008:            # 约 0.8% 概率出现尖峰
            val += span * 0.22
        return max(a.lo, min(a.hi, val))

    def refresh(self) -> None:
        if self.freeze:
            return
        t = time.time() - self._t0
        for a in self.slave.analogs:
            self.holding[a.reg] = a.eng_to_raw(self._wave(a, t))
        # 状态字：默认在线，偶发把「故障」位置起来
        st = 0b1
        if self.rng.random() < 0.03:
            st |= 0b10
        self.holding[self.slave.status_reg] = st
        for bit in self.slave.do_names:
            self.coils.setdefault(bit, False)

    # -------------------------------------------------- 请求处理
    def handle(self, pdu: bytes) -> bytes:
        if self.force_error is not None:
            return bytes([pdu[0] | 0x80, self.force_error])
        fc = pdu[0]
        try:
            if fc in (mb.FC_READ_HOLDING, mb.FC_READ_INPUT):
                addr, count = struct.unpack(">HH", pdu[1:5])
                if not (1 <= count <= 125):
                    raise mb.ModbusError(mb.EX_ILLEGAL_VALUE)
                top = addr + count - 1
                if addr < 0 or top > max(self.holding):
                    raise mb.ModbusError(mb.EX_ILLEGAL_ADDRESS)
                vals = [self.holding.get(a, 0) for a in range(addr, addr + count)]
                body = struct.pack(f">{count}H", *vals)
                return bytes([fc, count * 2]) + body

            if fc == mb.FC_READ_COILS:
                addr, count = struct.unpack(">HH", pdu[1:5])
                if not (1 <= count <= 2000):
                    raise mb.ModbusError(mb.EX_ILLEGAL_VALUE)
                bits = [self.coils.get(a, False) for a in range(addr, addr + count)]
                packed = bytearray((count + 7) // 8)
                for i, b in enumerate(bits):
                    if b:
                        packed[i // 8] |= 1 << (i % 8)
                return bytes([fc, len(packed)]) + bytes(packed)

            if fc == mb.FC_WRITE_COIL:
                addr, val = struct.unpack(">HH", pdu[1:5])
                self.coils[addr] = val == 0xFF00
                return pdu[:5]

            if fc == mb.FC_WRITE_SINGLE:
                addr, val = struct.unpack(">HH", pdu[1:5])
                if addr not in self.holding:
                    raise mb.ModbusError(mb.EX_ILLEGAL_ADDRESS)
                self.holding[addr] = val
                return pdu[:5]

            if fc == mb.FC_WRITE_MULTIPLE:
                addr, count, _bc = struct.unpack(">HHB", pdu[1:6])
                if addr + count - 1 > max(self.holding):
                    raise mb.ModbusError(mb.EX_ILLEGAL_ADDRESS)
                vals = struct.unpack(f">{count}H", pdu[6:6 + count * 2])
                for i, v in enumerate(vals):
                    self.holding[addr + i] = v
                return struct.pack(">BHH", fc, addr, count)

            raise mb.ModbusError(mb.EX_ILLEGAL_FUNCTION)
        except mb.ModbusError as e:
            return bytes([fc | 0x80, e.code])


class SimServer(threading.Thread):
    """一台从站的 Modbus TCP 服务端。"""

    def __init__(self, bank: SlaveBank, port: int):
        super().__init__(daemon=True)
        self.bank = bank
        self.port = port
        self._stop = threading.Event()
        self._sock: socket.socket | None = None

    def run(self) -> None:
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", self.port))
        srv.listen(8)
        srv.settimeout(0.3)
        self._sock = srv
        while not self._stop.is_set():
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()
        srv.close()

    def _serve(self, conn: socket.socket) -> None:
        conn.settimeout(2.0)
        with conn:
            while not self._stop.is_set():
                try:
                    head = conn.recv(7)
                except (socket.timeout, OSError):
                    return
                if len(head) < 7:
                    return
                h = mb.MBAP.unpack(head)
                need = max(0, h.length - 1)
                pdu = b""
                while len(pdu) < need:
                    chunk = conn.recv(need - len(pdu))
                    if not chunk:
                        return
                    pdu += chunk
                if self.bank.mute:
                    continue           # 静默：不回任何字节，客户端等超时
                resp = self.bank.handle(pdu)
                out = mb.MBAP(h.trans_id, 0, len(resp) + 1, h.unit_id).pack() + resp
                try:
                    conn.sendall(out)
                except OSError:
                    return

    def stop(self) -> None:
        self._stop.set()
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass


class SimFarm:
    """把 6 台从站一起拉起来，并周期性刷新数据。"""

    def __init__(self, base_port: int = BASE_PORT):
        self.banks = {s.unit: SlaveBank(s) for s in SLAVES}
        self.servers = {
            u: SimServer(b, base_port + u - 1) for u, b in self.banks.items()
        }
        self.base_port = base_port
        self._tick = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        for srv in self.servers.values():
            srv.start()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while not self._tick.is_set():
            for b in self.banks.values():
                b.refresh()
            time.sleep(1.0)

    def stop(self) -> None:
        self._tick.set()
        for srv in self.servers.values():
            srv.stop()

    def port(self, unit: int) -> int:
        return self.base_port + unit - 1
