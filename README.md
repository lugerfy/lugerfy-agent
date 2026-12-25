# 工作记 Agent

工作记是本机部署的个人知识中台。可以在网页中管理 WK 工作区、上传资料、跟踪 Codex 或 WorkBuddy 派单、维护结构化工作文档，以及归档和审核可复用经验。收件箱和工作日志用于记录业务来源和每日进展。

## 个人知识中台（8765）

[personal-hub](personal-hub/README.md) 支持工程缺口转待办、刷新后查看任务及定位原始证据。它与下方的 8012 工作台分别启动。首次使用时，在仓库根目录执行以下命令（Python 3.10+）。

```powershell
Set-Location personal-hub/framework
python cli.py init-vault --target ../vault --owner demo
python cli.py init-project demo
python cli.py serve --host 127.0.0.1 --port 8765
```

打开 [个人知识中台](http://127.0.0.1:8765/)，进入 demo 项目的「缺口诊断」。默认使用本地镜像。私有知识库、凭据和运行状态保留在本机。运行回归测试可在 framework 目录执行 `python -B -X utf8 -m unittest discover -s tests`。

## 在 Windows 启动

从仓库根目录用 PowerShell 7 执行：

```powershell
python -m venv .personal-venv
.\.personal-venv\Scripts\python.exe -m pip install -r .\personal_workbench\requirements.txt
pwsh -NoProfile -File .\personal_workbench\start.ps1 -WithoutModel
```

- [工作记首页](http://127.0.0.1:8012/)用于处理资料、整理报告和审核经验。
- [任务调度台](http://127.0.0.1:8012/desk)用于收件、派单、查看工作流及归档。
- 用 `setup-model.ps1` 安装本机模型，随后去掉 `-WithoutModel` 启动。Codex 网页派单依赖本机已登录的 CLI，WorkBuddy 网页派单需要授权 PC 本地助理。

默认数据目录为 `personal_workbench/data/`，可以通过 `PERSONAL_WORKBENCH_DATA` 指定独立目录。模型权重默认位于 `.personal-model/`。数据库、任务材料、本机配置和权重均保存在本机。

更多说明见 [工作台使用说明](personal_workbench/README.md) 和 [任务同步接口](personal_workbench/SYNC.md)。

## 测试

```powershell
.\.personal-venv\Scripts\python.exe -m unittest discover -s . -p "test_*.py"
```
