"""Modbus RTU / TCP 协议栈（仅标准库，无第三方依赖）。

实现范围：
  - CRC16 (Modbus 多项式 0xA001，低位在前)
  - RTU 帧：addr + PDU + CRC16(2B, 小端)
  - TCP 帧：MBAP(7B) + PDU
  - 功能码 0x03 读保持寄存器 / 0x04 读输入寄存器 / 0x06 写单个 / 0x10 写多个
  - 异常响应：功能码 | 0x80 + 异常码

设计说明：这里不用 pymodbus，是为了让整个项目 clone 下来即跑，
不受 pip / 网络 / 版本兼容影响；同时把报文显式拼出来，
排障时能直接打印 hex 对着抓包看。
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

# ---- 功能码 ----
FC_READ_HOLDING = 0x03
FC_READ_INPUT = 0x04
FC_WRITE_SINGLE = 0x06
FC_WRITE_MULTIPLE = 0x10
FC_READ_COILS = 0x01
FC_WRITE_COIL = 0x05
FC_READ_DISCRETE = 0x02

# ---- 异常码（Modbus Application Protocol v1.1b3）----
EX_ILLEGAL_FUNCTION = 0x01   # 非法功能：从站不支持该功能码
EX_ILLEGAL_ADDRESS = 0x02    # 非法数据地址：地址超出从站点表范围
EX_ILLEGAL_VALUE = 0x03      # 非法数据值：写入值超范围 / 数量不合法
EX_SLAVE_FAILURE = 0x04      # 从站故障：设备内部错误
EX_GATEWAY_PATH = 0x0A       # 网关不可达

EXPLAIN = {
    EX_ILLEGAL_FUNCTION: "非法功能码：从站不支持该功能",
    EX_ILLEGAL_ADDRESS: "非法数据地址：地址超出点表范围（常见于 40001 记法混淆）",
    EX_ILLEGAL_VALUE: "非法数据值：写入值超范围或寄存器数量不合法",
    EX_SLAVE_FAILURE: "从站故障：设备内部错误",
    EX_GATEWAY_PATH: "网关不可达：目标设备无响应",
}


class ModbusError(Exception):
    """从站返回异常响应。"""

    def __init__(self, code: int, detail: str = ""):
        self.code = code
        self.detail = detail or EXPLAIN.get(code, f"未知异常码 0x{code:02X}")
        super().__init__(f"Modbus 异常 0x{code:02X}：{self.detail}")


class ModbusTimeout(ModbusError):
    """无响应 / 超时。"""

    def __init__(self, detail: str = "从站无响应（超时）"):
        super().__init__(EX_GATEWAY_PATH, detail)


def crc16(data: bytes) -> int:
    """Modbus CRC16。多项式 0xA001（0x8005 反向），初值 0xFFFF。"""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 0x0001:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return crc


def frame_rtu(unit: int, pdu: bytes) -> bytes:
    """把 PDU 封装成 RTU 帧：unit + pdu + crc(小端)。"""
    body = bytes([unit]) + pdu
    return body + struct.pack("<H", crc16(body))


def parse_rtu(frame: bytes) -> tuple[int, bytes]:
    """校验并拆解 RTU 帧，CRC 不对直接抛错（现场最常见的一类故障）。"""
    if len(frame) < 4:
        raise ModbusError(EX_SLAVE_FAILURE, f"RTU 帧过短：{len(frame)} 字节")
    body, crc_bytes = frame[:-2], frame[-2:]
    expect = struct.unpack("<H", crc_bytes)[0]
    actual = crc16(body)
    if expect != actual:
        raise ModbusError(
            EX_SLAVE_FAILURE, f"CRC 校验失败：帧内 0x{expect:04X}，实算 0x{actual:04X}"
        )
    return body[0], body[1:]


@dataclass
class MBAP:
    """Modbus TCP 报文头。"""

    trans_id: int
    proto_id: int
    length: int
    unit_id: int

    @classmethod
    def unpack(cls, raw: bytes) -> "MBAP":
        if len(raw) < 7:
            raise ModbusError(EX_SLAVE_FAILURE, "MBAP 头不足 7 字节")
        return cls(*struct.unpack(">HHHB", raw[:7]))

    def pack(self) -> bytes:
        return struct.pack(">HHHB", self.trans_id, self.proto_id, self.length, self.unit_id)


class PDU:
    """功能码请求/响应的编解码。"""

    @staticmethod
    def read_holding(addr: int, count: int) -> bytes:
        return struct.pack(">BHH", FC_READ_HOLDING, addr, count)

    @staticmethod
    def read_input(addr: int, count: int) -> bytes:
        return struct.pack(">BHH", FC_READ_INPUT, addr, count)

    @staticmethod
    def write_single(addr: int, value: int) -> bytes:
        return struct.pack(">BHH", FC_WRITE_SINGLE, addr, value)

    @staticmethod
    def write_multiple(addr: int, values: list[int]) -> bytes:
        return struct.pack(">BHHB", FC_WRITE_MULTIPLE, addr, len(values),
                           len(values) * 2) + struct.pack(f">{len(values)}H", *values)

    @staticmethod
    def decode_registers(pdu: bytes) -> list[int]:
        """解析读寄存器响应：fc(1) + byte_count(1) + data。"""
        if not pdu:
            raise ModbusError(EX_SLAVE_FAILURE, "空 PDU")
        if pdu[0] & 0x80:
            code = pdu[1] if len(pdu) > 1 else EX_SLAVE_FAILURE
            raise ModbusError(code)
        count = pdu[1]
        if len(pdu) < 2 + count:
            raise ModbusError(EX_SLAVE_FAILURE, f"数据长度不足：声明 {count} 字节")
        n = count // 2
        return list(struct.unpack(f">{n}H", pdu[2:2 + count]))

    @staticmethod
    def read_coils(addr: int, count: int) -> bytes:
        return struct.pack(">BHH", FC_READ_COILS, addr, count)

    @staticmethod
    def write_coil(addr: int, value: bool) -> bytes:
        return struct.pack(">BHH", FC_WRITE_COIL, addr, 0xFF00 if value else 0x0000)

    @staticmethod
    def decode_coils(pdu: bytes) -> list[bool]:
        if pdu[0] & 0x80:
            raise ModbusError(pdu[1] if len(pdu) > 1 else EX_SLAVE_FAILURE)
        count, bits = pdu[1], []
        for byte in pdu[2:2 + count]:
            bits.extend(bool(byte & (1 << i)) for i in range(8))
        return bits

    @staticmethod
    def is_error(pdu: bytes) -> bool:
        return bool(pdu) and bool(pdu[0] & 0x80)


def to_u16(value: float) -> int:
    """浮点工程量 → 寄存器原始值（四舍五入并钳到 0..65535）。"""
    return max(0, min(65535, int(round(value))))


def from_u16(raw: int, scale: float = 1.0, offset: float = 0.0) -> float:
    """寄存器原始值 → 工程量：eng = raw / scale + offset。

    offset 用来处理 4~20mA 换算时的零点偏移（现场标定偏移就出在这里）。
    """
    return raw / scale + offset
