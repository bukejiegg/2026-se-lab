# 持续集成（GitHub Actions）记录

- 工作流文件：仓库根目录 `.github/workflows/ci.yml`（副本 `github_actions_ci.yml`）
- 触发事件：`push` 到 `main` 分支（同时配置了向 `main` 的 `pull_request`）
- 运行环境：`ubuntu-latest` + Python 3.13
- 对应提交：`9db527b`（实验四：软件分析、测试与缺陷修复）
- 运行编号：#1，Run ID `49959991015`，Job ID `153992600503`
- 运行链接：<https://github.com/bukejiegg/2026-se-lab/actions/runs/49959991015>
- 结论：**Success**（总耗时 16s，`build-and-test` 作业 12s）

## 关键配置说明

| 配置 | 说明 |
| --- | --- |
| `name: Python Project CI` | 工作流名称，显示在 Actions 页面 |
| `on.push.branches: [ main ]`、`on.pull_request.branches: [ main ]` | 推送到 main 或向 main 提 PR 时触发 |
| `runs-on: ubuntu-latest` | GitHub 托管运行器 |
| `defaults.run.working-directory: 实验4_251220053_孙浩原/project` | 课程仓库根目录下还有前几个实验的材料，测试只针对实验四项目源码目录执行 |
| `actions/checkout@v4` | 检出代码 |
| `actions/setup-python@v5`（`python-version: '3.13'`） | 配置与本地一致的 Python 版本 |
| `pip install pytest` | 应用本身仅用标准库，CI 只额外安装测试框架 pytest |
| `python -m pytest -v` | 运行全部 35 个单元/集成测试，任一失败即工作流失败 |

## 各步骤执行结果（API 查询，均为 success）

| 步骤 | 结果 |
| --- | --- |
| Set up job | success |
| Checkout repository | success |
| Set up Python | success |
| Install dependencies | success |
| Run tests with pytest | success |
| Post Set up Python | success |
| Post Checkout repository | success |
| Complete job | success |

## 截图

- `github_actions.png`：为一张合并展示图——上半部分是运行概览页（显示工作流名称 `Python Project CI`、`Triggered via push`、Status `Success`、作业 `build-and-test` 绿色对勾），下半部分是 `build-and-test` 作业详情（显示全部步骤的绿色对勾）。原始两张完整截图保存在 `github_actions_run.png` 与 `github_actions_job.png`。
- 注释（Annotations）中的 1 条 warning 是 GitHub 提示 `actions/checkout@v4`/`actions/setup-python@v5` 的 Node 20 运行时弃用提醒，不影响运行结果。
