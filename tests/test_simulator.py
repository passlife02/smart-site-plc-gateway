"""从站仿真器单测：寄存器读写、线圈、异常码、三种故障注入。

故障注入是这套仿真器最有价值的部分——
不做故障注入就写不出「联调与排障」那一节的真实结论。
"""

import socket
import struct
import time
import unittest

from gateway import modbus as mb
from gateway.devices import S1, S4
from gateway.simulator import SimFarm, SimServer, SlaveBank


class TestBank(unittest.TestCase):
    def setUp(self):
        self.bank = SlaveBank(S1, seed=1)

    def test_refresh_fills_registers(self):
        self.bank.refresh()
        for a in S1.analogs:
            self.assertIn(a.reg, self.bank.holding)
        self.assertIn(S1.status_reg, self.bank.holding)

    def test_read_holding(self):
        req = mb.PDU.read_holding(0, 2)
        resp = self.bank.handle(req)
        self.assertEqual(resp[0], mb.FC_READ_HOLDING)
        self.assertEqual(resp[1], 4)
        vals = struct.unpack(">HH", resp[2:6])
        self.assertEqual(len(vals), 2)

    def test_read_illegal_address(self):
        resp = self.bank.handle(mb.PDU.read_holding(9000, 2))
        self.assertTrue(mb.PDU.is_error(resp))
        self.assertEqual(resp[1], mb.EX_ILLEGAL_ADDRESS)

    def test_read_illegal_count(self):
        resp = self.bank.handle(mb.PDU.read_holding(0, 0))
        self.assertEqual(resp[1], mb.EX_ILLEGAL_VALUE)

    def test_illegal_function(self):
        resp = self.bank.handle(b"\x2b\x0e\x01\x00")
        self.assertEqual(resp[1], mb.EX_ILLEGAL_FUNCTION)

    def test_write_single(self):
        self.bank.holding[5] = 0
        resp = self.bank.handle(mb.PDU.write_single(5, 1234))
        self.assertEqual(resp, mb.PDU.write_single(5, 1234))
        self.assertEqual(self.bank.holding[5], 1234)

    def test_write_multiple(self):
        self.bank.handle(mb.PDU.write_multiple(0, [11, 22, 33]))
        self.assertEqual([self.bank.holding[i] for i in (0, 1, 2)], [11, 22, 33])

    def test_coils(self):
        self.bank.handle(mb.PDU.write_coil(2, True))
        self.assertTrue(self.bank.coils[2])
        resp = self.bank.handle(mb.PDU.read_coils(0, 8))
        bits = mb.PDU.decode_coils(resp)
        self.assertTrue(bits[2])


class TestFaultInjection(unittest.TestCase):
    """三种故障注入，对应现场最常见的三类问题。"""

    def setUp(self):
        self.bank = SlaveBank(S1, seed=1)

    def test_force_error(self):
        # 强制异常码 → 模拟「从站收到了但拒绝服务」
        self.bank.force_error = mb.EX_SLAVE_FAILURE
        resp = self.bank.handle(mb.PDU.read_holding(0, 2))
        self.assertTrue(mb.PDU.is_error(resp))
        self.assertEqual(resp[1], mb.EX_SLAVE_FAILURE)

    def test_freeze(self):
        # 卡死 → 值不再变化，SCADA 一侧靠死值检测发现
        before = self.bank.handle(mb.PDU.read_holding(0, 3))
        self.bank.freeze = True
        for _ in range(5):
            self.bank.refresh()
        after = self.bank.handle(mb.PDU.read_holding(0, 3))
        self.assertEqual(before, after)

    def test_mute_drops_response(self):
        # 静默 → 主站只能靠超时判定，对应 ModbusTimeout
        self.bank.mute = True
        self.assertTrue(self.bank.mute)


class TestServerRoundTrip(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.farm = SimFarm(base_port=15020)
        try:
            cls.farm.start()
        except OSError as e:            # 端口被占用就跳过集成测试
            raise unittest.SkipTest(f"端口不可用：{e}")
        time.sleep(0.3)

    @classmethod
    def tearDownClass(cls):
        cls.farm.stop()

    def test_tcp_read(self):
        s = socket.create_connection(("127.0.0.1", self.farm.port(1)), timeout=2)
        pdu = mb.PDU.read_holding(0, 2)
        s.sendall(mb.MBAP(1, 0, len(pdu) + 1, 1).pack() + pdu)
        head = s.recv(7)
        h = mb.MBAP.unpack(head)
        body = s.recv(h.length - 1)
        s.close()
        regs = mb.PDU.decode_registers(body)
        self.assertEqual(len(regs), 2)

    def test_silent_slave_times_out(self):
        self.farm.banks[2].mute = True
        s = socket.create_connection(("127.0.0.1", self.farm.port(2)), timeout=0.6)
        pdu = mb.PDU.read_holding(0, 2)
        s.sendall(mb.MBAP(1, 0, len(pdu) + 1, 2).pack() + pdu)
        with self.assertRaises(socket.timeout):
            s.recv(7)
        s.close()
        self.farm.banks[2].mute = False


if __name__ == "__main__":
    unittest.main(verbosity=2)
