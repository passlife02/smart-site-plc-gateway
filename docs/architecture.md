# 架构

## 分层

```
┌──────────────────────────────────────────────────────────────┐
│  应用层   gateway/cli.py                                     │
│           points / sim / poll / broker / bridge / demo       │
├──────────────────────────────────────────────────────────────┤
│  上云层   gateway/uploader.py   gateway/mqtt.py              │
│           组包 · 主题发布 · 断线落库 · 恢复补传 · 内嵌 Broker   │
├──────────────────────────────────────────────────────────────┤
│  存储层   gateway/store.py                                   │
│           快照 / 历史 / 报警台账 / 待上传队列（SQLite）        │
├──────────────────────────────────────────────────────────────┤
│  控制层   gateway/plc_logic.py                               │
│           一阶滤波 · 越限报警（回差+延时）· 塔机联锁           │
├──────────────────────────────────────────────────────────────┤
│  采集层   gateway/poller.py   gateway/devices.py             │
│          Modbus TCP 轮询 · 工程量换算 · 点表定义               │
├──────────────────────────────────────────────────────────────┤
│  协议层   gateway/modbus.py   gateway/simulator.py           │
│          CRC16 · RTU 帧 · MBAP · PDU · 6 台从站仿真          │
└──────────────────────────────────────────────────────────────┘
```

## 一次采集周期做了什么

```
Poller.cycle()
  │
  ├─ for 每台从站 (unit 1..6)
  │     ModbusTcpMaster.read_holding(0, max_reg+1)
  │        ├─ 成功 → Analog.raw_to_eng()  原始值 → 工程量
  │        │        └─ FirstOrderFilter.step()  平滑
  │        └─ 失败 → Reading(valid=False, error=...)
  │                 保留上次滤波值，不让 UI 跳成 0
  │
  ├─ Alarm.evaluate()  逐通道判越限（带回差与延时）
  └─ TowerCrane.evaluate()  由风速/力矩/吊重推导联锁输出

Uploader.push(snapshot)
  ├─ store.save_snapshot()   历史 + 报警台账
  ├─ publish site/{site}/uplink         整包（retain）
  ├─ publish site/{site}/{area}/{key}   单点（retain）
  ├─ publish site/{site}/alarm          报警事件
  ├─ publish site/{site}/status/online  在线标志（retain）
  └─ 失败 → store.spool_add()           断网落库，恢复后补传
```

## 几个刻意的设计选择

**短连接而不是长连接。**
`ModbusTcpMaster` 每次请求都新建连接。工地现场从站会掉电、会重启，
长连接在一端重启后会僵死，主站只能等超时；短连接天然能从这种状态里恢复，
代价是每周期多几次 TCP 握手（实测 6 台从站全轮询约 50–70 ms，完全够用）。

**滤波值在通讯故障时保留而不是清零。**
`Reading.valid=False` 时 `filtered` 仍然是上一次的值。下游看到 `q:"bad"`
就知道这数不能用，但如果直接清零，HMI 上会瞬间跳到 0 并触发下限报警——
现场这叫「通讯抖动带出来的假报警」。

**断网只落一处。**
`Client(max_pending=0)` 关掉内存缓存，断网时统一由 `Uploader` 写进
SQLite 的 `spool` 表。持久化只留一个出口，进程被重启也不会把积压丢掉。
（早期版本同时在内存和 SQLite 各存一份，结果补传时顺序错乱。）

**输出用「允许」而不是「禁止」。**
`hoist_enable=True` 表示允许起升。这样掉电、通讯中断、程序异常时
默认落到「不允许」，比「禁止位=False」安全。
