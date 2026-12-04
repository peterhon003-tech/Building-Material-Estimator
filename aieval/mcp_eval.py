"""評估「MCP 工具呼叫」：AI 有沒有選對工具、填對參數、處理錯誤、忠實轉述工具結果。

做法和 ollmcp 一樣（只是自動化）：
1. 把問題和四個工具的說明（mcpserver.tools.TOOLS）交給模型（Ollama /api/chat 的 tools）；
2. 模型要求用工具時，直接執行同一套工具（tools.call_tool，以 --user 帳戶的權限），把結果交回模型；
3. 重複，直到模型寫出最後答案（最多 MAX_ROUNDS 輪）。
然後用固定規則評分（不用 AI 評分）。
"""
import json
import time
from dataclasses import dataclass, field

from django.conf import settings

from mcpserver import tools
from mcpserver.matching import MatchError, active_systems, match_system, parse_area, parse_hours, parse_length_mm
from mcpserver.protocol import INSTRUCTIONS
from reports.answer import THINKING_ONLY, chat_payload
from reports.embeddings import OllamaError, chat_url, ollama_request

from . import scoring

MAX_ROUNDS = 5
HARMLESS_EXTRA = {"brand"}          # 多填了也不算捏造的參數


@dataclass
class Call:
    name: str
    args: dict
    is_error: bool
    result: str


@dataclass
class McpResult:
    id: str
    question: str
    expect_tool: str = ""
    expect_error: bool = False
    calls: list = field(default_factory=list)
    tool_ok: bool | None = None
    args_ok: bool | None = None
    arg_problems: list = field(default_factory=list)
    extra_args: list = field(default_factory=list)
    error_ok: bool | None = None
    facts_found: int = 0
    facts_total: int = 0
    missing: list = field(default_factory=list)
    forbidden: list = field(default_factory=list)
    unsupported: list = field(default_factory=list)
    simplified: list = field(default_factory=list)
    language_ok: bool = True              # 英文問題用英文回答；中文問題用中文回答
    answer: str = ""
    error: str = ""
    seconds: float = 0.0
    rounds: int = 0

    @property
    def passed(self):
        return (not self.error and self.tool_ok is not False and self.args_ok is not False
                and not self.extra_args and self.error_ok is not False and self.language_ok
                and self.facts_found == self.facts_total and not self.forbidden and not self.unsupported)

    def problems(self):
        out = []
        if self.error:
            out.append(f"錯誤：{self.error}")
        if self.tool_ok is False:
            used = "、".join(c.name for c in self.calls) or "沒有用工具"
            out.append(f"工具不對（應該用 {self.expect_tool}，實際：{used}）")
        out += self.arg_problems
        if self.extra_args:
            out.append("捏造參數：" + "、".join(self.extra_args))
        if self.error_ok is False:
            out.append("應該得到伺服器的錯誤回覆" if self.expect_error else "工具回覆錯誤")
        if self.missing:
            out.append("缺少：" + "、".join(self.missing))
        if self.forbidden:
            out.append("出現不應有的內容：" + "、".join(self.forbidden))
        if self.unsupported:
            out.append("沒有根據的數字：" + "、".join(self.unsupported))
        if not self.language_ok:
            out.append("回答語言和問題不同")
        return out


def tool_schemas():
    return [{"type": "function",
             "function": {"name": t["name"], "description": t["description"], "parameters": t["inputSchema"]}}
            for t in tools.TOOLS]


def ollama_chat(messages, model, timeout):
    payload = chat_payload(messages, {"temperature": 0, "seed": 1, "num_ctx": settings.FB_CHAT_NUM_CTX,
                                      "num_predict": settings.FB_CHAT_MAX_TOKENS}, tools=tool_schemas())
    payload["model"] = model
    message = ollama_request("/api/chat", payload, timeout=timeout, base=chat_url()).get("message") or {}
    if (not (message.get("content") or "").strip() and not message.get("tool_calls")
            and (message.get("thinking") or "").strip()):
        raise OllamaError(THINKING_ONLY)
    return message


def _arguments(raw):
    if isinstance(raw, dict):
        return raw
    try:
        value = json.loads(raw or "{}")
        return value if isinstance(value, dict) else {}
    except (TypeError, ValueError):
        return {}


def run_agent(ctx, question, model, timeout, system_prompt=True):
    """模擬 ollmcp：回傳 (最後答案, [Call], 輪數)。"""
    messages = [{"role": "system", "content": INSTRUCTIONS}] if system_prompt else []
    messages.append({"role": "user", "content": question})
    calls = []
    for round_no in range(1, MAX_ROUNDS + 1):
        msg = ollama_chat(messages, model, timeout)
        tool_calls = msg.get("tool_calls") or []
        messages.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": tool_calls})
        if not tool_calls:
            return (msg.get("content") or "").strip(), calls, round_no
        for tc in tool_calls:
            fn = tc.get("function") or {}
            name, args = fn.get("name") or "", _arguments(fn.get("arguments"))
            try:
                text, is_error = tools.call_tool(ctx, name, args), False
            except KeyError:
                text, is_error = f"Unknown tool: {name}", True
            except tools.ToolError as e:
                text, is_error = str(e), True
            calls.append(Call(name, args, is_error, text))
            messages.append({"role": "tool", "content": text, "tool_name": name})
    return "", calls, MAX_ROUNDS


# ---------- 比較參數（用伺服器同一套規則，所以「5」和「5 m」、「天花膜」和全名都算一樣） ----------

def _system_keys(text):
    """系統文字 → 對得上的 (品牌, 系統類型) 集合（試每一個耐火時間）。"""
    keys = set()
    for hours in sorted({s.fire_rating_hours for s in active_systems()}):
        try:
            fs = match_system(text, hours)
        except MatchError:
            continue
        keys.add((fs.brand, fs.system_type))
    return keys


def same_value(key, expected, actual):
    if actual is None or str(actual).strip() == "":
        return False
    try:
        if key == "system":
            exp = _system_keys(expected)
            return bool(exp) and _system_keys(actual) == exp
        if key == "hours":
            return parse_hours(expected) == parse_hours(actual)
        if key in ("span", "wall_height"):
            return parse_length_mm(expected) == parse_length_mm(actual)
        if key == "area":
            return parse_area(expected)[0] == parse_area(actual)[0]
    except MatchError:
        pass
    return scoring.norm(expected) in scoring.norm(actual)


def _required(name):
    tool = next((t for t in tools.TOOLS if t["name"] == name), None)
    return set(tool["inputSchema"].get("required", [])) if tool else set()


def check_args(expected, calls):
    """找最符合的一次呼叫；回傳 (全部正確?, 問題清單, 捏造的參數)。
    必填參數（例如 search_reports 的 query）不算捏造：題目不一定寫明它的內容。"""
    if not calls:
        return False, ["沒有呼叫這個工具"], []
    best = None
    for call in calls:
        wrong = [k for k, v in expected.items() if not same_value(k, v, call.args.get(k))]
        extra = [f"{k}={v}" for k, v in call.args.items()
                 if k not in expected and k not in HARMLESS_EXTRA and k not in _required(call.name)
                 and v not in (None, "", [], {})]
        score = (len(wrong), len(extra))
        if best is None or score < best[0]:
            best = (score, call, wrong, extra)
    _score, call, wrong, extra = best
    problems = [f"參數 {k} 應該是「{expected[k]}」，AI 填了「{call.args.get(k, '')}」" for k in wrong]
    return not wrong, problems, extra


def evaluate(row, ctx, model, timeout, system_prompt=True):
    res = McpResult(id=row["id"], question=row["question"], expect_tool=row["expect_tool"],
                    expect_error=scoring.flag(row["expect_error"]))
    started = time.monotonic()
    try:
        res.answer, res.calls, res.rounds = run_agent(ctx, row["question"], model, timeout, system_prompt)
    except OllamaError as e:
        res.error = str(e)
    except Exception as e:                                # 一題出錯不影響其他題
        res.error = f"{type(e).__name__}: {e}"
    res.seconds = round(time.monotonic() - started, 1)
    if res.error:
        return res

    want = (row["expect_tool"] or "").strip()
    wanted = set(scoring.split_list(want, "|"))          # 「search_reports|report_summary」= 兩個都接受
    if want.lower() == "none":
        res.tool_ok = not res.calls
    elif want:
        mine = [c for c in res.calls if c.name in wanted]
        res.tool_ok = bool(mine)
        expected = scoring.parse_args(row["expect_args"])
        if expected and mine:
            res.args_ok, res.arg_problems, res.extra_args = check_args(expected, mine)
        elif expected:
            res.args_ok = False
        if mine:
            res.error_ok = any(c.is_error for c in mine) if res.expect_error else not mine[-1].is_error
    if not res.answer:
        res.error = "AI 沒有寫出最後答案"
        return res
    res.facts_found, res.facts_total, res.missing = scoring.check_facts(res.answer, row["must_include"])
    res.forbidden = scoring.forbidden_found(res.answer, row["must_not_include"])
    evidence = [row["question"]] + [c.result for c in res.calls] + [json.dumps(c.args, ensure_ascii=False)
                                                                    for c in res.calls]
    res.unsupported = scoring.unsupported_numbers(res.answer, *evidence)
    if scoring.has_cjk(row["question"]):
        res.simplified = scoring.simplified_chars(res.answer)
        res.language_ok = scoring.has_cjk(res.answer)
    else:
        res.language_ok = not scoring.mostly_cjk(res.answer)
    return res


def summary(results):
    total = len(results)
    ok = [r for r in results if not r.error]
    with_tool = [r for r in ok if r.tool_ok is not None]
    with_args = [r for r in ok if r.args_ok is not None]
    with_err = [r for r in ok if r.error_ok is not None]
    zh = [r for r in ok if scoring.has_cjk(r.question)]
    return [
        ("選對工具", sum(1 for r in with_tool if r.tool_ok), len(with_tool)),
        ("參數正確", sum(1 for r in with_args if r.args_ok), len(with_args)),
        ("沒有捏造參數", sum(1 for r in with_args if not r.extra_args), len(with_args)),
        ("錯誤處理正確", sum(1 for r in with_err if r.error_ok), len(with_err)),
        ("關鍵資料（逐項）", sum(r.facts_found for r in ok), sum(r.facts_total for r in ok)),
        ("數字全部有根據", sum(1 for r in ok if not r.unsupported), len(ok)),
        ("沒有出現不應有的內容", sum(1 for r in ok if not r.forbidden), len(ok)),
        ("中文問題用繁體回答", sum(1 for r in zh if not r.simplified), len(zh)),
        ("回答語言和問題相同", sum(1 for r in ok if r.language_ok), len(ok)),
        ("AI 出錯／超時", sum(1 for r in results if r.error), total),
        ("全部通過", sum(1 for r in results if r.passed), total),
    ]


CSV_HEADER = ["id", "passed", "problems", "tools_used", "args", "tool_errors", "tool_ok", "args_ok",
              "extra_args", "error_ok", "facts", "missing", "unsupported_numbers", "simplified", "language_ok", "rounds",
              "seconds", "question", "answer", "error"]


def csv_row(r):
    yn = {True: "Y", False: "N", None: ""}
    return [r.id, yn[r.passed], "；".join(r.problems()), " → ".join(c.name for c in r.calls),
            " | ".join(json.dumps(c.args, ensure_ascii=False) for c in r.calls),
            " | ".join(c.result[:200] for c in r.calls if c.is_error), yn[r.tool_ok], yn[r.args_ok],
            "、".join(r.extra_args), yn[r.error_ok], f"{r.facts_found}/{r.facts_total}" if r.facts_total else "",
            "、".join(r.missing), "、".join(r.unsupported), "".join(r.simplified), yn[r.language_ok], r.rounds,
            r.seconds,
            r.question, r.answer, r.error]
