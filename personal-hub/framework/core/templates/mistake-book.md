---
doc_id: "<project>-mistakes"
title: "<Project> 项目错题本"
project: "<project>"
doc_type: "mistake-book"
stage: "active"
sanitized: true
impact: "沉淀 <Project> 业务与工程高频踩坑，形成可复用防错红线"
tags: ["mistakes", "<project>"]
feishu_path: "项目沉淀/<Project>"
---

# <Project> 项目错题本

> **记录规范**：一个项目一本错题本；跨项目通用的条目在标题后标注 `🔁 跨项目互通` 并填写统一的 `互通域` 标签，中台会自动高亮并抽取红线至 `vault/index/redlines.md`。

---

## [M-<PROJECT>-001] <错题简明标题> `🔁 跨项目互通`
- **互通域**：`<domain-tag>` | **严重度**：高 | **复发次数**：1 | **状态**：active | **最近验证**：YYYY-MM-DD
- **错题本身**：<客观现象、触发场景与错误表现（已脱敏）>
- **犯过哪方面错**：<根因分类，如边界缺失、状态假设错误、接口契约漂移等>
- **最终怎么修好的**：<具体修复方案与回归测试验证方式>
- **可以借鉴的地方（红线）**：<一句话可执行的防错红线，用于反哺后续工作>
