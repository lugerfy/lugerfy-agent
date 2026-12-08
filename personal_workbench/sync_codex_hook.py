"""Codex desktop lifecycle adapter. Saves only model-curated MCP snapshots."""
import json
from pathlib import Path
import re
import sys
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from personal_workbench.sync import OpenTask
from personal_workbench.sync_bridge import Bridge

CONTINUATION = "请把本轮业务进展补写到同一份中台工作文档。"
OPEN = re.compile(r"^\s*(?:继续|关联)\s*(WK-[1-9]\d{0,15})\b", re.IGNORECASE)
NEW = re.compile(r"^\s*新建中台任务")


def run(data, bridge):
    if data.get("permission_mode") == "plan" or not data.get("session_id"):
        return {}
    session, turn = data["session_id"], data.get("turn_id", "")
    saved = bridge.session(session)
    prompt = data.get("prompt") or ""
    if data.get("hook_event_name") == "UserPromptSubmit":
        selected = OPEN.match(prompt)
        requested = selected[1].upper() if selected else None
        if not saved or NEW.match(prompt) or (requested and requested != saved["work_id"]):
            binding = f'{session}:{turn or uuid4().hex}' if saved else session
            opened = bridge.open(OpenTask(client_task_id=binding, work_id=requested))
            if opened["delivery"] not in ("pending", "delivered"):
                return {"systemMessage": "中台任务绑定失败，请检查任务号。"}
            work = opened.get("work_id") or requested
            bridge.remember(session, binding, work)
        else:
            binding, work = saved["binding"], saved["work_id"]
            if not work:
                opened = bridge.open(OpenTask(client_task_id=binding))
                work = opened.get("work_id")
                if work:
                    bridge.remember(session, binding, work)
        parts = [
            f"本轮使用中台客户端标识 {binding}。",
            f"中台任务号 {work}。" if work else "待取得中台任务号时，可以先按客户端标识暂存。",
            f"调用 sync_work 时传 turn_id={turn}。" if turn else "",
            "使用 workbench-sync 的 read_work 读取最新版本。在关键进展和本轮结束前调用 sync_work，"
            "提交保留有效旧结论的完整结构化摘要。写业务事实、结论和下一步，过滤聊天原文、密钥和命令日志。"
            "版本冲突时读取最新版合并后重试。仅当所有工作完成时将状态设为 done。",
        ]
        return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": " ".join(parts)}}
    if data.get("hook_event_name") == "Stop" and saved and turn and not data.get("stop_hook_active"):
        if not bridge.checkpointed(saved["binding"], turn):
            return {"decision": "block", "reason": (
                f"{CONTINUATION} 调用 workbench-sync 的 sync_work，client_task_id={saved['binding']}，"
                f"turn_id={turn}。先读最新版；没有变更就保留现有正文。若工具不可用，提示用户待补同步。"
            )}
    return {}


if __name__ == "__main__":
    try:
        event = json.load(sys.stdin)
        result = run(event, Bridge("codex")) if event.get("permission_mode") != "plan" else {}
    except Exception:
        result = {"systemMessage": "中台同步暂不可用，当前 Codex 工作可以继续。"}
    print(json.dumps(result, ensure_ascii=True))
