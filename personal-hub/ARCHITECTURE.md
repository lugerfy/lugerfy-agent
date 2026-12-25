# Personal Hub Architecture & Sharpened Spec（地基规格说明书）

## 1. 系统边界与运行模式

- **当前模式 (`mode: passive-intake`)**：
  - 中台只作为**被动接收接口（Intake Interface）**与**沉淀管道（Distillation Pipeline）**存在。
  - **严格禁止**：向活跃业务工作区写入配置、注入 Git Hook、修改业务代码或擅自改写全局 CLI 配置。
  - **数据流向**：`业务工作区 (.md 产出) --[只读复制]--> vault/ --[脱敏门禁 + 索引]--> 个人飞书知识库 (单向幂等)`。
- **未来扩展位 (`mode: orchestrator-opt-in`，当前关闭)**：
  - 保留 `core/router.md` 与 `adapters/cli/` 挂载能力；未来若希望升级为跨 CLI 任务总控（`ketchup → handoff → recall`），只需在 `vault/projects/<project>/handoffs/` 启用状态文档协议与 CLI Hook，无需重构地基。

---

## 2. 三层解耦架构

```text
业务工作区 (Italy 等，完全零侵入)
        │  手动/节点移交 .md 文件路径或放入 vault/inbox/
        ▼
┌─────────────────────────────────────────────────────────────┐
│  1. Intake & Gate Layer (engine/intake.py + sanitizer.py)   │
│     • 只读复制外部 .md，自动补齐标准 Frontmatter             │
│     • 合并框架通用脱敏规则 + 私有业务黑名单，未通过直接阻断   │
├─────────────────────────────────────────────────────────────┤
│  2. Core Knowledge & Capability Layer (vault/ + core/)      │
│     • core/skills/       : 工具无关的模板型 SKILL.md 资产    │
│     • vault/projects/    : overview + decisions + mistakes  │
│     • engine/indexer.py  : 自动提取跨项目互通错题 → 薄红线索引│
├─────────────────────────────────────────────────────────────┤
│  3. Pluggable Adapter Layer (adapters/)                     │
│     • Sinks : local-mirror (默认演练) | feishu-wiki (个人飞书)│
│     • CLIs  : antigravity | codex | workbuddy (严格 Opt-in) │
└─────────────────────────────────────────────────────────────┘
```

---

## 3. 核心数据契约

### 3.1 标准文档 Frontmatter

```yaml
---
doc_id: "italy-mistakes"
title: "Italy 项目错题本"
project: "italy"
doc_type: "mistake-book"       # architecture | milestone | mistake-book | decision-adr | skill-doc
stage: "active"                # draft(跳过同步) | milestone(节点同步) | active(原地更新)
sanitized: true                # 必须为 true 且通过脱敏扫描
impact: "一句话总结业务或工程价值（供未来周报技能自动收割）"
tags: ["boundary-check"]
feishu_path: "项目沉淀/Italy"
---
```

### 3.2 一项目一本错题本（4 要素 + 跨项目互通高亮）

每条错题以 `## [M-<PROJECT>-<NNN>] <标题>` 开头，跨项目可复用的条目标注 `🔁 跨项目互通`：

- **元信息行**：`- **互通域**：\`<domain-tag>\` | **严重度**：高/中/低 | **复发次数**：<N> | **状态**：active`
- **4 要素**：`错题本身`、`犯过哪方面错`、`最终怎么修好的`、`可以借鉴的地方（红线）`
- **自动反哺规则**：
  - `indexer.py` 扫描所有项目的 `mistakes.md`，将 `status=active` 且标记互通（或同一互通域出现在 ≥2 个项目）的条目：
    1. 汇总到 `vault/index/cross-project-map.md`（跨项目高亮总表）；
    2. 单行红线提炼进 `vault/index/redlines.md`（严格控制在 `max_redlines_lines: 80` 行内，防止上下文污染）；
    3. 复发次数 ≥ 2 或跨项目 ≥ 2 时，自动输出“建议晋升为固定 Skill / Checklist”提示。

---

## 4. 二开对接位（对接开源生态）

1. **飞书富文本块级增量同步**：`adapters/sinks/feishu_wiki.py` 已内置纯标准库 OpenAPI 基础实现；若需保留飞书评论与精细块级 Diff，可在该适配器内直接桥接 `samuelyhy/feishu-wiki-sync` 或 `JackLee992/feishu-repo`。
2. **多 CLI 分发**：`core/skills/` 严格遵循 `SKILL.md` 开放规范（兼容 `vercel-labs/skills` 与 `dyoshikawa/rulesync`）。
3. **飞书多维表格总账**：`BaseSink` 已预留 `record_metadata()` 钩子，开启后可将每次同步的 `doc_id / project / impact / tags / remote_url` 同步写入个人飞书多维表格。

---

## 5. V1 验收对照（均已由自动化测试覆盖）

- **AC-1（解耦 & 零侵入）**：外部业务源文件只读不改；CLI 适配器默认 dry-run；框架仓零硬编码个人路径。
- **AC-2（阶段节点 & 幂等更新）**：`draft` 跳过；`milestone/active` 首次创建、变更原地更新、未变跳过。
- **AC-3（脱敏硬门禁）**：命中内网 IP / Token / 私有黑名单直接阻断同步并报告具体行号。
- **AC-4（一项目一错题本 + 互通高亮 + 薄索引）**：多项目同域自动识别互通并高亮，薄红线索引严格控行。
- **AC-5（模板型 Skill 沉淀 & 多 CLI 适配）**：含 `frame-mainline-module`、`grill-sharpen`、`bug-to-mistake` 等标准 Skill，且多 CLI 适配器可无损映射。
