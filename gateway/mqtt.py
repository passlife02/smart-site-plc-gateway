"""MQTT 3.1.1 的最小实现：协议编解码 + 内置 Broker + 带断线重连的 Client。

为什么不用 paho-mqtt：这个仓库的目标是 clone 下来就能跑，
不依赖 pip 装包、也不受第三方库版本影响；而且报文是自己拼的，
排障时可以直接把字节打出来跟抓包对。

只实现遥测真正需要的 QoS 0 / QoS 1——QoS 2 的两次往返对
传感器数据没有意义，反而增加链路负担。
"""

from __future__ import annotations

import socket
import struct
import threading
import time
from dataclasses import dataclass, field

# ── 报文类型 ────────────────────────────────────────────────
CONNECT, CONNACK = 1, 2
PUBLISH, PUBACK = 3, 4
SUBSCRIBE, SUBACK = 8, 9
UNSUBSCRIBE, UNSUBACK = 10, 11
PINGREQ, PINGRESP = 12, 13
DISCONNECT = 14

TYPE_NAME = {
    1: "CONNECT", 2: "CONNACK", 3: "PUBLISH", 4: "PUBACK",
    8: "SUBSCRIBE", 9: "SUBACK", 10: "UNSUBSCRIBE", 11: "UNSUBACK",
    12: "PINGREQ", 13: "PINGRESP", 14: "DISCONNECT",
}

# CONNACK 返回码
CONNACK_ACCEPTED = 0
CONNACK_BAD_PROTOCOL = 1
CONNACK_ID_REJECTED = 2
CONNACK_UNAVAILABLE = 3
CONNACK_BAD_CREDENTIALS = 4
CONNACK_NOT_AUTHORIZED = 5


class MQTTError(Exception):
    pass


def encode_length(n: int) -> bytes:
    """MQTT 的变长剩余长度编码，每字节低 7 位有效，最高位为续位。"""
    if n < 0 or n > 268_435_455:
        raise MQTTError(f"剩余长度越界：{n}")
    out = bytearray()
    while True:
        b = n % 128
        n //= 128
        if n > 0:
            b |= 0x80
        out.append(b)
        if n == 0:
            return bytes(out)


def decode_length(buf: bytes, pos: int) -> tuple[int, int]:
    mult, val = 1, 0
    for i in range(4):
        if pos >= len(buf):
            raise MQTTError("剩余长度字段不完整")
        b = buf[pos]
        pos += 1
        val += (b & 0x7F) * mult
        if not b & 0x80:
            return val, pos
        mult *= 128
    raise MQTTError("剩余长度超过 4 字节")


def _str(s: str) -> bytes:
    b = s.encode("utf-8")
    return struct.pack(">H", len(b)) + b


def _read_str(buf: bytes, pos: int) -> tuple[str, int]:
    n = struct.unpack_from(">H", buf, pos)[0]
    pos += 2
    return buf[pos:pos + n].decode("utf-8", "replace"), pos + n


# ── 报文构造 ────────────────────────────────────────────────
def connect_packet(client_id: str, keepalive: int = 60,
                   clean: bool = True,
                   username: str | None = None,
                   password: str | None = None) -> bytes:
    flags = 0
    if clean:
        flags |= 0x02
    payload = _str(client_id)
    if username is not None:
        flags |= 0x80
        payload += _str(username)
    if password is not None:
        flags |= 0x40
        payload += _str(password)
    var = _str("MQTT") + bytes([4, flags]) + struct.pack(">H", keepalive)
    body = var + payload
    return bytes([CONNECT << 4]) + encode_length(len(body)) + body


def connack_packet(code: int = CONNACK_ACCEPTED, session_present: bool = False) -> bytes:
    return bytes([CONNACK << 4, 2, 1 if session_present else 0, code])


def publish_packet(topic: str, payload: bytes, qos: int = 0,
                   retain: bool = False, packet_id: int = 0) -> bytes:
    if qos > 1:
        raise MQTTError("只支持 QoS 0 / 1")
    h = PUBLISH << 4 | (qos << 1) | (1 if retain else 0)
    body = _str(topic)
    if qos > 0:
        body += struct.pack(">H", packet_id)
    body += payload
    return bytes([h]) + encode_length(len(body)) + body


def subscribe_packet(packet_id: int, filters: list[tuple[str, int]]) -> bytes:
    body = struct.pack(">H", packet_id)
    for f, q in filters:
        body += _str(f) + bytes([q])
    return bytes([SUBSCRIBE << 4 | 0x02]) + encode_length(len(body)) + body


def suback_packet(packet_id: int, codes: list[int]) -> bytes:
    body = struct.pack(">H", packet_id) + bytes(codes)
    return bytes([SUBACK << 4]) + encode_length(len(body)) + body


def puback_packet(packet_id: int) -> bytes:
    return bytes([PUBACK << 4, 2]) + struct.pack(">H", packet_id)


def pingreq_packet() -> bytes:
    return bytes([PINGREQ << 4, 0])


def disconnect_packet() -> bytes:
    return bytes([DISCONNECT << 4, 0])


@dataclass
class Message:
    topic: str
    payload: bytes
    qos: int = 0
    retain: bool = False
    packet_id: int = 0

    def text(self) -> str:
        return self.payload.decode("utf-8", "replace")


def read_packet(sock: socket.socket) -> tuple[int, int, bytes]:
    """读一个完整报文，返回 (类型, flags, 可变部分)。"""
    head = _recv(sock, 1)
    b0 = head[0]
    typ, flags = b0 >> 4, b0 & 0x0F
    # 剩余长度需要逐字节读，不能一次 recv 定长
    mult, remaining = 1, 0
    for _ in range(4):
        b = _recv(sock, 1)[0]
        remaining += (b & 0x7F) * mult
        if not b & 0x80:
            break
        mult *= 128
    body = _recv(sock, remaining) if remaining else b""
    return typ, flags, body


def _recv(sock: socket.socket, n: int) -> bytes:
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("对端关闭连接")
        buf += chunk
    return buf


def parse_publish(flags: int, body: bytes) -> Message:
    topic, pos = _read_str(body, 0)
    qos = (flags >> 1) & 0x03
    pid = 0
    if qos > 0:
        pid = struct.unpack_from(">H", body, pos)[0]
        pos += 2
    return Message(topic, body[pos:], qos, bool(flags & 0x01), pid)


# ── 主题匹配 ────────────────────────────────────────────────
def topic_matches(filt: str, topic: str) -> bool:
    """MQTT 通配符匹配：+ 匹配一层，# 匹配剩余全部（只能在末尾）。"""
    f = filt.split("/")
    t = topic.split("/")
    for i, part in enumerate(f):
        if part == "#":
            return True
        if i >= len(t):
            return False
        if part != "+" and part != t[i]:
            return False
    return len(f) == len(t)


# ── Broker ──────────────────────────────────────────────────
@dataclass
class _Sub:
    client_id: str
    filt: str
    qos: int


class Broker:
    """单进程内嵌 Broker，够演示与联调用。

    支持：CONNECT/CONNACK、SUBSCRIBE/SUBACK、PUBLISH（QoS0/1）、
    retained 消息、通配符订阅、PINGREQ/PINGRESP。
    不支持：持久会话、遗嘱消息、认证（保留字段但只做记录）。
    """

    def __init__(self, host: str = "127.0.0.1", port: int = 1883):
        self.host, self.port = host, port
        self._srv: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._subs: list[_Sub] = []
        self._clients: dict[str, socket.socket] = {}
        self._retained: dict[str, Message] = {}
        self.stats = {"connections": 0, "published": 0, "delivered": 0}
        self.on_message = None       # 可选回调，便于测试与日志

    def start(self) -> None:
        self._srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._srv.bind((self.host, self.port))
        self._srv.listen(16)
        self.port = self._srv.getsockname()[1]
        self._thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        # 先断开已连上的客户端，否则它们的 socket 仍然可写，
        # 测「断网补传」时会误判成发送成功。
        with self._lock:
            conns = list(self._clients.values())
            self._clients.clear()
            self._subs.clear()
        for c in conns:
            try:
                c.close()
            except OSError:
                pass
        try:
            if self._srv:
                self._srv.close()
        except OSError:
            pass

    def _accept_loop(self) -> None:
        assert self._srv
        while True:
            try:
                conn, _ = self._srv.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn: socket.socket) -> None:
        cid = ""
        try:
            while True:
                typ, flags, body = read_packet(conn)
                if typ == CONNECT:
                    cid = self._handle_connect(conn, body)
                    self.stats["connections"] += 1
                elif typ == SUBSCRIBE:
                    self._handle_subscribe(conn, cid, body)
                elif typ == PUBLISH:
                    msg = parse_publish(flags, body)
                    if msg.qos == 1:
                        conn.sendall(puback_packet(msg.packet_id))
                    self.route(msg)
                elif typ == PINGREQ:
                    conn.sendall(bytes([PINGRESP << 4, 0]))
                elif typ == DISCONNECT:
                    break
        except (ConnectionError, OSError, MQTTError, struct.error):
            pass
        finally:
            with self._lock:
                self._clients.pop(cid, None)
                self._subs = [s for s in self._subs if s.client_id != cid]
            try:
                conn.close()
            except OSError:
                pass

    def _handle_connect(self, conn: socket.socket, body: bytes) -> str:
        proto, pos = _read_str(body, 0)
        level = body[pos]
        pos += 1
        if proto != "MQTT":
            conn.sendall(connack_packet(CONNACK_BAD_PROTOCOL))
            raise MQTTError(f"协议名不支持：{proto}")
        if level != 4:
            conn.sendall(connack_packet(CONNACK_BAD_PROTOCOL))
            raise MQTTError(f"协议版本不支持：{level}")
        pos += 1                      # connect flags
        pos += 2                      # keepalive
        cid, pos = _read_str(body, pos)
        if not cid:
            cid = f"auto-{int(time.time() * 1000) % 100000}"
        with self._lock:
            self._clients[cid] = conn
        conn.sendall(connack_packet(CONNACK_ACCEPTED))
        return cid

    def _handle_subscribe(self, conn: socket.socket, cid: str, body: bytes) -> None:
        pid = struct.unpack_from(">H", body, 0)[0]
        pos = 2
        granted = []
        new_subs = []
        while pos < len(body):
            filt, pos = _read_str(body, pos)
            qos = body[pos] & 0x03
            pos += 1
            new_subs.append((filt, qos))
            granted.append(qos)
        with self._lock:
            for filt, qos in new_subs:
                self._subs.append(_Sub(cid, filt, qos))
            # 订阅后立刻补发匹配的 retained 消息
            for filt, _ in new_subs:
                for topic, msg in self._retained.items():
                    if topic_matches(filt, topic):
                        conn.sendall(publish_packet(topic, msg.payload, 0, True))
        conn.sendall(suback_packet(pid, granted))

    def route(self, msg: Message) -> None:
        if msg.retain:
            with self._lock:
                if msg.payload:
                    self._retained[msg.topic] = msg
                else:
                    self._retained.pop(msg.topic, None)
        self.stats["published"] += 1
        if self.on_message:
            self.on_message(msg)

        with self._lock:
            targets = {s.client_id for s in self._subs if topic_matches(s.filt, msg.topic)}
            conns = [(cid, self._clients.get(cid)) for cid in targets]
        for cid, conn in conns:
            if conn is None:
                continue
            try:
                conn.sendall(publish_packet(msg.topic, msg.payload, 0, msg.retain))
                self.stats["delivered"] += 1
            except OSError:
                pass


# ── Client ──────────────────────────────────────────────────
class Client:
    """带断线重连与离线缓存的 MQTT 客户端。

    链路一断就把消息压进 `_pending`，重连成功后按顺序补发——
    工地网络本来就不稳，丢一条遥测比晚一条糟得多。
    """

    def __init__(self, client_id: str, host: str = "127.0.0.1", port: int = 1883,
                 keepalive: int = 60, max_pending: int = 500):
        self.client_id = client_id
        self.host, self.port, self.keepalive = host, port, keepalive
        self._sock: socket.socket | None = None
        self._lock = threading.Lock()
        self._pid = 0
        self._pending: list[tuple[str, bytes, bool]] = []   # (topic, payload, retain)
        self._max_pending = max_pending
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.handlers: list[tuple[str, callable]] = []
        self.connected = False
        self.stats = {"sent": 0, "dropped": 0, "reconnects": 0, "buffered": 0}

    # -- 连接管理 --------------------------------------------------
    def connect(self, timeout: float = 2.0) -> bool:
        try:
            s = socket.create_connection((self.host, self.port), timeout=timeout)
            s.settimeout(None)
            s.sendall(connect_packet(self.client_id, self.keepalive))
            typ, _, body = read_packet(s)
            if typ != CONNACK or body[1] != CONNACK_ACCEPTED:
                s.close()
                return False
            self._sock = s
            self.connected = True
            for filt, qos in getattr(self, "_resub", []):
                self._send(subscribe_packet(self._next_pid(), [(filt, qos)]))
            self._flush()
            return True
        except (OSError, MQTTError, IndexError):
            self.connected = False
            return False

    def _flush(self) -> None:
        if not self._pending:
            return
        with self._lock:
            pending, self._pending = self._pending, []
        for topic, payload, retain in pending:
            self.publish(topic, payload, retain=retain)
        with self._lock:
            self.stats["buffered"] = len(self._pending)

    def _ensure(self) -> bool:
        if self.connected and self._sock:
            return True
        self.stats["reconnects"] += 1
        return self.connect()

    def _next_pid(self) -> int:
        self._pid = (self._pid % 65535) + 1
        return self._pid

    def _send(self, data: bytes) -> bool:
        if not self._sock:
            return False
        try:
            self._sock.sendall(data)
            return True
        except OSError:
            self.connected = False
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
            return False

    # -- 发布 / 订阅 -----------------------------------------------
    def publish(self, topic: str, payload: bytes | str, qos: int = 0,
                retain: bool = False) -> bool:
        if isinstance(payload, str):
            payload = payload.encode("utf-8")
        if not self._ensure():
            self._buffer(topic, payload, retain)
            return False
        ok = self._send(publish_packet(topic, payload, qos, retain,
                                       self._next_pid() if qos else 0))
        if ok:
            self.stats["sent"] += 1
        else:
            self._buffer(topic, payload, retain)
        return ok

    def _buffer(self, topic: str, payload: bytes, retain: bool) -> None:
        if self._max_pending <= 0:
            # 内存缓存关闭：由 Uploader 落到 SQLite spool，进程重启也不丢
            self.stats["dropped"] += 1
            return
        with self._lock:
            if len(self._pending) >= self._max_pending:
                self._pending.pop(0)          # 丢最旧的，保住最新的现场状态
                self.stats["dropped"] += 1
            self._pending.append((topic, payload, retain))
        self.stats["buffered"] = len(self._pending)

    def subscribe(self, filt: str, qos: int = 0, handler=None) -> None:
        if not hasattr(self, "_resub"):
            self._resub: list[tuple[str, int]] = []
        self._resub.append((filt, qos))
        if handler:
            self.handlers.append((filt, handler))
        self._send(subscribe_packet(self._next_pid(), [(filt, qos)]))

    def start(self) -> None:
        """后台线程：收消息 + keepalive。"""
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        last_ping = time.time()
        while not self._stop.is_set():
            if not self.connected:
                if not self.connect():
                    time.sleep(1.0)
                    continue
            assert self._sock
            try:
                self._sock.settimeout(1.0)
                typ, flags, body = read_packet(self._sock)
                if typ == PUBLISH:
                    msg = parse_publish(flags, body)
                    for filt, h in self.handlers:
                        if topic_matches(filt, msg.topic):
                            h(msg)
                elif typ == PINGRESP:
                    pass
            except socket.timeout:
                if time.time() - last_ping > self.keepalive * 0.7:
                    self._send(pingreq_packet())
                    last_ping = time.time()
            except (ConnectionError, OSError, MQTTError, struct.error):
                self.connected = False
                time.sleep(0.5)

    def stop(self) -> None:
        self._stop.set()
        if self._sock:
            try:
                self._sock.sendall(disconnect_packet())
                self._sock.close()
            except OSError:
                pass
        self.connected = False
