"""MCP 工具：AI 可以呼叫的四個功能。全部只讀取和計算，不會修改任何資料。

每個工具：
- 用 matching.py 的規則把參數對上系統的選項；
- 呼叫網站同一套程式（estimator.services、reports.search）；
- 回傳精簡的文字（細模型讀長 JSON 容易混亂）。
"""
from dataclasses import dataclass
from decimal import Decimal

from django.apps import apps
from django.conf import settings

from estimator import services

from .matching import MatchError, active_systems, match_part, match_system, parse_area

PRICE_PERM = "estimator.view_materialprice"
MAX_HITS = 3
SNIPPET_CHARS = 400


@dataclass
class Context:
    user: object
    allow_prices: bool = False      # 伺服器設定 FB_MCP_ALLOW_PRICES，而且帳戶有價錢權限

    @property
    def show_prices(self):
        return self.allow_prices and self.user.has_perm(PRICE_PERM)


class ToolError(Exception):
    """工具不能完成；訊息交回給 AI（MCP 的 isError）。"""


def _num(d, places=4):
    if d is None:
        return "待定"
    d = Decimal(d).quantize(Decimal(1).scaleb(-places)).normalize()
    return f"{d:f}"


# ---------- 1. list_systems ----------

def list_systems(ctx):
    systems = active_systems()
    if not systems:
        return "系統內未有可計價的系統。"
    by_type = {}
    for s in systems:
        by_type.setdefault((s.get_brand_display(), s.system_type, s.get_system_type_display()), []).append(s)
    lines = ["可計價的系統（品牌 · 系統：耐火時間；其他要提供的資料）："]
    for (brand, stype, name), items in sorted(by_type.items(), key=lambda kv: (kv[0][0], kv[0][2])):
        hours = "、".join(f"{s.fire_rating_hours} 小時" for s in sorted(items, key=lambda x: x.fire_rating_hours))
        extra = ""
        first = items[0]
        if first.is_membrane:
            spans = sorted({o for s in items for o in s.span_options()})
            extra = "；要提供 RHS 跨度：" + "、".join(f"{Decimal(o) / 1000:g} m" for o in spans)
        elif first.is_partition:
            heights = sorted({o for s in items for o in s.height_options(350)})
            extra = "；要提供牆高（最高 " + (f"{Decimal(max(heights)) / 1000:g} m" if heights else "?") + "）"
        lines.append(f"- {brand} · {name}：{hours}{extra}")
    lines.append("計價請用 estimate 工具。")
    return "\n".join(lines)


# ---------- 2. estimate ----------

def estimate(ctx, system, hours, span="", wall_height="", stress="", area="", brand=""):
    try:
        fs = match_system(system, hours, brand)
        part, notes = match_part(fs, span=span, wall_height=wall_height, stress=stress)
        area_m2, area_note = parse_area(area)
    except MatchError as e:
        raise ToolError(str(e)) from e
    if area_note:
        notes.append(area_note)
    fs = services.find_system(fs.brand, fs.system_type, fs.fire_rating_hours)
    result = services.calculate(fs, include_prices=ctx.show_prices, area=area_m2, part=part)
    return format_result(result, area_m2, notes, ctx.show_prices)


def format_result(result, area, notes, show_prices):
    s = result.system
    head = result.label
    if area is not None:
        head += f" · 面積 {_num(area, 2)} m²"
    out = [head]
    info = [x for x in (s.frr_label and f"F.R.R. {s.frr_label}", s.report_no and f"測試報告 {s.report_no}",
                        result.rhs and f"RHS：{result.rhs}", result.stud and f"Stud：{result.stud}") if x]
    if info:
        out.append(" · ".join(info))
    out += [f"注意：{n}" for n in notes]
    out.append("材料（每 m² 用量" + ("；總用量 → 訂購數量" if area is not None else "") + "）：")
    for l in result.lines:
        row = f"{l.item_no}. {l.description}：{l.material} — 每 m² {_num(l.qty)} {l.unit}"
        if area is not None and l.qty is not None:
            row += f"；共 {_num(l.total_qty, 2)} → 訂購 {_num(l.order_qty, 2)} {l.unit}"
        if show_prices:
            row += f"；單價 HK${_num(l.unit_price, 2)}" if l.unit_price is not None else "；單價待提供"
        out.append(row)
    pending = result.qty_pending_lines
    if pending:
        out.append("用量待定（未計算）：" + "、".join(f"{l.item_no}. {l.description}" for l in pending))
    if show_prices:
        out.append(f"每 m² 合計（已計項目）：HK${_num(result.total, 2)}")
        if area is not None:
            out.append(f"總面積合計（已計項目）：HK${_num(result.grand_total, 2)}")
    else:
        out.append("（不包括價錢）")
    return "\n".join(out)


# ---------- 3. search_reports、4. report_summary ----------

def _reports_ready(ctx):
    if not apps.is_installed("reports"):
        raise ToolError("系統沒有測試報告功能。")
    from reports.switch import enabled
    if not enabled():
        raise ToolError("測試報告功能已停用。")
    if not ctx.user.has_perm("reports.view_report"):
        raise ToolError("這個帳戶沒有查看測試報告的權限。")


def _find_report(report_no):
    from reports.models import Report
    no = (report_no or "").strip()
    if not no:
        return None
    qs = Report.objects.filter(active=True, status=Report.READY)
    report = qs.filter(report_no__iexact=no).first() or qs.filter(report_no__icontains=no).first()
    if report is None:
        known = ", ".join(r for r in qs.exclude(report_no="").values_list("report_no", flat=True)[:30])
        raise ToolError(f"找不到報告「{no}」。現有報告：{known or '（沒有）'}。")
    return report


def search_reports(ctx, query, report_no=""):
    _reports_ready(ctx)
    from reports.search import search
    if not (query or "").strip():
        raise ToolError("請提供搜尋字眼。")
    report = _find_report(report_no)
    result = search(query, report_id=report.pk if report else None)
    hits = result.hits[:MAX_HITS]
    if not hits:
        return "報告中找不到相關內容。"
    out = []
    if result.warning:
        out.append(f"（{result.warning}）")
    for i, h in enumerate(hits, start=1):
        text = " ".join(h.chunk.text.split())
        if len(text) > SNIPPET_CHARS:
            text = text[:SNIPPET_CHARS] + "…"
        ocr = "，OCR 文字可能有錯字" if h.chunk.ocr else ""
        out.append(f"[{i}] 報告 {h.report.label()}，第 {h.page_no} 頁{ocr}：\n{text}")
    out.append("引用時請註明報告編號和頁數。")
    return "\n\n".join(out)


def report_summary(ctx, report_no):
    _reports_ready(ctx)
    report = _find_report(report_no)
    if report is None:
        raise ToolError("請提供報告編號，例如 R22F02-1A。")
    head = f"報告 {report.label()}"
    meta = [x for x in (report.brand, report.lab, report.issue_date and f"發出 {report.issue_date}",
                        report.valid_until and f"有效期至 {report.valid_until}") if x]
    if meta:
        head += "（" + "，".join(str(m) for m in meta) + "）"
    if not report.summary:
        return head + "\n這份報告未有摘要（可能仍在產生中）。可以用 search_reports 搜尋報告內容。"
    return f"{head}\n{report.summary}"


# ---------- 工具清單（tools/list） ----------

TOOLS = [
    {
        "name": "list_systems",
        "description": "列出可計價的防火板系統、耐火時間和要提供的資料。用戶問有甚麼系統時使用。"
                       " / List fire board systems that can be estimated.",
        "inputSchema": {"type": "object", "properties": {}},
        "handler": list_systems,
    },
    {
        "name": "estimate",
        "description": "計算防火板系統的材料用量。用戶問要甚麼材料、幾多料時使用。只填用戶提供了的參數；"
                       "答案中的數字照抄工具結果，不要自己計算、加總或估計。 / Calculate materials for a fire board system.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "system": {"type": "string",
                           "description": "系統名稱，可以直接填用戶的說法，例如 天花膜、氣喉、包天花、間牆、Promina 間牆、"
                                          "Ceiling Membrane System 2、Gas Pipe、Partition Promat-H。不確定時先用 list_systems"},
                "hours": {"type": "string", "description": "耐火時間（小時），照用戶所說填寫"},
                "span": {"type": "string",
                         "description": "只適用於 Ceiling Membrane（天花膜）：RHS 跨度，數字加單位（m 或 mm）。用戶沒有提供就不要填"},
                "wall_height": {"type": "string",
                                "description": "只適用於 Partition（間牆）：牆高，數字加單位（m 或 mm）。用戶沒有提供就不要填，"
                                               "不要用耐火時間的數字"},
                "area": {"type": "string",
                         "description": "用戶提供的總面積（m² 或平方呎）。用戶沒有提供就不要填，不要猜"},
                "brand": {"type": "string", "description": "品牌（可選）。用戶沒有提到就不要填"},
            },
            "required": ["system", "hours"],
        },
        "handler": estimate,
    },
    {
        "name": "search_reports",
        "description": "搜尋防火測試報告的原文。用戶問報告怎樣規定、測試條件、規格時使用。"
                       " / Search fire test report text.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "搜尋字眼，例如 RHS span 或 天花板厚"},
                "report_no": {"type": "string", "description": "只搜尋這份報告，例如 R22F02-1A（可選）"},
            },
            "required": ["query"],
        },
        "handler": search_reports,
    },
    {
        "name": "report_summary",
        "description": "取得一份測試報告的摘要。用戶要求總結某份報告時使用。 / Get the summary of a test report.",
        "inputSchema": {
            "type": "object",
            "properties": {"report_no": {"type": "string", "description": "報告編號，例如 R22F02-1A"}},
            "required": ["report_no"],
        },
        "handler": report_summary,
    },
]


def tool_list():
    """tools/list 回傳的內容（不包括 handler）。"""
    return [{k: v for k, v in t.items() if k != "handler"} for t in TOOLS]


def call_tool(ctx, name, arguments):
    tool = next((t for t in TOOLS if t["name"] == name), None)
    if tool is None:
        raise KeyError(name)
    props = tool["inputSchema"].get("properties", {})
    args = {k: v for k, v in (arguments or {}).items() if k in props and v is not None}
    missing = [k for k in tool["inputSchema"].get("required", []) if not str(args.get(k, "")).strip()]
    if missing:
        raise ToolError("缺少參數：" + "、".join(missing))
    return tool["handler"](ctx, **args)


def prices_allowed():
    return bool(getattr(settings, "FB_MCP_ALLOW_PRICES", False))

