# 软件测试记录说明

本项目为“合账 · 多人共享记账系统”（Python 3.13，纯标准库 + SQLite + 本地 HTTP）。测试工具为 pytest 9.2.0 / coverage 7.18.0（Windows 本地虚拟环境）与 Atheris 2.3.0（WSL Ubuntu，Python 3.10）。

## 1. 目录内容

| 路径 | 内容 |
| --- | --- |
| `unit/test_unit_entries.py` | 子功能“收支记录创建 / 编辑 / 五态审核流转”的单元测试（17 个用例），与 `project/tests/` 中同名文件一致 |
| `unit/test_unit_settlement.py` | 结算锁在异常路径下的回归单元测试（3 个用例） |
| `unit/pytest_unit_entries.log` | 17 个单元测试运行日志（全部通过） |
| `unit/coverage_entries.txt` | `app/entries.py` 覆盖率报告：125 条语句，覆盖率 **100%** |
| `integration/test_integration.py` | 跨 9 个模块的 HTTP 集成测试（2 个用例，含完整业务流程与异常回归） |
| `integration/pytest_integration.log` | 集成测试运行日志 |
| `pytest_full.log` | 全量 35 个测试（原有 13 个回归 + 新增 22 个）运行日志 |
| `coverage_total.txt` | 全项目覆盖率：85%（`app/entries.py` 100%） |
| `fuzzing/` | Atheris 模糊测试脚本 `fuzz_dispatch.py`、种子语料 `seeds/`、字典 `fuzz.dict`、崩溃复现脚本 `repro.py`、基线/修复后运行日志与崩溃产物 |
| `ci/` | GitHub Actions 工作流副本 `ci.yml`、运行记录与成功截图 |

完整测试用例还包含 `project/tests/test_ledger.py`（实验三原有 13 个回归用例，使用真实 SQLite 文件事务），由 pytest / unittest 一并执行。

## 2. 单元测试与覆盖率

- 测试对象（选 1 个子功能）：`app/entries.py` 的收支记录创建、编辑与五态（draft/pending/approved/rejected/void）审核流转。
- 用例数：17 个 `unittest.TestCase` 测试方法（覆盖分摊方式校验、自定义分摊合计、草稿/提交状态、作废来源校验、编辑权限与版本冲突、幂等键与空白字符归一化、未知/不可哈希 action、状态与原因校验、类型权限校验、提交时类别与成员有效性校验等），满足“≥10 条”要求。
- 覆盖率：`app/entries.py` 125/125 语句，**100%**（≥80% 要求）；全项目 85%。

```powershell
cd project
python -m pytest tests/test_unit_entries.py -v
python -m coverage run --source=app.entries -m pytest tests/test_unit_entries.py -q
python -m coverage report -m
```

## 3. 集成测试

`tests/test_integration.py` 启动真实的 `ThreadingHTTPServer`（127.0.0.1 临时端口）与文件型 SQLite，通过 HTTP API 跑完整业务链路，覆盖 **9 个模块**（要求至少 5 个）：

| 用例 | 覆盖模块 | 主要步骤 |
| --- | --- | --- |
| `test_full_workflow_across_nine_modules`（自顶向下，通过 HTTP 入口驱动） | `server`、`accounts`、`books`、`entries`、`reports`、`settlement`、`support`、`maintenance`、`core` | 注册 3 个账号 → 创建账本 → 邀请/预览/加入 → 成员记一笔 100.01 元（平均分摊 50.01/50.00）→ 所有者审核 → 月度统计与预算超支判定 → 条件查询/操作日志权限 → 生成结算快照与转账建议 → 平台工单（授权前拒绝、授权后查看、关闭）→ 每日备份清理 |
| `test_http_validation_and_regressions` | `server`、`accounts`、`books`、`entries`、`reports`、`core` | JSON/Content-Type/Origin 校验、未知路由、以及 4 个修复缺陷的 HTTP 级回归（`state` 数组、`digest` 数组、`action` 数组、带空格幂等键） |

```powershell
cd project
python -m pytest tests/test_integration.py -v
```

## 4. 模糊测试

- 工具：**Atheris 2.3.0**（覆盖率引导的 Python 模糊测试引擎，基于 libFuzzer），运行在 WSL Ubuntu（Python 3.10）。说明：AFL++ 没有可直接用于 Windows Python 项目的插桩支持，Python 生态对应的覆盖率引导模糊器是 Atheris，因此按任务书“无法使用此类工具时选用其他方式”的说明使用 Atheris 对项目自身接口做测试。
- 目标：`app/server.py` 的 `dispatch(db, user, route, data)`（全部 28 条路由、4 种身份、来自 JSON 的任意 dict 负载），每个输入在独立的临时 SQLite 数据库副本上执行，捕获 `core.Problem` 视为正常拒绝，任何其他异常视为崩溃。
- 种子语料：`seeds/` 下 13 个合法请求；变异字典：`fuzz.dict` 70 个 JSON 片段（含数组/对象/null 等异常类型）。
- 运行方式：

```bash
# 在 WSL Ubuntu 中、test/fuzzing 目录下
LEDGER_PROJECT=/mnt/c/.../实验4_251220053_孙浩原/project \
python3 fuzz_dispatch.py seeds/ -dict=fuzz.dict -max_total_time=120 -artifact_prefix=crashes/

# 复现崩溃产物（Windows Python 也可）
python repro.py <项目路径> crashes_baseline/crash-8d0f195c7931fe083b8104b7b45542fb5b49e6ab
```

- 结果（修复前基线 `3959f21`）：约 99 秒、第 757,223 次执行时发现崩溃，产物 `crashes_baseline/crash-8d0f195c7931fe083b8104b7b45542fb5b49e6ab`；对应 `reports.search` 的 `state` 传入数组导致未捕获的 SQLite 绑定异常（HTTP 500），基线复现见 `crashes_baseline/repro_baseline.txt`。
- 结果（修复后 `project/`）：相同种子、字典与语料运行 121 秒共 796,233 次，覆盖率 217 个块、**0 崩溃**（`fuzz_fixed.log`），同一崩溃输入被归一化为 400 业务错误（`crashes_baseline/repro_fixed.txt`）。

## 5. 持续集成

工作流文件为仓库根目录 `.github/workflows/ci.yml`（副本 `ci/github_actions_ci.yml`），由 `push`/`pull_request` 到 `main` 触发，在 `ubuntu-latest` + Python 3.13 下安装 pytest 并执行全部 35 个测试。运行结果与截图见 `ci/`。
