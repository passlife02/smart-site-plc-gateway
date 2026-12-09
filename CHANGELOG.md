# 更新日志

本项目遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/) 格式，
版本号遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

## [1.1.0] - 2026-12-09

### 新增

- 只读网页看板 `python -m gateway.web`：点位实时值、20 秒趋势、质量位、报警流水、缓冲待传、网关统计一页看全。
  单文件零依赖（`http.server` + `sqlite3`），默认 `127.0.0.1:8080`。
- 五个只读端点：`/api/status`（一次取全）、`/api/health`、`/api/snapshot`、`/api/series`、`/api/alarms`；
  数据库以 `mode=ro` 打开，不与采集进程争写锁。
- `--once`：不开服务器，把数据内联进 HTML 输出，用于写文档与贴周报的静态快照。
- `docs/web-panel.md`：为什么只读、端点表、实现取舍与已知边界。

### 测试

- 新增 `tests/test_web.py` 6 条（页面、快照结构、health 计数、404、库缺失不崩、`--once`），
  总数 84 → 90。

## [1.0.0] - 2026-12-09

首个公开版本。

### 新增

- Modbus TCP 主站：功能码 `0x01`–`0x06`、`0x10`，异常码 1–4 有类型化异常。
- 6 台 Modbus 从站仿真器（端口 5020–5025），支持超时 / 异常码 / 掉线三种故障注入。
- 点位表单一事实来源 `gateway/devices.py`：6 从站 / 46 点（DI 22 / DO 12 / AI 12）。
- MQTT 3.1.1 最小实现：编解码、内嵌 Broker、带断线重连的 Client（QoS 0/1、retain、通配符）。
- 安全联锁：风速 ≥ 12 m/s 禁起升、力矩 ≥ 110% 禁变幅与起升、吊重 ≥ 6 t 禁起升。
- SQLite 持久化：快照、历史、报警日志与离线 spool；断网入队、恢复后按序补发。
- PLC 侧 5 个 SCL 功能块（TIA Portal 可直接导入）。
- `python -m gateway.cli demo` 端到端演示与 84 个单元测试。
- GitHub Actions 工作流模板（`docs/ci.yml`）：Python 3.9–3.13 矩阵。
- README 中英双语与真实命令输出截图。

### 变更

- README 按统一模板重写，补齐架构、配置、协议主题、测试与已知限制章节。

### 修复

- 修正文档中的测试数量与用例分布（与 `unittest` 实际结果一致）。
- 统一 `docs/io-table.md` / `.csv` 由 `tools/gen_io_table.py` 生成的口径。

### 已知问题

- 联锁阈值在 SCL 常量与 `plc_logic.py` 中各写一份，修改时需要同步。
