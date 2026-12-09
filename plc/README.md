# TIA Portal 侧程序块

这五个文件是从 TIA Portal 导出的源文本（External source files），
在博途里用 **外部源文件 → 从源生成块** 即可导入，不需要手抄。

| 文件 | 类型 | 作用 | Python 对应实现 |
|---|---|---|---|
| `FB_AI_Filter.scl` | FB | 一阶低通滤波 | `gateway/plc_logic.py::FirstOrderFilter` |
| `FB_Alarm.scl` | FB | 越限报警（回差 + 确认延时） | `gateway/plc_logic.py::Alarm` |
| `FB_Interlock.scl` | FB | 塔机安全联锁 | `gateway/plc_logic.py::TowerCrane` |
| `FC_Scale.scl` | FC | 模拟量工程量换算 | `gateway/devices.py::Analog.raw_to_eng` |
| `DB_Points.scl` | DB | 点位数据块 | `gateway/devices.py::SLAVES` |

## 为什么要有 Python 镜像

`plc/*.scl` 和 `gateway/plc_logic.py` 是同一套逻辑的两份实现，
**行为必须一致**。这么做的好处：

1. 不用装 TIA Portal 也能跑单测（`tests/test_logic.py` 15 个用例）
2. 改了算法先改 Python、跑通测试、再同步到 SCL，比在博途里反复下载调试快得多
3. 面试时可以直接演示「这套联锁逻辑是怎么验证的」

## 导入注意

- `FB_Alarm.scl` 里的 `TON_TIME` 是博途的多重背景定时器类型名，
  在 S7-1200 V4.x 上如果报错，改成 `IEC_TIMER` 或直接用 `TON` 单背景
- `DB_Points.scl` 的数组下标用 `1..6`，与从站号对应，不要改成 `0..5`
- 导入后记得在 OB1 里调用三个 FB，并给它们分配背景 DB
