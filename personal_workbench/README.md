# 个人工作台

本机网页入口为 http://127.0.0.1:8012。填写业务要求并上传资料，生成方向稿，继续在网页追问或编辑，保存与导出，最后完成归档。归档后的流程与偏好可以在「经验」审核，批准后会成为相似任务的可选参考。

## 调度台

打开 [任务调度台](http://127.0.0.1:8012/desk)，从收件箱记录事项、转为工作区或关联已有 WK。工作区保存任务背景、验收要求和行动步骤。上传文件或文件夹后，在工作对话选择 Codex 或 WorkBuddy 派单。流程和工作区文件随执行结果更新。同一个 WK 保留原目录和当前工作文档，后续对话继续更新。点击「结束任务并归档」，本机模型会在后台提炼待审核经验。重启工作区可沿用原编号继续处理。

工作日志按北京时间汇总收件、任务动态和当天进行中的工作，可补写重点和笔记。经验关联显示该任务提炼的经验和派单时引用的已审核经验。经验卡可回到来源任务和引用任务。收件、日志与关联记录随现有 SQLite 备份一起导出。

这里借鉴了 OrbitOS 的快速捕捉、C.A.P. 项目笔记、每日回顾和来源关联，沿用工作记的 WK 工作区与审核流程。[OrbitOS 中文说明](https://github.com/MarsZ42/OrbitOS/blob/main/README_CN.md)

Codex 使用本机已登录的 CLI。WorkBuddy 的网页派单需要在「连接工作工具」配置开放平台应用，授权 PC 本地助理，并确认客户端在线。现有 workbench-sync 连接器负责确认本机目录和回传进展。

## Windows 启动

双击 personal_workbench 目录里的 start-workbench.cmd，或在 PowerShell 7 中执行以下命令。

    pwsh -NoProfile -File .\start.ps1

默认从项目根目录的 .personal-venv 读取 Python 环境，从 .personal-model 读取便携模型。如果模型尚未就绪，可用 -WithoutModel 启动网页，先录入和整理任务。首次安装模型可运行 .\setup-model.ps1。模型安装需下载约 3.03 GB 的 Qwen3.5-4B Q4_K_M 主权重及 llama.cpp Windows 运行器。下载时可在页面查看进度，模型启动后会自动开启网页对话。运行器和权重会核验 SHA-256。可通过 -Cpu 在 CPU 上启动。

在另一台 Windows 电脑使用时，可以在项目根目录建立独立 Python 环境。

    python -m venv .personal-venv
    .\.personal-venv\Scripts\python.exe -m pip install -r .\personal_workbench\requirements.txt

## 材料与归档

支持 DOCX、可选中文字的 PDF、XLSX、CSV、Markdown 和 TXT，单文件上限 20 MiB。扫描 PDF 可先用本机 OCR 转成文字 PDF，旧版二进制 Office 文件可另存为 DOCX 或 XLSX。模型按相关片段读取材料，处理大型资料时可在对话里说明要关注的章节、表名或字段。

数据默认保存到 personal_workbench\data。工作台可导出备份，并把备份恢复到独立目录。要打开恢复的数据，先停掉正在运行的网页服务，再在启动前将 PERSONAL_WORKBENCH_DATA 设为网页返回的路径。模型监听 127.0.0.1:8081，网页监听 127.0.0.1:8012。

## 技能

「技能」页可以创建、编辑、启停、检查历史版本和导出。数据目录中的 SKILL.md 是索引，每个技能当前版本位于 skills/skill-编号/SKILL.md。技能包 ZIP 包含索引与所有当前版本。技能生效于你在当次任务中选择它之后。

### 后续社区技能筛选

1. 先写清业务用途，例如整理报告结构、生成测试清单或辅助数据检索。然后使用 GitHub 限定符搜索，例如 skill stars:>500、skill language:python pushed:>2026-01-01、topic:ai-agent topic:skill 或 codex in:readme skill。按需要更新日期阈值。
2. 通过社区技能索引找候选后，回到原仓库核对维护状态、许可、原始版本和 SKILL.md。将 Star 数用于初筛，用真实业务相关性做最终取舍。
3. 通读 SKILL.md，检查它是否要求执行脚本、安装附加软件、联网或发送文件。记下来源和固定版本，将适用的流程整理成工作台技能，先用样例试跑，再启用。
