# 模糊测试崩溃用例

- 崩溃用例文件：`crash-8d0f195c7931fe083b8104b7b45542fb5b49e6ab`（94 字节）
- 发现方式：Atheris 对修复前基线（提交 `3959f21`）的 `server.dispatch` 层进行覆盖率引导模糊测试，约 99 秒（第 757,223 次执行，日志见上级目录 `fuzz_baseline.log`）时产出该崩溃。
- 解码后的输入：
  - 路由：`search`（第 22 号路由）
  - 身份：用户 1（所有者）
  - 负载：`{"ook": 1, "entt": "101", "state": ["approved"], "payer": 2, "category": 1, "submitstatE": "2a", "book": 1}`
- 触发点：`app/reports.py` 的 `search()` 中 `state` 未校验类型就被绑定为 SQLite 参数，`state` 为数组时抛出 `sqlite3.InterfaceError`（Python 3.10）/ `sqlite3.ProgrammingError`（Python 3.13）：`Error binding parameter ...: type 'list' is not supported`，HTTP 层返回 500。
- 复现结果：
  - 基线代码：`repro_baseline.txt`，以未捕获异常退出（`CRASH: ProgrammingError`）。
  - 修复后代码：`repro_fixed.txt`，归一化为 `HANDLED Problem(400): 未知记录状态`。

复现命令（在 `软工实验` 仓库根目录运行）：

```powershell
python 实验4_251220053_孙浩原/test/fuzzing/repro.py 实验3_251220053_孙浩原/code 实验4_251220053_孙浩原/test/fuzzing/crashes_baseline/crash-8d0f195c7931fe083b8104b7b45542fb5b49e6ab
python 实验4_251220053_孙浩原/test/fuzzing/repro.py 实验4_251220053_孙浩原/project 实验4_251220053_孙浩原/test/fuzzing/crashes_baseline/crash-8d0f195c7931fe083b8104b7b45542fb5b49e6ab
```
