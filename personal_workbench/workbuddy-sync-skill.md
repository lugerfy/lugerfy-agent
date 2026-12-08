---
name: workbench-sync
description: Use for a WorkBuddy task started via 同步到中台, or when continuing a WK task. Maintain one live, structured work document through the workbench-sync MCP tools.
---

# 同步到中台

按用户原始要求完成工作，同时维护一份中台工作文档。每个任务使用一个中台编号。

中台网页派单会提供 WK 编号、执行轮次 run_id 和实际工作区。先在该目录调用 workspace_checkpoint，传 run_id、工作区路径和 running。仍按下列步骤维护同一份工作文档。每次关键变化回传进展，完成后调用 workspace_checkpoint 记录 succeeded 或 failed 及结果摘要。保留派单给出的回传标识。

1. 开始任务先调用 workbench-sync 的 open_work。新任务传一个简短标题，跨端续做传用户指定的 work_id。记住返回的 work_id 和 client_task_id；本聊天后续进展沿用这个标识。另开业务任务才新建编号。
2. 继续已有编号先调用 read_work，读取正文和 revision。新任务的初始版本为 0。同步初始目标，再在确认事实、形成决定、产出材料、发生阻塞时提交关键快照；每轮回复结束前核对并提交当前完整快照。
3. 用 sync_work 提交完整 snapshot。沿用确认的旧信息并改写有变化的章节。按字段分别写 title、status、objective、progress、facts、evidence、suggestions、open_questions、next_steps、artifacts。列表没有内容时传空数组。出处和产物用 label 和可选 location。工作未完成时使用 in_progress，暂时受阻用 blocked，确认全部完成后用 done。
4. 只提炼业务信息、核实后的数据、依据和下一步。会话全文、凭据、命令输出和无关文件不进入快照。
5. 收到 conflict 时先读取最新文档，合并已确认的内容，按最新版本重试。收到 pending 时告诉用户当前更新已在本机排队。最终回复包含 WK 编号与已确认的版本或待同步状态。
