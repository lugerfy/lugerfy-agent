---
name: intake-milestone
description: 在业务工作区完成某个阶段节点后，以零侵入方式将脱敏后的阶段 Markdown 或方案通过被动接收接口沉淀到个人中台并幂等同步至个人飞书。
category: personal
version: 1.0.0
---

# 阶段节点被动接收与沉淀（Passive Intake）

## 核心原则
- **零侵入业务区**：绝不在业务仓库内写入中台配置或修改业务文件；只把业务区产出的 `.md` 路径交给中台 `intake` 接口。
- **脱敏先于出本地**：任何进入个人飞书的文档必须抽象业务敏感实体并通过脱敏门禁。

## 标准执行步骤
1. 在业务工作区完成阶段工作后，整理一份脱敏后的阶段 `.md`（或放入 `vault/inbox/`）。
2. 在中台 `framework/` 目录调用被动接收接口：
   ```powershell
   python cli.py intake --source "<外部md路径>" --project <project> --type milestone --stage milestone --impact "<一句话价值>"
   ```
3. 检查生成的 `vault/projects/<project>/milestones/*.md`，确认 `sanitized: true` 且无敏感业务字样。
4. 执行 `python cli.py sync --project <project>` 完成脱敏扫描、红线索引刷新与飞书原地幂等更新。

## 可观察验收条件
- [ ] 外部业务区原文件字节内容与时间戳保持完全未修改。
- [ ] `sync` 首次创建远程文档，二次无改动显示 `SKIP`，改动后原地 `UPDATE`。
