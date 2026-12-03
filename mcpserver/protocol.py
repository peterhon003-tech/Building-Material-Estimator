"""MCP 協定（stdio）：一行一個 JSON-RPC 2.0 訊息。

客戶端（例如 ollmcp）寫入我們的 stdin，我們把回覆寫到 stdout：
    initialize                 → 回覆伺服器資料和支援的功能（只有 tools）
    notifications/initialized  → 通知，不用回覆
    tools/list                 → 回覆工具清單（tools.tool_list()）
    tools/call                 → 執行工具，回覆 {"content": [{"type": "text", ...}], "isError": ...}
    ping                       → 回覆 {}
注意：stdout 只可以寫 MCP 訊息，其他任何文字（記錄、警告）都要寫到 stderr，否則客戶端會讀錯。
這裏自己實作協定（不用 SDK），方便看清楚每一步；工具的寫法和官方 SDK 一樣容易轉換。
"""
import json
import logging
import sys

from . import tools

log = logging.getLogger(__name__)

SERVER_INFO = {"name": "fireboard", "version": "1.0"}
SUPPORTED_VERSIONS = ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]
INSTRUCTIONS = ("防火板計價系統（Fire Board Estimator）。計價用 estimate，列出系統用 list_systems，"
                "查報告原文用 search_reports，報告摘要用 report_summary。只填用戶提供了的參數，不要猜。"
                "數字一定要照抄工具的結果，不要自己計算、加總或估計。用繁體中文回答（用戶用英文就用英文）。")

PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL_ERROR = -32700, -32600, -32601, -32602, -32603


class McpServer:
    def __init__(self, ctx, on_call=None):
        self.ctx = ctx
        self.on_call = on_call          # 每次 tools/call 之後呼叫（記錄使用紀錄）

    # ----- 主循環 -----
    def serve(self, stdin=None, stdout=None):
        stdin = stdin or sys.stdin.buffer
        stdout = stdout or sys.stdout.buffer
        for raw in stdin:
            line = raw.decode("utf-8", "replace").strip() if isinstance(raw, bytes) else raw.strip()
            if not line:
                continue
            for reply in self.handle_line(line):
                stdout.write((json.dumps(reply, ensure_ascii=False) + "\n").encode("utf-8"))
                stdout.flush()

    def handle_line(self, line):
        """處理一行，回傳要寫出的回覆（可能沒有）。"""
        try:
            msg = json.loads(line)
        except ValueError:
            return [_error(None, PARSE_ERROR, "Parse error")]
        batch = msg if isinstance(msg, list) else [msg]
        replies = [r for r in (self.handle(m) for m in batch) if r is not None]
        return replies

    def handle(self, msg):
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            return _error(msg.get("id") if isinstance(msg, dict) else None, INVALID_REQUEST, "Invalid request")
        if "method" not in msg:
            return None                 # 客戶端回覆我們的請求（我們不會發出請求），不用理會
        method, msg_id, params = msg["method"], msg.get("id"), msg.get("params") or {}
        is_notification = "id" not in msg
        handler = {
            "initialize": self.initialize,
            "ping": lambda p: {},
            "tools/list": lambda p: {"tools": tools.tool_list()},
            "tools/call": self.tools_call,
            # 我們只提供工具；有些客戶端仍會查詢以下清單，回覆空清單即可
            "resources/list": lambda p: {"resources": []},
            "resources/templates/list": lambda p: {"resourceTemplates": []},
            "prompts/list": lambda p: {"prompts": []},
        }.get(method)
        if handler is None:
            return None if is_notification else _error(msg_id, METHOD_NOT_FOUND, f"Method not found: {method}")
        try:
            result = handler(params)
        except InvalidParams as e:
            return None if is_notification else _error(msg_id, INVALID_PARAMS, str(e))
        except Exception:                                   # 不可以令伺服器停止
            log.exception("MCP 處理 %s 時出錯", method)
            return None if is_notification else _error(msg_id, INTERNAL_ERROR, "Internal error")
        return None if is_notification else {"jsonrpc": "2.0", "id": msg_id, "result": result}

    # ----- 各方法 -----
    def initialize(self, params):
        wanted = params.get("protocolVersion")
        version = wanted if wanted in SUPPORTED_VERSIONS else SUPPORTED_VERSIONS[0]
        return {"protocolVersion": version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": SERVER_INFO,
                "instructions": INSTRUCTIONS}

    def tools_call(self, params):
        name = params.get("name")
        args = params.get("arguments") or {}
        if not isinstance(args, dict):
            raise InvalidParams("arguments 要是 object")
        try:
            text, is_error = tools.call_tool(self.ctx, name, args), False
        except KeyError:
            raise InvalidParams(f"Unknown tool: {name}")
        except tools.ToolError as e:
            text, is_error = str(e), True               # 交回給 AI：它可以按訊息改正參數再試
        if self.on_call:
            self.on_call(name, args, is_error)
        return {"content": [{"type": "text", "text": text}], "isError": is_error}


class InvalidParams(Exception):
    pass


def _error(msg_id, code, message):
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}
