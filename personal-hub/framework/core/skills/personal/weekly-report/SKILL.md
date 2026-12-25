---
name: weekly-report
description: （V1.5 预留技能）自动汇总近 7 天中台同步的阶段文档 impact、错题修复与新沉淀 Skill，生成“业务汇报版 + 个人技术复盘版”双视角周报。
category: personal
version: 0.1.0-draft
---

# 个人周报双视角自动汇总（V1.5 预留）

## 输入源
1. `vault/state/sync-manifest.json` 中近 7 天更新记录的 `impact` 与 `project` 字段。
2. 各项目 `mistakes.md` 本周新增/修复的错题条目。
3. 本周新增或迭代的 `core/skills/` 资产。

## 标准输出结构
### 版本 A：对外业务汇报版
- **本周核心产出**（按项目聚合 `impact`，突出结果而非流水账）
- **关键风险与已闭环问题**（脱敏抽象表述）
- **下周重点计划**

### 版本 B：对内个人成长复盘版
- **本周新避开的坑 / 新增红线**
- **本周沉淀或打磨的 Skill**
- **下周重点提升方向**
