"""Provider clients for the local workbench dispatcher."""
import json
import os
from pathlib import Path
from queue import Empty, Queue
import secrets
import shutil
import subprocess
from threading import Lock, Thread
import time
from urllib.parse import urlencode

import httpx

WORKBUDDY = "https://www.workbuddy.cn/openapi/v2"
WB_SCOPES = "user.localassistant.readable user.localassistant.invokable"


class ProviderError(Exception):
    def __init__(self, message, state="failed"):
        super().__init__(message)
        self.state = state


def codex_command():
    override = os.environ.get("PERSONAL_CODEX_COMMAND")
    command = override or shutil.which("codex")
    if override:
        return override
    if os.name == "nt" and command:
        vendor = Path(command).parent / "vendor" / "x86_64-pc-windows-msvc" / "bin" / "codex.exe"
        if vendor.is_file():
            return str(vendor)
        embedded = os.environ.get("CODEX_CLI_PATH")
        if embedded and Path(embedded).is_file():
            return embedded
    return command


class Codex:
    def __init__(self, cwd, emit, register):
        self.cwd = cwd
        self.emit = emit
        self.register = register
        self.inbox = Queue()
        self.guard = Lock()
        self.approvals = {}
        self.serial = 0
        self.process = None

    def __enter__(self):
        executable = codex_command()
        if not executable:
            raise ProviderError("找不到本机 Codex 命令。")
        args = [executable, "app-server", "--listen", "stdio://", "--disable", "hooks"]
        if os.name == "nt" and Path(executable).suffix.lower() in {".cmd", ".bat"}:
            args = [os.environ.get("ComSpec", "cmd.exe"), "/d", "/c", *args]
        self.process = subprocess.Popen(
            args, cwd=self.cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, bufsize=1, encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        Thread(target=self.read, daemon=True).start()
        return self

    def __exit__(self, *_):
        self.shutdown()

    def shutdown(self):
        if self.process and self.process.poll() is None:
            try:
                self.process.stdin.close()
                self.process.wait(2)
            except subprocess.TimeoutExpired:
                self.process.terminate()
                self.process.wait(5)
            except OSError:
                self.process.wait(5)

    def read(self):
        for line in self.process.stdout:
            try:
                self.inbox.put(json.loads(line))
            except ValueError:
                continue
        self.inbox.put(None)

    def write(self, value):
        with self.guard:
            self.process.stdin.write(json.dumps(value, ensure_ascii=False) + "\n")
            self.process.stdin.flush()

    def response(self, request, result):
        self.write({"id": request, "result": result})

    def receive(self, timeout):
        try:
            data = self.inbox.get(timeout=timeout)
        except Empty as exc:
            raise ProviderError("Codex 的响应超时，请检查客户端状态。", "uncertain") from exc
        if data is None:
            raise ProviderError("Codex App Server 已断开。")
        return data

    def rpc(self, method, params):
        self.serial += 1
        identifier = self.serial
        self.write({"method": method, "params": params, "id": identifier})
        end = time.monotonic() + 40
        while time.monotonic() < end:
            data = self.receive(max(.1, end - time.monotonic()))
            if data.get("id") == identifier and "method" not in data:
                if "error" in data:
                    msg = data["error"].get("message", "调用失败")
                    raise ProviderError(f"Codex {method}: {msg[:800]}")
                return data["result"]
            self.handle(data)
        raise ProviderError("Codex 接收任务结果不明确。", "uncertain")

    def handle(self, data):
        method = data.get("method")
        args = data.get("params") or {}
        if "id" in data and method:
            request = data["id"]
            if method in ("item/commandExecution/requestApproval", "item/fileChange/requestApproval"):
                allowed = args.get("availableDecisions") or ["accept", "decline"]
                choices = [value for value in ("accept", "decline", "cancel") if value in allowed]
                if not choices:
                    self.response(request, {"decision": "decline"})
                    return
                key = str(request)
                self.approvals[key] = (request, choices)
                self.emit("approval", {
                    "key": key, "reason": str(args.get("reason") or "Codex 请求审批")[:1500],
                    "command": str(args.get("command") or "")[:3000],
                    "directory": str(args.get("cwd") or args.get("grantRoot") or ""),
                    "choices": choices,
                }, "waiting")
            elif method in ("item/tool/requestUserInput", "tool/requestUserInput"):
                key = str(request)
                questions = args.get("questions") or []
                self.approvals[key] = (request, [str(q.get("id")) for q in questions], "answers")
                self.emit("question", {"key": key, "questions": questions}, "waiting")
            else:
                self.write({"id": request, "error": {"code": -32601, "message": "This approval type must be handled in Codex."}})
                self.emit("notice", {"text": "当前审批类型请在 Codex 中处理。"})
        elif method == "turn/plan/updated":
            self.emit("plan", {"steps": args.get("plan", [])})
        elif method == "item/agentMessage/delta":
            self.emit("delta", {"text": args.get("delta", ""), "item": args.get("itemId", "")})
        elif method == "item/completed":
            item = args.get("item") or {}
            if item.get("type") == "fileChange":
                self.emit("files", {"state": item.get("status"), "paths": [x.get("path") for x in item.get("changes", [])]})
            elif item.get("type") == "agentMessage":
                self.emit("reply", {"text": item.get("text", ""), "item": item.get("id", "")})
        elif method == "serverRequest/resolved":
            key = str(args.get("requestId"))
            self.approvals.pop(key, None)
            self.emit("resolved", {"key": key})

    def decide(self, key, decision, answers):
        approval = self.approvals.get(key)
        if not approval:
            return False
        if len(approval) == 3:
            if answers is None or any(name not in approval[1] or not text.strip() for name, text in answers.items()):
                return False
            answer = {"answers": {name: {"answers": [text]} for name, text in answers.items()}}
        else:
            if decision not in approval[1]:
                return False
            answer = {"decision": decision}
        self.response(approval[0], answer)
        self.approvals.pop(key, None)
        return True

    def run(self, thread_id, prompt):
        self.rpc("initialize", {"clientInfo": {"name": "personal_workbench", "title": "工作记", "version": "1.0.0"}})
        self.write({"method": "initialized", "params": {}})
        params = {"cwd": str(self.cwd), "sandbox": "workspace-write", "approvalPolicy": "on-request"}
        if thread_id:
            params.update(threadId=thread_id, excludeTurns=True)
        opened = self.rpc("thread/resume" if thread_id else "thread/start", params)
        thread_id = opened["thread"]["id"]
        self.register(thread_id)
        turn = self.rpc("turn/start", {"threadId": thread_id, "input": [{"type": "text", "text": prompt} ]})["turn"]["id"]
        self.emit("provider_turn", {"turn_id": turn}, "running")
        end = time.monotonic() + 3600
        while time.monotonic() < end:
            data = self.receive(max(.1, end - time.monotonic()))
            args = data.get("params") or {}
            if data.get("method") == "turn/completed" and args.get("turn", {}).get("id") == turn:
                result = args["turn"]
                if result["status"] != "completed":
                    error = result.get("error") or {}
                    raise ProviderError(str(error.get("message") or "Codex 本轮未完成。")[:1000])
                return
            self.handle(data)
        raise ProviderError("Codex 本轮的跟踪超时。", "uncertain")


class WorkBuddy:
    """OAuth credentials stay in the local server data directory."""
    def __init__(self, root, http=None):
        self.path = root / "workbuddy-oauth.json"
        self.http = http or httpx.Client(timeout=10, follow_redirects=False)
        self.guard = Lock()

    def close(self):
        self.http.close()

    def read(self):
        if not self.path.is_file():
            return {}
        return json.loads(self.path.read_text(encoding="utf-8"))

    def write(self, value):
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(value), encoding="utf-8")
        temporary.replace(self.path)

    def configure(self, client_id, client_secret, redirect):
        state = secrets.token_urlsafe(32)
        with self.guard:
            self.write({
                "client_id": client_id, "client_secret": client_secret, "redirect": redirect,
                "state": state, "state_expires": time.time() + 600,
            })
        return WORKBUDDY + "/authorize?" + urlencode({
            "response_type": "code", "client_id": client_id, "redirect_uri": redirect,
            "scope": WB_SCOPES, "state": state,
        })

    def exchange(self, data, **fields):
        try:
            response = self.http.post(WORKBUDDY + "/token", data={
                "client_id": data["client_id"], "client_secret": data["client_secret"], **fields,
            })
            response.raise_for_status()
            tokens = response.json()
            data["access_token"] = tokens["access_token"]
            if tokens.get("refresh_token"):
                data["refresh_token"] = tokens["refresh_token"]
            data["expires"] = time.time() + int(tokens["expires_in"]) - 30
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            raise ProviderError("WorkBuddy 授权未成功或已失效，请在设置中重新授权。", "authorization") from exc

    def callback(self, code, state):
        with self.guard:
            data = self.read()
            if time.time() >= data.get("state_expires", 0) or not secrets.compare_digest(
                state.encode(), data.get("state", "").encode()
            ):
                raise ProviderError("授权申请已过期，请重新发起授权。", "authorization")
            data.pop("state", None)
            data.pop("state_expires", None)
            self.write(data)
            self.exchange(data, grant_type="authorization_code", code=code, redirect_uri=data["redirect"])
            self.write(data)

    def token(self):
        external = os.environ.get("PERSONAL_WORKBUDDY_ACCESS_TOKEN")
        if external:
            return external
        with self.guard:
            data = self.read()
            if data.get("access_token") and data.get("expires", 0) > time.time():
                return data["access_token"]
            if not data.get("refresh_token"):
                raise ProviderError("请先在设置中连接 WorkBuddy 本地助理。", "authorization")
            self.exchange(data, grant_type="refresh_token", refresh_token=data["refresh_token"])
            self.write(data)
            return data["access_token"]

    def api(self, method, relative="", **options):
        token = self.token()
        try:
            response = self.http.request(method, WORKBUDDY + "/localassistant" + relative,
                                         headers={"Authorization": "Bearer " + token}, **options)
            if response.status_code in (401, 403):
                raise ProviderError("WorkBuddy 授权失效或缺少本地助理权限。", "authorization")
            if response.status_code >= 500 and method == "POST":
                raise ProviderError("WorkBuddy 可能已收到消息，请核对后再派单。", "uncertain")
            response.raise_for_status()
            data = response.json()
            if data.get("code") != 0:
                raise ProviderError("WorkBuddy 接口未确认成功，请检查客户端与开放平台权限。")
            return data["data"]
        except httpx.RequestError as exc:
            status = "uncertain" if method == "POST" else "offline"
            raise ProviderError("与 WorkBuddy 的连接暂时中断。", status) from exc
        except (httpx.HTTPStatusError, ValueError, KeyError) as exc:
            raise ProviderError("WorkBuddy 接口返回无法处理的结果。") from exc

    def online(self):
        return bool(self.api("GET").get("online"))

    def send(self, text):
        return self.api("POST", "/message", json={"content": text, "msg_type": "text"})["message_id"]

    def history(self, cursor):
        return self.api("GET", "/message", params={"message_id": cursor}).get("messages", [])

    def configured(self):
        data = self.read()
        return bool(os.environ.get("PERSONAL_WORKBUDDY_ACCESS_TOKEN") or data.get("access_token"))
