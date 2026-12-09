"""PLC 控制逻辑的 Python 镜像。

这里的三块逻辑和 plc/*.scl 里的 FB 一一对应，行为必须一致——
所以把它单独抽出来，就能在没有 TIA Portal 的机器上用单测验证，
也让「FAT 单机测试」有可自动化的部分。
"""

from __future__ import annotations

from dataclasses import dataclass, field


class FirstOrderFilter:
    """一阶低通滤波：y = y + K * (x - y)。

    对应 FB_AI_Filter。K 越小越平滑、响应越慢；
    现场用 0.25 是在 500ms 轮询下兼顾抑噪与跟随的折中值。
    """

    def __init__(self, k: float = 0.25):
        if not 0 < k <= 1:
            raise ValueError("K 必须落在 (0, 1]")
        self.k = k
        self._y: float | None = None

    def step(self, x: float) -> float:
        if self._y is None:
            self._y = x          # 首次采样直接采用，避免上电时从 0 缓慢爬升
        else:
            self._y += self.k * (x - self._y)
        return self._y

    def reset(self) -> None:
        self._y = None

    @property
    def value(self) -> float | None:
        return self._y


@dataclass
class Alarm:
    """越限报警，带回差与确认延时。

    对应 FB_Alarm。没有回差会在阈值附近反复跳变（现场叫「报警抖动」），
    没有确认延时则一个尖峰就报警。
    """

    key: str
    hi: float | None = None
    lo: float | None = None
    hysteresis: float = 1.0
    delay_s: float = 1.0
    _active_since: float | None = None
    _latched: bool = False

    def evaluate(self, value: float, now: float) -> bool:
        """返回报警是否处于激活状态。"""
        if self.hi is not None and value > self.hi:
            over = True
        elif self.hi is not None and value > self.hi - self.hysteresis:
            over = self._latched          # 回差区内保持原状态
        else:
            over = False

        under = False
        if self.lo is not None and value < self.lo:
            under = True
        elif self.lo is not None and value < self.lo + self.hysteresis:
            under = self._latched

        trip = over or under
        if trip:
            if self._active_since is None:
                self._active_since = now
            if now - self._active_since >= self.delay_s:
                self._latched = True
        else:
            self._active_since = None
            self._latched = False
        return self._latched

    @property
    def active(self) -> bool:
        return self._latched


@dataclass
class Interlock:
    """联锁：满足条件就禁止某个输出。

    对应 FB_Interlock。塔机这块的规则来自 GB 5144 的基本要求：
    风速超限禁起升、力矩超限禁变幅。
    """

    name: str
    enabled: bool = True
    reason: str = ""


@dataclass
class TowerCrane:
    """塔机安全联锁（对应 DB_Points 里的塔机段）。"""

    wind_limit: float = 12.0        # m/s，超过禁起升
    torque_limit: float = 110.0     # %，超过禁变幅
    load_limit: float = 6.0         # t
    _interlocks: list[Interlock] = field(default_factory=list)

    def evaluate(self, *, wind: float, torque: float, load: float,
                 wind_alarm: bool = False) -> dict[str, bool]:
        self._interlocks.clear()
        hoist = True
        trolley = True

        if wind >= self.wind_limit or wind_alarm:
            hoist = False
            self._interlocks.append(
                Interlock("风速联锁", True, f"风速 {wind:.1f} m/s ≥ {self.wind_limit} m/s，禁止起升")
            )
        if torque >= self.torque_limit:
            trolley = False
            hoist = False
            self._interlocks.append(
                Interlock("力矩联锁", True, f"力矩 {torque:.0f}% ≥ {self.torque_limit}%，禁止变幅与起升")
            )
        if load >= self.load_limit:
            hoist = False
            self._interlocks.append(
                Interlock("超载联锁", True, f"吊重 {load:.2f} t ≥ {self.load_limit} t，禁止起升")
            )

        return {"hoist_enable": hoist, "trolley_enable": trolley}

    @property
    def interlocks(self) -> list[Interlock]:
        return self._interlocks
