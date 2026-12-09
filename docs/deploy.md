# 部署

## 环境

- Python **3.9+**，只用标准库，**不需要 pip install**
- 工控机 / 边缘网关：Windows 10 或 Linux 均可，内存 128 MB 足够
- 需要能访问 PLC 与从站的 TCP 502 端口（或按你的映射端口）

## 现场形态

```
 [温湿度]──┐
 [扬尘  ]──┤  Modbus RTU/485
 [噪声  ]──┼─────────┐
 [塔机 1]──┤         │
 [塔机 2]──┤    [边缘网关]          [云平台 / MQTT Broker]
 [配电箱]──┘         │                        ▲
                     ├─ 本仓库 gateway  ───────┘  MQTT/TCP
                     └─ SQLite 本地缓存
```

网关侧推荐用真实从站（把 `--port` 指向现场设备），
仿真器只在开发与自测时开。

## 只跑仿真（无硬件）

```bash
python -m gateway.cli demo          # 一条命令跑完整链路
python -m gateway.cli points        # 打印 IO 点位表
python -m gateway.cli poll --cycles 5
```

## 接真实设备

```bash
# 终端 1：起 MQTT Broker（生产环境换成 EMQX / Mosquitto）
python -m gateway.cli broker --port 1883

# 终端 2：网关本体
python -m gateway.cli bridge \
    --host 192.168.1.10 --port 502 \
    --mqtt-host 192.168.1.50 --mqtt-port 1883 \
    --site hf-01 --db /var/lib/gateway/smart_site.db
```

`--host` / `--port` 是整个从站组的起始地址：`unit n` 实际连
`host:(port + n - 1)`。如果你的从站都在同一个 502 端口、
靠 unit 号区分（RTU-over-TCP 或 Modbus 网关的常见做法），
就用 `--port 502` 并按 unit 号在 `devices.py` 里配置。

## 开机自启

**Linux（systemd）**

```ini
[Unit]
Description=Smart Site Gateway
After=network-online.target

[Service]
WorkingDirectory=/opt/smart-site-plc-gateway
ExecStart=/usr/bin/python3 -m gateway.cli bridge --host 192.168.1.10 --port 502 \
          --mqtt-host 192.168.1.50 --site hf-01 --db /var/lib/gateway/site.db
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

**Windows**

用「任务计划程序」建一个「计算机启动时」触发的任务，
操作填 `python -m gateway.cli bridge ...`，起始位置填仓库目录。

## 数据保留

历史默认无限增长。生产环境加个定时清理：

```python
from gateway.store import Store
Store("/var/lib/gateway/site.db").purge(keep_days=30)
```

或直接 cron 每天跑一次。

## 安全提醒

这个仓库**不做认证**：Broker 允许匿名连接，Modbus 没有访问控制。
现场部署时：

1. Broker 只监听内网，或换成开了认证的 EMQX
2. Modbus 侧用防火墙限制源 IP
3. 不要把它直接暴露到公网
