"""智慧工地设备点表：6 台从站、8 个模拟量、DI/DO 位定义。

点表是整个项目的「单一事实来源」——PLC 程序、网关轮询、HMI 画面、
云平台物模型都从这份定义生成，改点表只需要改这里。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Analog:
    """模拟量通道：工程量 ↔ 寄存器原始值的换算关系。"""

    key: str
    name: str
    unit: str
    reg: int          # 保持寄存器地址（0 基）
    scale: float = 10.0   # 原始值 = 工程量 * scale
    offset: float = 0.0   # 工程量 = 原始 / scale + offset
    lo: float = 0.0       # 工程量下限（用于仿真与报警）
    hi: float = 100.0
    nom: float | None = None   # 典型工况值：仿真围绕它波动，报警才有意义

    @property
    def nominal(self) -> float:
        return self.nom if self.nom is not None else (self.lo + self.hi) / 2

    def raw_to_eng(self, raw: int) -> float:
        return raw / self.scale + self.offset

    def eng_to_raw(self, eng: float) -> int:
        return max(0, min(65535, int(round((eng - self.offset) * self.scale))))


@dataclass
class Slave:
    """一台从站设备。"""

    unit: int                 # Modbus 从站地址
    name: str
    area: str                 # 所属分区
    analogs: list[Analog]
    status_reg: int = 100     # 状态字寄存器（DI 打包）
    di_bits: dict[int, str] = field(default_factory=dict)
    coil_base: int = 0        # DO 线圈起始地址
    do_names: dict[int, str] = field(default_factory=dict)
    area_slug: str = ""       # MQTT 主题用的 ascii 分区号，留空则自动推导

    def __post_init__(self) -> None:
        if not self.area_slug:
            # MQTT 主题用 ascii，避免中文分区名在部分 broker / 抓包工具里乱码
            self.area_slug = {
                "环境监测区": "env", "塔机安全区": "tower", "配电区": "power",
            }.get(self.area, f"area{self.unit}")

    @property
    def max_reg(self) -> int:
        return max([self.status_reg] + [a.reg for a in self.analogs])


# ---------------------------------------------------------------- 温湿度
S1 = Slave(
    unit=1, name="温湿度变送器", area="环境监测区",
    analogs=[
        Analog("temp", "环境温度", "℃", reg=0, scale=10.0, lo=-20, hi=60, nom=22.5),
        Analog("humi", "环境湿度", "%RH", reg=1, scale=10.0, lo=0, hi=100, nom=60),
    ],
    status_reg=100,
    di_bits={0: "设备在线", 1: "传感器故障", 2: "探头断线"},
    do_names={0: "柜内加热器"},
)

# ---------------------------------------------------------------- 扬尘
S2 = Slave(
    unit=2, name="扬尘监测仪", area="环境监测区",
    analogs=[
        Analog("pm25", "PM2.5", "μg/m³", reg=0, scale=1.0, lo=0, hi=500, nom=35),
        Analog("pm10", "PM10", "μg/m³", reg=1, scale=1.0, lo=0, hi=600, nom=58),
    ],
    status_reg=100,
    di_bits={0: "设备在线", 1: "采样泵运行", 2: "滤纸耗尽"},
    do_names={0: "喷淋泵", 1: "雾炮机"},
)

# ---------------------------------------------------------------- 噪声
S3 = Slave(
    unit=3, name="噪声监测仪", area="环境监测区",
    analogs=[
        Analog("noise", "场界噪声", "dB(A)", reg=0, scale=10.0, lo=30, hi=120, nom=55),
    ],
    status_reg=100,
    di_bits={0: "设备在线", 1: "超限标志"},
    do_names={0: "降噪提示灯"},
)

# ---------------------------------------------------------------- 塔机幅度/重量
S4 = Slave(
    unit=4, name="塔机幅度重量传感器", area="塔机安全区",
    analogs=[
        Analog("radius", "小车幅度", "m", reg=0, scale=10.0, lo=0, hi=60, nom=22),
        Analog("load", "起吊重量", "t", reg=1, scale=100.0, lo=0, hi=8, nom=2.0),
    ],
    status_reg=100,
    di_bits={0: "设备在线", 1: "力矩限位", 2: "高度限位", 3: "幅度限位",
             4: "回转限位", 5: "急停按下"},
    do_names={0: "起升使能", 1: "变幅使能", 2: "回转使能", 3: "制动器释放"},
)

# ---------------------------------------------------------------- 塔机力矩/风速
S5 = Slave(
    unit=5, name="塔机力矩风速仪", area="塔机安全区",
    analogs=[
        Analog("torque", "力矩百分比", "%", reg=0, scale=10.0, lo=0, hi=130, nom=55),
        Analog("wind", "瞬时风速", "m/s", reg=1, scale=10.0, lo=0, hi=40, nom=4.5),
    ],
    status_reg=100,
    di_bits={0: "设备在线", 1: "超力矩", 2: "风速超限", 3: "防风预警"},
    do_names={0: "风速报警器", 1: "防风锚定"},
)

# ---------------------------------------------------------------- 配电箱
S6 = Slave(
    unit=6, name="配电箱电参数仪表", area="配电区",
    analogs=[
        Analog("volt", "母线电压", "V", reg=0, scale=1.0, lo=0, hi=450, nom=380),
        Analog("curr", "总电流", "A", reg=1, scale=10.0, lo=0, hi=200, nom=45),
        Analog("power", "有功功率", "kW", reg=2, scale=10.0, lo=0, hi=100, nom=25),
    ],
    status_reg=100,
    di_bits={0: "设备在线", 1: "主断路器合闸", 2: "漏电报警", 3: "过载报警"},
    do_names={0: "总闸分励脱扣", 1: "备用照明"},
)

SLAVES: list[Slave] = [S1, S2, S3, S4, S5, S6]
BY_UNIT = {s.unit: s for s in SLAVES}


def all_analogs() -> list[tuple[Slave, Analog]]:
    return [(s, a) for s in SLAVES for a in s.analogs]


def point_summary() -> dict[str, int]:
    """点位统计——简历里那个「64 点」就是从这里算出来的。"""
    di = sum(len(s.di_bits) for s in SLAVES)
    do = sum(len(s.do_names) for s in SLAVES)
    ai = sum(len(s.analogs) for s in SLAVES)
    return {"DI": di, "DO": do, "AI": ai, "total": di + do + ai}


if __name__ == "__main__":
    print(f"从站 {len(SLAVES)} 台，点位统计 {point_summary()}")
    for s in SLAVES:
        print(f"  [{s.unit}] {s.name}（{s.area}）AI={len(s.analogs)} "
              f"DI={len(s.di_bits)} DO={len(s.do_names)}")
