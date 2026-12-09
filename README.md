# 智慧工地 PLC 数据网关

把塔机、扬尘、噪声、配电箱的现场数据采上来，做安全联锁，再打到云平台。

**纯标准库实现，`git clone` 之后不需要 `pip install` 就能跑。**
自带六台 Modbus 从站仿真器和内嵌 MQTT Broker，没有硬件也能把整条链路跑通。

```bash
python -m gateway.cli demo
```

```
=== 智慧工地网关 · 端到端演示 ===

[1/4] 仿真从站已起，端口 5020-5025
[2/4] 内置 MQTT Broker 已起，端口 50655
[3/4] 订阅端已连，订阅 site/#
[4/4] 网关已起，序列 demo.db

  周期1   读数12  耗时 59.02ms  ↑  累计主题3    报警0
  周期2   读数12  耗时 41.77ms  ↑  累计主题19   报警0
  周期3   读数12  耗时 50.51ms  ↑  累计主题31   报警0
  周期4   读数12  耗时 63.01ms  ↑  累计主题46   报警0

最新快照点位：temp, humi, pm25, pm10, noise, radius, load, torque, wind, volt…
Broker 统计：{'connections': 2, 'published': 56, 'delivered': 56}
```

---

## 为什么做这个

智慧工地项目的现场数据一般长这样：几台传感器挂在 485 总线上，
塔机有自己的安全监控仪，配电箱有电参数表，各自说各自的 Modbus。
要把它们汇总上云，中间必须有一个网关负责「轮询、换算、判断、上报」。

难点不在「能读到数」，而在这几件事：

- **读不到的时候怎么办**——某一台从站掉线，不能让整条链路卡住
- **数在跳的时候怎么办**——原始值有毛刺，直接上报会让下游疯狂报警
- **网断了怎么办**——工地网络本来就是间歇性的，丢一段数据比晚一些严重
- **安全联锁**——风速超限必须真的禁掉起升，这个不能靠云端下发

这个仓库把这四件事都实现出来，并且**用仿真器把故障场景做成可复现的测试**。

## 功能

- **Modbus 协议栈**：CRC16、RTU 成帧、MBAP、功能码 01/03/04/05/06/10、完整异常码
- **六台从站仿真**：温湿度 / 扬尘 / 噪声 / 塔机幅度重量 / 塔机力矩风速 / 配电箱电参数，46 个点位
- **故障注入**：静默（不回包）、卡死（值不变）、强制异常码，用来复现现场三类故障
- **采集与控制**：一阶低通滤波、越限报警（回差 + 确认延时）、塔机安全联锁
- **MQTT 3.1.1**：协议编解码 + 内嵌 Broker（含 retained、通配符订阅）+ 客户端断线重连
- **本地存储**：SQLite 存快照 / 历史 / 报警台账 / 待上传队列，断网落库、恢复补传
- **TIA Portal 程序块**：`plc/*.scl` 五个源文件，可直接导入博途
- **84 个单元测试**，全部标准库 `unittest`，不需要 pytest

## 架构

```
 Modbus TCP                                        MQTT
  从站1..6  ──►  poller.py  ──►  uploader.py  ──────────►  Broker
                   │                 │
                   │                 └──► store.py (SQLite)
                   └──► plc_logic.py（滤波 / 报警 / 联锁）
                              │
                              └──► 与 plc/*.scl 行为一致
```

细节见 [docs/architecture.md](docs/architecture.md)。

## 快速开始

```bash
git clone https://github.com/passlife02/smart-site-plc-gateway.git
cd smart-site-plc-gateway

python -m gateway.cli demo          # 一条命令跑完整链路
python -m gateway.cli points        # 打印 46 点 IO 表
python -m gateway.cli poll --cycles 5
python -m unittest discover -s tests -v
```

需要 Python 3.9+。没有第三方依赖。

## 点位表

**46 点**：DI 22 / DO 12 / AI 12，分布在三个分区。

| 从站 | 设备 | 分区 | AI 通道 |
|---|---|---|---|
| 1 | 温湿度变送器 | 环境监测区 | temp, humi |
| 2 | 扬尘监测仪 | 环境监测区 | pm25, pm10 |
| 3 | 噪声监测仪 | 环境监测区 | noise |
| 4 | 塔机幅度重量传感器 | 塔机安全区 | radius, load |
| 5 | 塔机力矩风速仪 | 塔机安全区 | torque, wind |
| 6 | 配电箱电参数仪表 | 配电区 | volt, curr, power |

完整表在 [docs/io-table.md](docs/io-table.md)，由
`python tools/gen_io_table.py --write` 从代码生成——点表只有一处定义，
文档不会和代码对不上。

## 数据流

一次采集周期：

```
读 6 台从站 → 原始码值 ÷ scale → 一阶滤波 → 逐通道判报警 → 推导联锁输出
   → 写 SQLite（历史 + 报警台账）
   → MQTT 发整包 site/{site}/uplink
   → MQTT 发单点 site/{site}/{area}/{key}
   → 失败则进 spool 表，恢复后补传
```

MQTT 主题：

| 主题 | retain | 说明 |
|---|---|---|
| `site/{site}/uplink` | ✅ | 整包快照 |
| `site/{site}/{area}/{key}` | ✅ | 单点值（area: env / tower / power） |
| `site/{site}/alarm` | ❌ | 报警事件 |
| `site/{site}/status/online` | ✅ | 网关在线标志 |

格式见 [docs/protocol.md](docs/protocol.md)。

## 安全联锁

塔机部分依据 GB 5144 的基本要求：

| 条件 | 动作 |
|---|---|
| 风速 ≥ 12.0 m/s | 禁起升 |
| 力矩 ≥ 110 % | 禁起升 + 禁变幅 |
| 吊重 ≥ 6.0 t | 禁起升 |

输出用「允许」语义（`hoist_enable`）而不是「禁止位」，掉电或通讯中断
时默认落到不允许，比反过来安全。

## 那三个坑

联调时真遇到、并且都在代码和测试里留了痕迹的问题：

1. **从站地址冲突 → 随机轮询超时**（两台从站拨码设成同一个地址，
   同时应答同一个请求）
2. **4~20mA 量程标定偏移**（把 4mA 当成零点，输出整体低 20%）
3. **PLC 与网关寄存器映射错位**（PLC 存 `Int×10`，网关按 1:1 读，
   温度 22.5 变成 225）

每一件的定位过程和根因写在 [docs/troubleshooting.md](docs/troubleshooting.md)。
功能列表谁都能写，排障过程是练出来的。

## 测试

```bash
python -m unittest discover -s tests -v
```

84 个用例，覆盖：

| 文件 | 覆盖内容 | 用例数 |
|---|---|---|
| `test_modbus.py` | CRC 标准向量、RTU 成帧、MBAP、PDU、异常码 | 20 |
| `test_simulator.py` | 寄存器/线圈读写、三种故障注入、TCP 往返 | 17 |
| `test_logic.py` | 滤波收敛、报警回差与延时、联锁组合 | 16 |
| `test_mqtt.py` | 变长长度边界、通配符、retained、断线缓存 | 13 |
| `test_store.py` | 快照/历史/报警/队列 | 6 |
| `test_poller.py` | 真实 TCP 轮询、工程量范围、越限联锁 | 11 |
| `test_uploader.py` | 组包格式、主题、断网落库、补传 | 9 |

## 目录

```
gateway/            主程序
  modbus.py         协议栈
  devices.py        点表（单一事实来源）
  simulator.py      从站仿真 + 故障注入
  poller.py         采集与换算
  plc_logic.py      控制逻辑（与 plc/*.scl 对应）
  mqtt.py           MQTT 编解码 + Broker + Client
  store.py          SQLite 存储
  uploader.py       上云桥接
  cli.py            命令行入口
plc/                TIA Portal 程序块（SCL 源文件）
docs/               架构 / 协议 / 点表 / 排障 / 部署
tests/              84 个单测
tools/              点表生成脚本
```

## 路线图

- [ ] Modbus RTU 串口（当前只有 RTU-over-TCP，没有 pyserial）
- [ ] OPC UA 客户端
- [ ] MQTT TLS 与用户名密码认证
- [ ] HMI 参数页的寄存器下发（当前 `write_single` 只做了协议层）
- [ ] Prometheus 指标导出

## 许可

MIT，见 [LICENSE](LICENSE)。
