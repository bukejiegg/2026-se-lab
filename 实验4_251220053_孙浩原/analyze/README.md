# 软件分析记录说明

分析对象：实验三基线提交 `3959f21` 的 `app/` 源码（修复前状态，与 `实验3_251220053_孙浩原/code` 一致），以及在其副本 `injected_project/` 中植入的缺陷。

## 1. 工具与配置

| 类别 | 工具 | 版本 | 运行命令（在项目根目录） | 原始输出 |
| --- | --- | --- | --- | --- |
| 静态分析（代码质量/可维护性） | Pylint | 4.2.0 | `pylint app build.py run.py --output-format=json > raw_pylint.json` | `Pylint/raw_pylint.json` |
| 形式化工具的替代静态工具（安全） | Bandit | 1.9.4 | `bandit -r app build.py run.py -f json -o raw_bandit.json` | `Bandit/raw_bandit.json` |
| 大语言模型分析 | Claude | Claude Code 会话模型 | 见 `LLM/prompt.md` | `LLM/*.json`、`LLM/prompt.md` |

说明：本项目是纯 Python 标准库 + SQLite + 本地 HTTP 服务，ESBMC/JBMC 等 C/C++/Java 形式化工具没有可用的 Python 前端，无法把项目转换为验证工具可接受的格式；按任务书“无法使用形式化工具的，另选一个静态分析工具”，另选 Bandit 作为安全方向的静态分析工具。

原始项目扫描汇总：

- Pylint：88 条报告，其中 `C0116 missing-function-docstring` 74 条，其余为 `R0913/R0917` 参数过多、`C0415` 局部导入、`C0103` 命名、`W0718` 宽泛异常、`R1710` 返回值不一致、`E0401` 平台导入、`C0301` 行过长、`R0911/R0912` 分支/返回过多等。
- Bandit：7 条报告，全部为 `build.py` 的 `subprocess` 调用（B404/B603，4 条）与 `app/reports.py` 的 `B608` f-string SQL（3 条）。

每个工具各选取 5 条原始报告评估，其余同类重复项未逐条列出；评估结果写入各工具目录的 `true_positive.json` 与 `false_positive.json`（`Origin` 字段标明是原始扫描 `original` 还是植入副本 `injected`）。

## 2. 植入缺陷（`injected_project/`）

在基线代码副本中人工植入 7 个不同类别的缺陷（Python 语义下对应任务书举例的 Memory Leak、NULL Pointer Dereference 等类型；Python 有垃圾回收，没有 C 语义的 Double Free，故用未关闭文件句柄等资源泄漏类比）。

| 编号 | 类型 / CWE | 缺陷名 | 文件:行 | 注入代码 |
| --- | --- | --- | --- | --- |
| I1 | 资源泄漏（类比 Memory Leak）/ CWE-401 | unclosedFileHandle | `app/reports.py:155` | `handle = open(path, "w", encoding="utf-8")`（未关闭） |
| I2 | SQL 注入 / CWE-89 | sqlInjectionViaFString | `app/reports.py:162` | `sql = f"SELECT id,note FROM entries WHERE book={book} AND note LIKE '%{keyword}%'"` |
| I3 | 空指针解引用（类比 NULL Pointer Dereference）/ CWE-476 | NoneDereference | `app/entries.py:219` | `return {"state": row["state"], "amount": row["amount"]}`（`fetchone()` 可能为 `None`） |
| I4 | 硬编码口令 / CWE-259 | hardcodedAdminPassword | `app/accounts.py:11` | `DEFAULT_ADMIN_PASSWORD = "admin123456"` |
| I5 | 代码注入 / CWE-95 | codeInjectionViaEval | `app/core.py:177` | `return eval(expression)` |
| I6 | 可变默认参数 / CWE-665 | mutableDefaultArgument | `app/core.py:180` | `def merge_filters(filters, extra=[]):` |
| I7 | 异常处理不当 / CWE-703 | bareExceptSwallowsErrors | `app/maintenance.py:74` | `except:` 后 `pass` |

在 `injected_project/` 上重新运行三个工具（输出 `Pylint/raw_pylint_injected.json`、`Bandit/raw_bandit_injected.json`，LLM 结果见 `LLM/true_positive.json` 第 6–12 条），检出情况：

| 注入缺陷 | Pylint | Bandit | LLM（Claude） |
| --- | :---: | :---: | :---: |
| I1 未关闭文件（资源泄漏） | 检出 R1732 | 未检出 | 检出 |
| I2 SQL 注入 | 未检出 | 检出 B608 | 检出 |
| I3 None 解引用 | 未检出 | 未检出 | 检出 |
| I4 硬编码口令 | 未检出 | 检出 B105 | 检出 |
| I5 eval 代码注入 | 检出 W0123 | 检出 B307 | 检出 |
| I6 可变默认参数 | 检出 W0102 | 未检出 | 检出 |
| I7 裸 except | 检出 W0702 | 检出 B110 | 检出 |
| **检出数** | **4 / 7** | **4 / 7** | **7 / 7** |

## 3. 各工具结论摘要

- **Pylint**：擅长模式化的可维护性问题（文档字符串、参数个数、命名、行宽）和部分固定的 Python 坏味道（裸 except、可变默认参数、未使用 with、eval 调用）；对数据流/类型错误（None 解引用）和跨语句的 SQL 拼接无检出能力；还会因 Windows 平台导入 `fcntl` 产生误报（E0401）。
- **Bandit**：面向安全模式，能检出 `eval`、硬编码口令、SQL 字符串拼接、try/except/pass；同样无法发现 None 解引用、资源泄漏、可变默认参数；对参数化的 f-string SQL 构造出现误报（B608）。
- **LLM（Claude）**：能结合业务语义和调用上下文发现类型边界、幂等键归一化、异常路径锁泄漏等工具漏报的问题，也能识别全部 7 个注入缺陷；但初筛会给出需要人工验证的可疑项（如 f-string SQL、登录时序、邀请名额），本次 3 条候选经核对为误报，说明必须逐条实证复核。

## 4. 复现命令

```powershell
# 原始基线（修复前）
cd 实验4_251220053_孙浩原/project
python -m pylint app build.py run.py --output-format=json > ../analyze/Pylint/raw_pylint.json
python -m bandit -r app build.py run.py -f json -o ../analyze/Bandit/raw_bandit.json

# 注入副本
cd ../analyze/injected_project
python -m pylint app --output-format=json > ../Pylint/raw_pylint_injected.json
python -m bandit -r app -f json -o ../Bandit/raw_bandit_injected.json
```

（原始 JSON 为修复前基线的扫描结果；修复后的 `project/` 代码不再包含 LLM/fuzzing 发现的那几处缺陷。）
