import unittest

from gateway import modbus as mb


class TestCRC(unittest.TestCase):
    def test_known_vector(self):
        # CRC 覆盖「从站地址 + PDU」整段，不含 CRC 自身。
        # 标准向量：01 03 00 00 00 0A → CRC 0xCDC5（低字节先发 → C5 CD）
        self.assertEqual(mb.crc16(b"\x01\x03\x00\x00\x00\x0a"), 0xCDC5)

    def test_known_vector_bytes(self):
        frame = mb.frame_rtu(1, b"\x03\x00\x00\x00\x0a")
        self.assertEqual(frame, b"\x01\x03\x00\x00\x00\x0a\xc5\xcd")

    def test_crc_detects_bitflip(self):
        good = mb.frame_rtu(1, b"\x03\x00\x00\x00\x0a")
        bad = bytearray(good)
        bad[4] ^= 0x01
        with self.assertRaises(mb.ModbusError):
            mb.parse_rtu(bytes(bad))


class TestRTU(unittest.TestCase):
    def test_round_trip(self):
        for unit in (1, 2, 247, 255):
            pdu = b"\x03\x00\x10\x00\x02"
            frame = mb.frame_rtu(unit, pdu)
            u, p = mb.parse_rtu(frame)
            self.assertEqual(u, unit)
            self.assertEqual(p, pdu)

    def test_short_frame(self):
        with self.assertRaises(mb.ModbusError):
            mb.parse_rtu(b"\x01\x03")

    def test_long_frame(self):
        too_long = b"\x01" + b"\x00" * 300
        with self.assertRaises(mb.ModbusError):
            mb.parse_rtu(too_long)


class TestMBAP(unittest.TestCase):
    def test_pack_unpack(self):
        h = mb.MBAP(0x1234, 0, 6, 1)
        raw = h.pack()
        self.assertEqual(len(raw), 7)
        back = mb.MBAP.unpack(raw)
        self.assertEqual(back.trans_id, 0x1234)
        self.assertEqual(back.unit_id, 1)
        self.assertEqual(back.length, 6)


class TestPDU(unittest.TestCase):
    def test_read_holding(self):
        pdu = mb.PDU.read_holding(0, 10)
        self.assertEqual(pdu, b"\x03\x00\x00\x00\x0a")

    def test_decode_registers(self):
        # 功能码 03，字节数 4，两个寄存器 0x0064 / 0x00C8
        pdu = b"\x03\x04\x00\x64\x00\xc8"
        self.assertEqual(mb.PDU.decode_registers(pdu), [0x0064, 0x00C8])

    def test_decode_registers_error(self):
        pdu = b"\x83\x02"          # 非法地址
        with self.assertRaises(mb.ModbusError) as ctx:
            mb.PDU.decode_registers(pdu)
        self.assertEqual(ctx.exception.code, mb.EX_ILLEGAL_ADDRESS)

    def test_decode_registers_truncated(self):
        with self.assertRaises(mb.ModbusError):
            mb.PDU.decode_registers(b"\x03\x06\x00\x01")

    def test_write_single(self):
        self.assertEqual(mb.PDU.write_single(5, 100),
                         b"\x06\x00\x05\x00\x64")

    def test_write_multiple(self):
        pdu = mb.PDU.write_multiple(0, [1, 2])
        self.assertEqual(pdu[:5], b"\x10\x00\x00\x00\x02")
        self.assertEqual(len(pdu), 5 + 4 + 1)

    def test_coils(self):
        self.assertEqual(mb.PDU.read_coils(0, 8), b"\x01\x00\x00\x00\x08")
        self.assertEqual(mb.PDU.write_coil(3, True), b"\x05\x00\x03\xff\x00")

    def test_decode_coils(self):
        # 响应只有一个字节就表示 8 个线圈，多出来的位补 False（协议本身如此）
        self.assertEqual(mb.PDU.decode_coils(b"\x01\x01\x05")[:3],
                         [True, False, True])
        self.assertEqual(len(mb.PDU.decode_coils(b"\x01\x01\x05")), 8)

    def test_is_error(self):
        self.assertTrue(mb.PDU.is_error(b"\x83\x02"))
        self.assertFalse(mb.PDU.is_error(b"\x03\x02\x00\x01"))

    def test_exception_explained(self):
        with self.assertRaises(mb.ModbusError) as ctx:
            mb.PDU.decode_registers(b"\x83\x02")
        self.assertIn("非法数据地址", str(ctx.exception))


class TestScale(unittest.TestCase):
    def test_to_u16(self):
        # to_u16 只做取整与钳位，缩放由 Analog.scale 负责
        self.assertEqual(mb.to_u16(17.3), 17)
        self.assertEqual(mb.to_u16(173.0), 173)

    def test_to_u16_clamp(self):
        self.assertEqual(mb.to_u16(-5.0), 0)
        self.assertEqual(mb.to_u16(99999), 65535)

    def test_from_u16(self):
        self.assertAlmostEqual(mb.from_u16(173, 10.0), 17.3, places=3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
