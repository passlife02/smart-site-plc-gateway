<div align="center">

# smart-site-plc-gateway

**Smart construction site: Modbus acquisition · safety interlocks · MQTT uplink**

Collect data from tower cranes, dust/noise monitors and distribution panels, enforce safety
interlocks at the edge, and publish it to the cloud. Standard library only — `git clone` and run,
no `pip install`. Ships with six Modbus TCP slave simulators and an embedded MQTT broker, so the
whole chain runs **without any hardware**.

[![License](https://img.shields.io/badge/license-MIT-2ea44f?style=flat-square)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.9%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![Tests](https://img.shields.io/badge/tests-84%20passing-2ea44f?style=flat-square)](tests/)
[![Points](https://img.shields.io/badge/points-46%20%28DI22%20DO12%20AI12%29-0969da?style=flat-square)](docs/io-table.md)
[![Dependencies](https://img.shields.io/badge/dependencies-0-2ea44f?style=flat-square)](#requirements)

[简体中文](README.md) · English · [Changelog](CHANGELOG.md)

</div>

---

## What is this?

A runnable, layer-by-layer verifiable **reference implementation of an industrial data gateway**:
field devices speak Modbus TCP, the platform speaks MQTT, and the gateway in between polls,
scales, interlocks, persists and reconnects.

| Part | Content |
|---|---|
| **Field acquisition** | Modbus TCP master with function codes `0x01/0x02/0x03/0x04/0x05/0x06/0x10`; 6 slaves, 46 points (DI 22 / DO 12 / AI 12) |
| **Field simulation** | One TCP server per slave (ports 5020–5025) with physical models and three fault-injection modes |
| **Safety interlocks** | Wind limit blocks hoisting, torque limit blocks trolleying, overload blocks hoisting — mirrors `FB_Interlock` on the PLC side |
| **Messaging** | Minimal MQTT 3.1.1: codec + **embedded broker** + reconnecting client (QoS 0/1, retain, `+` / `#` wildcards) |
| **Persistence** | SQLite for snapshots, history, alarms and an offline spool; failed publishes are queued and replayed in order |
| **PLC side** | Five SCL function blocks importable into TIA Portal |
| **Demo** | `python -m gateway.cli demo` runs slaves → broker → subscriber → gateway → stats |

**For**: engineers prototyping industrial gateways, people learning Modbus/MQTT internals, and anyone
who needs to validate interlock logic without a PLC on the desk.
**Not for**: unattended production acquisition — it has no device authentication, TLS, watchdog or
multi-instance deployment.

## Screenshots

| End-to-end demo | 46-point IO table |
|---|---|
| ![demo](screenshots/01-demo.png) | ![points](screenshots/02-points.png) |

| 84 unit tests | History query |
|---|---|
| ![tests](screenshots/03-tests.png) | ![history](screenshots/04-history.png) |

## Why this project

A real site looks like this: a few sensors on an RS-485 bus, a tower-crane safety monitor, a power
meter in the distribution box — all speaking Modbus with different register maps. The hard part is
never "read one register":

1. **Protocol fragmentation** — six slaves, six register maps, scaling factors and data types, all
   scattered across Excel, PLC variable tables and code.
2. **Interlocks must run at the edge** — waiting for the cloud to decide "wind too high" is too late.
3. **The network is unreliable** — 4G drops; data must not be lost or replayed out of order.
4. **Without hardware you can't develop** — one day of debugging costs a week waiting for devices.

This repository turns all four into runnable code: one source of truth for the point table,
interlocks inside the gateway, an offline spool with ordered replay, and simulators that stand in
for the hardware.

## Goals

1. **Zero-dependency reproducibility** — one command runs the whole chain on any Python 3.9+ machine.
2. **Single source of truth for points** — `gateway/devices.py`; docs and CSV are generated from it.
3. **Testable safety** — interlock logic proven by unit tests and fault injection.
4. **Transparent protocols** — Modbus and MQTT implemented from scratch so every byte is visible.

## Features

- **Modbus TCP master** — function codes 0x01–0x06 and 0x10; exception codes 1–4 with typed
  exceptions; timeouts, retries, connection reuse.
- **Six slave simulators** — temperature/humidity, dust, noise, crane radius/load, crane
  torque/wind, power meter; independent threads and ports; injectable timeout / exception / drop.
- **Safety interlocks** (following the basic GB 5144 requirements):

  | Rule | Threshold | Action |
  |---|---|---|
  | Wind | ≥ 12.0 m/s or wind alarm bit | Block hoisting |
  | Torque | ≥ 110 % rated torque | Block trolleying and hoisting |
  | Overload | ≥ 6.0 t | Block hoisting |

  Each trigger records its reason (for example `wind 13.2 m/s ≥ 12.0 m/s, hoisting blocked`) and is
  published with the alarm.
- **Embedded MQTT broker** — QoS 0/1, retain, will, wildcard subscriptions, keepalive.
- **Offline spool** — failed publishes go to the SQLite `spool` table and are replayed in order.
- **History and alarms** — `history` prints any point's series; `alarm_log` records interlock events.
- **PLC SCL** — five blocks in `plc/` mirroring the gateway-side logic.

## Architecture

```mermaid
flowchart LR
    subgraph FIELD["Field layer"]
      S1["Temp / dust / noise<br/>Modbus TCP 5020–5022"]
      S2["Crane sensors<br/>Modbus TCP 5023–5024"]
      S3["Power meter<br/>Modbus TCP 5025"]
    end

    subgraph GW["Gateway (this repo)"]
      P["poller<br/>poll + retry"] --> C["scale / snapshot"]
      C --> L["plc_logic<br/>safety interlocks"]
      L --> ST["store<br/>SQLite snapshot / history / spool"]
      C --> U["uploader<br/>topics + QoS + retain"]
    end

    S1 --> P
    S2 --> P
    S3 --> P
    U --> B["MQTT broker<br/>(embedded or mosquitto)"]
    B --> CLOUD["Platform / Node-RED / Grafana"]
    L -. alarms .-> U
```

## Project structure

```text
smart-site-plc-gateway/
├── gateway/
│   ├── devices.py       point table (source of truth): 6 slaves / 46 points / scaling
│   ├── modbus.py        Modbus TCP codec, exception codes, client
│   ├── mqtt.py          MQTT 3.1.1: codec, broker, client
│   ├── simulator.py     slave simulators + fault injection
│   ├── poller.py        polling schedule, retries, snapshots
│   ├── plc_logic.py     interlocks, filtering, alarms
│   ├── store.py         SQLite: snapshot / history / alarm_log / spool
│   ├── uploader.py      topic mapping, publishing, offline spool
│   └── cli.py           demo / points / sim / poll / broker / bridge / history
├── plc/                 five SCL blocks + import notes
├── tests/               84 unit tests
├── docs/                architecture, protocol, IO table, deploy, troubleshooting
├── tools/gen_io_table.py  generates docs/io-table.md and .csv from devices.py
└── run_demo.sh          one-command demo
```

## Requirements

| Item | Requirement |
|---|---|
| Python | 3.9+ (all 84 tests pass locally on 3.15; [`docs/ci.yml`](docs/ci.yml) templates a 3.9–3.13 matrix) |
| Third-party packages | **none** |
| OS | Windows / Linux / macOS |
| Network | loopback only; the demo uses TCP ports on `127.0.0.1` |
| Optional | mosquitto / EMQX as the field broker, TIA Portal to import the SCL blocks |

## Quick start

```bash
git clone https://github.com/passlife02/smart-site-plc-gateway.git
cd smart-site-plc-gateway

python -m gateway.cli demo                       # full chain, ~30 s
python -m gateway.cli sim --port 5020            # simulators only
python -m gateway.cli poll --cycles 3            # acquisition only
python -m gateway.cli bridge --mqtt-host 192.168.1.10 --mqtt-port 1883
python -m gateway.cli history temp --limit 40
python -m gateway.cli points
```

## Configuration

- **CLI flags** — see the table in `python -m gateway.cli --help`; `--k` controls how lively the
  simulated data is (default 0.25).
- **Point table** — edit `gateway/devices.py`, then run `python tools/gen_io_table.py` and
  `python -m gateway.cli points`. Do not hand-edit `docs/io-table.md`.
- **MQTT topics**

  | Topic | Payload | Retain |
  |---|---|---|
  | `site/{site}/uplink` | whole snapshot | no |
  | `site/{site}/{area}/{key}` | single point | no |
  | `site/{site}/alarm` | alarm event | no |
  | `site/{site}/status/online` | gateway online flag | yes |

- **No environment variables** — host, port, site and database path are CLI arguments.
- **PLC side** — import `plc/*.scl` into TIA Portal. Interlock thresholds exist in both the SCL
  constants and `plc_logic.py`; change both (see `docs/architecture.md`).

## Tests

```bash
python -m unittest discover -s tests -q
# Ran 84 tests
# OK
```

| File | Coverage | Cases |
|---|---|---|
| `test_modbus.py` | codec, exception codes, timeouts, range bounds | 20 |
| `test_simulator.py` | register/coil access, three fault modes, TCP round trip | 13 |
| `test_logic.py` | interlock thresholds and combinations, filtering, hysteresis | 14 |
| `test_mqtt.py` | remaining-length bounds, wildcards, QoS 1, retain, offline buffer, broker stats | 14 |
| `test_poller.py` | point summary, engineering-unit scaling, read failures | 10 |
| `test_store.py` | snapshot / history / alarm / spool lifecycle, purge | 6 |
| `test_uploader.py` | topic scheme, offline spooling, replay after reconnect | 7 |

The suite opens real sockets on loopback, so it takes ~17 s instead of mocking everything.

## Documentation (Chinese)

- [docs/architecture.md](docs/architecture.md) — layers, threading, data flow
- [docs/protocol.md](docs/protocol.md) — Modbus function/exception codes, MQTT frames, topic design
- [docs/io-table.md](docs/io-table.md) / [docs/io-table.csv](docs/io-table.csv) — 46-point IO table
- [docs/deploy.md](docs/deploy.md) — local, edge box and field-broker deployment
- [docs/troubleshooting.md](docs/troubleshooting.md) — no readings, disconnects, QoS 1 duplicates, spool stalls
- [plc/README.md](plc/README.md) — SCL import and variable mapping

## Roadmap

- [x] Modbus TCP master and six slave simulators
- [x] Embedded MQTT 3.1.1 broker and client
- [x] Polling, scaling, interlocks, SQLite persistence
- [x] Offline spool and replay
- [x] 84 unit tests
- [x] Five SCL blocks for the PLC side
- [x] GitHub Actions workflow template ([`docs/ci.yml`](docs/ci.yml))
- [ ] TLS / credentials for MQTT and device authentication
- [ ] Multi-site configuration file
- [ ] Optional time-series backend adapter (InfluxDB / TDengine)

## Known limitations

- **Not a production acquisition program**: no TLS, device authentication, clustering or watchdog.
- **Protocol subset only**: no Modbus RTU/ASCII, MQTT 5 or Sparkplug B.
- **Interlock thresholds live in two places** (SCL constants and `plc_logic.py`).
- **Simulator models are simplified**: sine + drift + noise, not a real fault spectrum.

## Contributing

Issues and PRs are welcome. Before submitting:

```bash
python -m unittest discover -s tests -q
python -m gateway.cli demo
```

Design questions and real-device point mappings are welcome in [Discussions](https://github.com/passlife02/smart-site-plc-gateway/discussions).
Security reports: see [SECURITY.md](SECURITY.md).

## License

[MIT](LICENSE) © 2026 叶放
