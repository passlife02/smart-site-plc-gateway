# 贡献指南

感谢你愿意改进这个项目。为了让评审和合并更顺利，请先花两分钟读完这份约定。

## 开始之前

1. 先搜索 [Issues](https://github.com/passlife02/smart-site-plc-gateway/issues)，确认没有人已经提出同样的问题。
2. 较大的改动（新增模块、调整目录结构、更换依赖策略）请先开 Issue 讨论，避免白做。
3. 小修复（错别字、文档数字、注释）可以直接提 PR。

## 开发环境

```bash
git clone https://github.com/passlife02/smart-site-plc-gateway.git
cd smart-site-plc-gateway
python --version   # 需要 3.9+
```

本项目**没有第三方运行时依赖**，不需要 `pip install`。请不要为了一个小功能引入依赖；
确有必要时，先在 Issue 里说明理由。

## 提交前必须通过

```bash
python -m unittest discover -s tests -q && python -m gateway.cli demo
```

`python -m unittest discover -s tests -q && python -m gateway.cli demo` 之外，请确认：

- 新增逻辑有对应单测（没有测试的行为变更不会被合并）；
- 修改了文档中出现的数字（测试数、设备数、点位数）时，同步更新所有出现位置；
- 不提交运行期产物（``__pycache__`、`*.db``、`*.db`、`*.log` 等已在 `.gitignore` 中忽略）。

## 分支与提交信息

- 从 `main` 切出分支：`feat/xxx`、`fix/xxx`、`docs/xxx`、`chore/xxx`；
- 提交信息使用约定式前缀，例如：

  ```text
  feat(verify): 增加 VRRP 双主检测
  fix(plan): 修正跨区域端口分配撞号
  docs(readme): 统一测试数量为 47
  ```

- 一个 PR 只做一件事；格式化 / 重命名等无行为改动单独提交。

## 修改数据文件

- `gateway/devices.py` 是点位表唯一事实来源。修改后运行 `python tools/gen_io_table.py`，
  并提交重新生成的 `docs/io-table.md` 与 `docs/io-table.csv`。
- 联锁阈值改动需要同时更新 `gateway/plc_logic.py` 与 `plc/*.scl`，并补充 `tests/test_logic.py` 用例。
- MQTT 主题命名遵循 `site/{site}/...` 约定，新增主题前先看 `docs/protocol.md`。

## PR 检查清单

- [ ] `python -m unittest discover -s tests -q && python -m gateway.cli demo` 通过；
- [ ] 新增/修改的行为有测试覆盖；
- [ ] 文档与代码一致（命令、参数、数字）；
- [ ] 没有把本地调试产物、数据库、日志带进提交；
- [ ] 提交信息符合上面的前缀约定。

## 评审与合并

维护者会尽量在 7 天内给出第一次反馈。合并方式为 squash merge，PR 标题会成为提交信息，
所以请把标题写成一句能独立说明改动的话。

## 行为准则

参与本项目即表示你同意遵守 [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)。
