# Personal Knowledge & Capability Hub（个人知识与能力中台）

> **定位**：零侵入、可拔插、本地 Git 托管 + 个人飞书知识库集成的“工作 → 归纳 → 沉淀为能力”个人中台地基。
> **当前运行模式**：`passive-intake`（**纯被动接收接口**，绝不主动修改、挂载或干扰任何正在工作的业务工作区）。

---

## 核心原则

1. **框架与内容彻底隔离**：
   - `framework/`：纯通用底座（引擎、脱敏门禁、适配器、标准模板型 Skill），零个人/公司敏感信息，可直接分享给他人复用。
   - `vault/`：纯私有个人知识库（项目沉淀、一项目一本错题本、私有脱敏词表、同步映射状态），保持私密。
2. **零侵入业务工作区（Passive Intake）**：
   - 业务工作区（例如 Italy 仓库）只负责产出阶段性 `.md` 或方案文档。
   - 中台仅以**只读方式**接收外部 `.md` 路径（或从 `vault/inbox/` 拾取），复制到 `vault/` 中完成标准化、脱敏检查、红线索引刷新与飞书幂等同步，**绝不反向写回业务区**。
3. **阶段节点触发 + 一文档一映射幂等更新**：
   - `stage: draft` 草稿跳过同步；切到 `milestone` / `active` 并在阶段节点手动触发 `sync` 才发布。
   - 每个 `doc_id` 唯一对应飞书知识库的一篇文档：首次创建，内容变更原地更新，未变更跳过（No-op）。
4. **解耦可拔插（多 CLI + 多存储后端）**：
   - 核心 Skill 遵循通用 `SKILL.md` 规范，通过 `adapters/cli/`（默认仅 `--dry-run` 预览，显式 `--apply` 才落地）对接 `Antigravity` / `Codex` / `WorkBuddy`。
   - 存储通过 `adapters/sinks/` 解耦，默认支持 `local-mirror`（离线演练/纯本地）和 `feishu-wiki`（个人飞书 OpenAPI，也预留对接 `feishu-wiki-sync` / `feishu-repo` 的接口）。

---

## 快速使用（零第三方依赖，Python 3.10+ 开箱即用）

在 `framework/` 目录下执行：

```powershell
# 1. 一键体检（检查配置、脱敏规则、红线索引、滞留草稿与 Sink 状态）
python cli.py doctor

# 2. 从外部业务区“被动接收”一份产出的 Markdown（只读源文件，零侵入业务区）
python cli.py intake --source "D:\path\to\business-doc.md" --project italy --type milestone --stage draft --impact "梳理排线主干模块边界"

# 3. 刷新跨项目薄红线索引与互通错题表
python cli.py index

# 4. 阶段节点同步（默认使用 local-mirror 演练；配好 .env 后切到 feishu-wiki）
python cli.py sync --project italy

# 5. 预览多 CLI 适配器挂载方案（默认 dry-run，绝不改动任何外部 CLI 配置）
python cli.py link --cli antigravity,codex,workbuddy
```

---

## 对接个人飞书知识库步骤

1. 复制 `framework/.env.example` 为 `framework/.env`（已在 `.gitignore` 忽略）。
2. 在飞书开放平台创建个人自建应用，开通权限：`wiki:wiki`、`docx:document`、`drive:drive`（若需多维表格总账，加开 `bitable:app`）。
3. 填入 `FEISHU_APP_ID`、`FEISHU_APP_SECRET`、`FEISHU_WIKI_SPACE_ID`，并将 `framework/config/hub.config.json` 中 `sink` 改为 `"feishu-wiki"`。
4. 先运行 `python cli.py doctor` 验证鉴权与空间连通性，再运行 `python cli.py sync`。

---

## 详细设计文档

请参阅 [ARCHITECTURE.md](./ARCHITECTURE.md)。
