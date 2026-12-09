<div align="center">

# smart-site-plc-gateway

**智慧工地：Modbus 采集 · 安全联锁 · MQTT 上云的端到端参考实现**

把塔机、扬尘、噪声、配电箱的现场数据采上来，在端侧做联锁，再打到云端。
纯标准库，`git clone` 之后不需要 `pip install`；自带 6 台 Modbus 从站仿真器和内嵌 MQTT Broker，
**没有硬件也能把整条链路跑通**。

[![License](https://img.shields.io/badge/license-MIT-2ea44f?style=flat-square)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.9%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![Tests](https://img.shields.io/badge/tests-90%20passing-2ea44f?style=flat-square)](tests/)
[![Points](https://img.shields.io/badge/points-46%20%28DI22%20DO12%20AI12%29-0969da?style=flat-square)](docs/io-table.md)
[![Dependencies](https://img.shields.io/badge/dependencies-0-2ea44f?style=flat-square)](#环境要求)

[简体中文](README.md) · [English](README.en.md) · [更新日志](CHANGELOG.md) · [贡献指南](CONTRIBUTING.md)

</div>

---

## 📖 项目是什么？

一个可完整运行、可逐层验证的**工业数据网关参考实现**：现场设备说 Modbus TCP，
平台说 MQTT，中间这一层负责轮询、换算、联锁、落库、断网续传。

| 组成部分 | 内容 |
|---|---|
| **现场采集** | Modbus TCP 主站，支持 `0x01/0x02/0x03/0x04/0x05/0x06/0x10` 七个功能码；6 台从站、46 个点位（DI 22 / DO 12 / AI 12） |
| **现场仿真** | 每台从站一个独立 TCP 服务（端口 5020–5025），带物理量的正弦/漂移/噪声模型和三种故障注入 |
| **安全联锁** | 风速超限禁起升、力矩超限禁变幅、超载禁起升；阈值可配，逻辑对应 PLC 侧 `FB_Interlock` |
| **消息层** | MQTT 3.1.1 的最小实现：协议编解码 + **内嵌 Broker** + 带断线重连的 Client（QoS 0/1、retain、通配符 `+` `#`） |
| **持久化** | SQLite：快照、历史、报警日志、离线 spool；Broker 不可达时入队，恢复后按序补发 |
| **监控看板** | 只读网页面板 `python -m gateway.web`：点位实时值、趋势、质量位、报警、缓冲待传一页看全；单文件零依赖 |
| **PLC 侧** | 5 个 SCL 功能块（TIA Portal 可直接导入），把联锁逻辑落到真实控制器 |
| **演示** | `python -m gateway.cli demo` 一条命令跑完「起从站 → 起 Broker → 订阅 → 网关采样 → 统计」 |

**适合谁**：要做智慧工地/工业网关原型的工程师、学习 Modbus/MQTT 协议细节的同学、
想在没有 PLC 硬件的情况下验证联锁逻辑的人。
**不适合谁**：直接用于生产现场的采集程序——没有做设备鉴权、TLS、看门狗与多实例部署，
这些属于具体项目的工程化工作。

## 📸 截图

| 端到端演示 | 46 点 IO 点位表 |
|---|---|
| ![demo](screenshots/01-demo.png) | ![points](screenshots/02-points.png) |

| 90 个单元测试 | 历史数据查询 |
|---|---|
| ![tests](screenshots/03-tests.png) | ![history](screenshots/04-history.png) |

> 截图内容为仓库内真实命令输出。

## 💡 为什么开发这个项目？

智慧工地的现场数据通常长这样：几台传感器挂在 485 总线上，塔机有自己的安全监控仪，
配电箱有电参数表，各自说各自的 Modbus；平台侧要的是结构化、可订阅的 MQTT 主题。

真正麻烦的从来不是"读一个寄存器"，而是四件事：

1. **协议碎片化**：同一现场 6 个从站，寄存器地址、缩放系数、数据类型各不相同，
   点位定义散落在 Excel、PLC 变量表和代码里，改一处漏三处；
2. **联锁必须在端侧**：等数据上云再判断"风速超限"已经晚了，联锁要跑在靠近设备的一侧；
3. **网络不可靠**：工地 4G 会断，断网期间的数据不能丢，也不能乱序补发；
4. **没有硬件就没法开发**：调试一天，等设备到货一周。

这个项目把这四件事都做成了可运行的代码：点位表单一事实来源、联锁在网关内生效、
离线 spool + 重连补发、以及一套能替代硬件的从站仿真器。

## 🎯 项目目标

1. **零依赖可复现**：任何装了 Python 3.9+ 的机器，一条命令跑通整条链路。
2. **点位表单一事实来源**：`gateway/devices.py` 是唯一来源，文档与 CSV 由工具生成。
3. **联锁可测**：安全逻辑不靠"现场试"，靠单元测试和故障注入。
4. **协议透明**：Modbus 与 MQTT 都自己实现，能看清每一帧字节，而不是只会调库。

## ✨ 核心功能

- **Modbus TCP 主站**：功能码 0x01–0x06、0x10；异常码 1–4 有明确异常类型；
  超时、重试、连接复用。
- **6 台从站仿真器**：温湿度、扬尘、噪声、塔机幅度重量、塔机力矩风速、配电箱电参数；
  每台独立端口、独立线程、可注入超时/异常码/掉线故障。
- **安全联锁**（参考 GB 5144 的基本要求）：

  | 规则 | 阈值 | 动作 |
  |---|---|---|
  | 风速联锁 | ≥ 12.0 m/s 或风速报警位 | 禁止起升 |
  | 力矩联锁 | ≥ 110 % 额定力矩 | 禁止变幅与起升 |
  | 超载联锁 | ≥ 6.0 t | 禁止起升 |

  规则对象会记录触发原因（如 `风速 13.2 m/s ≥ 12.0 m/s，禁止起升`），随报警一起上报。
- **内嵌 MQTT Broker**：QoS 0/1、retain、遗嘱、通配符订阅、Keepalive；
  适合在单机上把链路跑通，省掉一台 mosquitto。
- **断网续传**：上报失败写入 SQLite `spool` 表，Broker 恢复后按入队顺序补发并标记确认。
- **历史与报警**：`history` 命令查任意点位时序，`alarm_log` 记录联锁触发。
- **只读网页看板**：`python -m gateway.web` 起一个面板，浏览器打开就是现场大屏——
  点位实时值、20 秒趋势、质量位、报警流水、缓冲待传、网关统计。
  数据库以 `file:...?mode=ro` 只读打开，不与采集进程争写锁；
  `--once` 不开服务器，直接把数据内联进 HTML 输出静态快照。
- **PLC 侧 SCL**：`plc/` 下 5 个功能块与网关内的联锁逻辑一一对应，方便对照实现。

## 🧭 架构

```mermaid
flowchart LR
    subgraph FIELD["现场层"]
      S1["温湿度 / 扬尘 / 噪声<br/>Modbus TCP 5020–5022"]
      S2["塔机传感器<br/>Modbus TCP 5023–5024"]
      S3["配电箱电表<br/>Modbus TCP 5025"]
    end

    subgraph GW["网关（本仓库）"]
      P["poller<br/>轮询 + 重试"] --> C["换算 / 快照"]
      C --> L["plc_logic<br/>安全联锁"]
      L --> ST["store<br/>SQLite 快照 / 历史 / spool"]
      C --> U["uploader<br/>主题分发 + QoS + retain"]
    end

    S1 --> P
    S2 --> P
    S3 --> P
    U --> B["MQTT Broker<br/>（内嵌或现场 mosquitto）"]
    B --> CLOUD["平台 / Node-RED / Grafana"]
    L -. 报警 .-> U
    ST -. 只读 .-> W["web<br/>网页看板"]
```

## 🏗️ 项目结构

```text
smart-site-plc-gateway/
├── gateway/
│   ├── devices.py       点位表（单一事实来源）：6 从站 / 46 点 / 换算系数
│   ├── modbus.py        Modbus TCP 编解码：PDU、异常码、客户端
│   ├── mqtt.py          MQTT 3.1.1：编解码、Broker、Client
│   ├── simulator.py     6 台从站仿真器 + 故障注入
│   ├── poller.py        轮询调度、重试、快照
│   ├── plc_logic.py     联锁规则、滤波、报警
│   ├── store.py         SQLite：snapshot / history / alarm_log / spool
│   ├── uploader.py      主题映射、批量上报、离线 spool
│   ├── web.py           只读网页看板：点位 / 趋势 / 报警 / spool
│   └── cli.py           demo / points / sim / poll / broker / bridge / history
├── plc/                 5 个 SCL 功能块 + 导入说明
├── tests/               90 个单元测试
├── docs/                架构、协议、点位表、部署、排障、网页看板
├── tools/gen_io_table.py 由 devices.py 生成 docs/io-table.md 与 .csv
└── run_demo.sh          一键演示脚本
```

## ⚙️ 环境要求

| 项 | 要求 |
|---|---|
| Python | 3.9 及以上（本地在 3.15 上跑通全部 90 个测试；[`docs/ci.yml`](docs/ci.yml) 提供 3.9–3.13 矩阵模板） |
| 第三方依赖 | **无**，不需要 `pip install` |
| 操作系统 | Windows / Linux / macOS |
| 网络 | 仅本机回环；demo 只用 `127.0.0.1` 的 TCP 端口 |
| 可选 | mosquitto / EMQX（用现场 Broker 替代内嵌 Broker）、TIA Portal（导入 SCL） |

## 📥 下载项目

```bash
git clone https://github.com/passlife02/smart-site-plc-gateway.git
cd smart-site-plc-gateway
```

## 📦 安装依赖

没有依赖需要安装。验证环境：

```bash
python --version    # 3.9+
python -m gateway.cli points
```

## 🚀 启动项目

```bash
# 一条命令跑通整条链路（约 30 秒）
python -m gateway.cli demo

# 浏览器看实时数据（另开一个终端，默认 http://127.0.0.1:8080）
python -m gateway.web --db demo.db --port 8080

# 不开服务器，直接输出静态快照（写文档 / 贴周报）
python -m gateway.web --db demo.db --once > panel.html

# 只起仿真从站，配合现场工具/自己的代码调试（默认端口 5020–5025）
python -m gateway.cli sim --port 5020

# 只轮询，不起 MQTT：把读数打到控制台
python -m gateway.cli poll --cycles 3

# 用现场 Broker，把数据打到真实平台
python -m gateway.cli bridge --mqtt-host 192.168.1.10 --mqtt-port 1883 --k 0.25

# 查历史与点位表
python -m gateway.cli history temp --limit 40
python -m gateway.cli points
```

示例输出：

```text
=== 智慧工地网关 · 端到端演示 ===

[1/4] 仿真从站已起，端口 5020-5025
[2/4] 内置 MQTT Broker 已起，端口 54988
[3/4] 订阅端已连，订阅 site/#
[4/4] 网关已起，序列 demo.db

  周期1   读数12  耗时 103.5ms  ↑  累计主题4    报警0
  ...
Broker 统计：{'connections': 2, 'published': 84, 'delivered': 84}
```

## 🔧 配置说明

### 1. 命令行参数

| 命令 | 参数 | 说明 |
|---|---|---|
| `demo` | `--port` `--site` `--db` `--cycles` `--interval` `--k` | 端到端演示：从站 + Broker + 订阅 + 网关 |
| `points` | — | 打印 46 点 IO 点位表 |
| `sim` | `--port` | 起 6 台仿真从站（起始端口，默认 5020） |
| `poll` | `--cycles` `--interval` `--k` | 只采集，不起 MQTT |
| `broker` | `--host` `--port` | 只起内嵌 MQTT Broker（默认 1883） |
| `bridge` | `--host` `--port` `--mqtt-host` `--mqtt-port` `--site` `--db` `--interval` `--k` | 轮询 + 联锁 + 上报 |
| `history` | `key` `--db` `--limit` | 查某点位历史 |
| `web` | `--db` `--host` `--port` `--once` | 只读看板：起服务或输出静态快照 |

`--k` 是仿真数据的变化系数（默认 0.25），用来调"现场有多活跃"。

### 2. 点位表（唯一需要编辑的数据文件）

`gateway/devices.py` 中的 `SLAVES` 描述每台从站：`unit`、`name`、`area`、寄存器映射、
缩放系数、单位与量程。改完后：

```bash
python tools/gen_io_table.py     # 重新生成 docs/io-table.md 与 docs/io-table.csv
python -m gateway.cli points     # 终端里核对
```

文档里的点位表不要手改——它是生成产物。

### 3. MQTT 主题约定

| 主题 | 载荷 | retain |
|---|---|---|
| `site/{site}/uplink` | 整包快照（所有点位），下游只解析这一个即可 | 否 |
| `site/{site}/{area}/{key}` | 单点值，方便 Grafana / Node-RED 直接订阅 | 否 |
| `site/{site}/alarm` | 报警事件（联锁触发、恢复） | 否 |
| `site/{site}/status/online` | 网关在线标志（遗嘱的替代） | 是 |

### 4. 环境变量与外部服务

本项目**不读取环境变量**；Broker 地址、端口、站点名全部通过命令行参数传入。
SQLite 文件默认 `smart_site.db`，demo 使用 `demo.db`（已在 `.gitignore` 中忽略）。

### 5. PLC 侧

`plc/*.scl` 可直接在 TIA Portal 中以外部源导入。联锁阈值与网关侧保持一致，
修改阈值时两边都要改——这是本仓库唯一没有做成单一事实来源的地方，原因见
[`docs/architecture.md`](docs/architecture.md)。

## 🧪 测试

```bash
python -m unittest discover -s tests -q
# Ran 90 tests in 18.587s
# OK
```

| 文件 | 覆盖内容 | 用例数 |
|---|---|---|
| `test_modbus.py` | 编解码、异常码、超时、量程边界 | 20 |
| `test_simulator.py` | 寄存器/线圈读写、三种故障注入、TCP 往返 | 13 |
| `test_logic.py` | 联锁阈值与组合、滤波抑制尖峰、迟滞保持 | 14 |
| `test_mqtt.py` | 剩余长度边界、通配符、QoS 1、retain、离线缓冲、Broker 统计 | 14 |
| `test_poller.py` | 点位汇总、工程单位换算、读取与从站故障标记 | 10 |
| `test_store.py` | 快照/历史/报警/spool 生命周期 | 6 |
| `test_uploader.py` | 主题映射、离线入队、恢复补发 | 7 |
| `test_web.py` | 看板页面、快照结构、health 计数、404、库缺失不崩、`--once` | 6 |

测试里真开 socket（Modbus 与 MQTT 都走本机回环），所以整套跑完约 18 秒，而不是毫秒级 mock。

仓库附了 GitHub Actions 工作流模板 [`docs/ci.yml`](docs/ci.yml)，复制到 `.github/workflows/ci.yml` 即可启用
Python 3.9–3.13 矩阵。

## 📚 文档

| 文件 | 内容 |
|---|---|
| [docs/architecture.md](docs/architecture.md) | 分层、线程模型、数据流、为什么这样切模块 |
| [docs/protocol.md](docs/protocol.md) | Modbus 功能码/异常码、MQTT 报文、主题设计 |
| [docs/io-table.md](docs/io-table.md) | 46 点 IO 表（由 `tools/gen_io_table.py` 生成） |
| [docs/io-table.csv](docs/io-table.csv) | 同上，CSV 版本，便于导入 Excel/PLC |
| [docs/web-panel.md](docs/web-panel.md) | 网页看板：为什么只读、端点表、实现取舍、已知边界 |
| [docs/deploy.md](docs/deploy.md) | 本机/边缘盒子/现场 Broker 的部署方式 |
| [docs/troubleshooting.md](docs/troubleshooting.md) | 读不到数、断线、QoS 1 重复、spool 不补发等 |
| [plc/README.md](plc/README.md) | SCL 功能块导入与变量映射 |

## 🗺️ 路线图

**已完成（v1.0.0 / v1.1.0）**

- [x] Modbus TCP 主站与 6 台从站仿真器
- [x] 内嵌 MQTT 3.1.1 Broker 与 Client
- [x] 轮询、换算、安全联锁、SQLite 落库
- [x] 离线 spool 与重连补发
- [x] 只读网页看板（点位 / 趋势 / 报警，单文件零依赖）
- [x] 90 个单元测试
- [x] PLC 侧 5 个 SCL 功能块
- [x] GitHub Actions 工作流模板（[`docs/ci.yml`](docs/ci.yml)）

**计划实现**

- [ ] 看板加鉴权与只读账号（当前默认只监听 `127.0.0.1`）
- [ ] TLS / 用户名密码（MQTT）与设备鉴权（Modbus 网关侧）
- [ ] 多站点配置化（当前站点名走 CLI）
- [ ] 可选把 SQLite 换成时序库（InfluxDB / TDengine）适配层
- [ ] 看门狗与 systemd / Docker 部署样例

## ⚠️ 已知限制

- **不是生产采集程序**：没有做设备鉴权、TLS、集群与灰度；用于参考实现与联调。
- **只覆盖本现场的协议子集**：Modbus RTU/ASCII、MQTT 5、Sparkplug B 都不在范围内。
- **PLC 与网关的联锁阈值是两份配置**：SCL 里的常量与 `plc_logic.py` 各写一次，
  因为 TIA 工程无法从 Python 生成；修改时需同步并跑 `test_logic.py`。
- **仿真器模型是简化的**：正弦 + 漂移 + 噪声，不代表真实设备的故障谱。
- **看板是只读的**：从页面下发指令（启停、置数）需要写权限、鉴权与审计，不在当前范围。

## 🤝 贡献

Issue / PR 欢迎。提交前请跑：

```bash
python -m unittest discover -s tests -q
python -m gateway.cli demo
```

详见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 🔒 安全

仓库不含任何真实凭据与现场地址。安全问题请按 [SECURITY.md](SECURITY.md) 私下报告。

## 📄 许可证

[MIT](LICENSE) © 2026 叶放

## ⭐ 支持项目

- 点一个 **Star**；
- 如果你有真实设备，欢迎提 Issue 补充「现场点位映射」的案例；
- 把联锁规则做成配置项的想法，欢迎在 [Discussions](https://github.com/passlife02/smart-site-plc-gateway/discussions) 里讨论。
