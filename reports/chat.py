"""AI 對話：可以追問、可以總結或比較整份報告、可以用一般知識補充（會清楚標明）。

每一輪：
1. 有上文時，先請 AI 把追問改寫成完整的搜尋句子（例如「那 4 小時呢？」→「4 小時天花板厚」）。
2. 找資料：
   - 問題提到報告編號，又要求「總結／比較」：用這些報告的摘要，再加上這些報告中最相關的原文；
   - 其他：混合搜尋（問題提到報告編號時，只在這些報告中找）。
3. 把上文、原文和問題交給 AI 作答（answer.generate）。
"""
import re
import time

from django.conf import settings
from django.urls import reverse

from estimator.i18n import tr

from . import answer as ai
from .embeddings import OllamaError
from .models import Report, ReportChat, ReportChatMessage
from .search import search

HISTORY_MESSAGES = 4         # 給 AI 看最近多少則訊息（上文）
HISTORY_CHARS = 500          # 每則上文最多多少字
SOURCE_CHARS = 7000          # 原文和摘要合共最多多少字（細模型一次可讀的長度有限）
MAX_SUMMARY_REPORTS = 3

WHOLE_REPORT_RE = re.compile(
    r"總結|总结|摘要|概括|簡介|简介|重點|重点|講甚麼|講什麼|讲什么|關於甚麼|關於什麼|內容是|"
    r"比較|比较|分別|分别|差別|差别|不同|異同|对比|對比|"
    r"summar|overview|outline|what is .{0,40} about|compare|comparison|difference|differ|versus|\bvs\b",
    re.I)

REWRITE_PROMPT = """Rewrite the user's last question as one standalone search query for a fire test report search
engine, using the earlier conversation to fill in what the question refers to. Keep report numbers, product names,
fire ratings and numbers. Use the same language as the last question. Output only the query, at most 25 words."""


def history_for(chat, before=None):
    """最近幾則訊息（不包括出錯的），給 AI 了解上文。"""
    qs = chat.messages.filter(error="")
    if before is not None:
        qs = qs.filter(id__lt=before.id)
    rows = list(qs.order_by("-id")[:HISTORY_MESSAGES])[::-1]
    return [{"role": m.role, "content": m.content[:HISTORY_CHARS]} for m in rows]


def rewrite_query(question, history):
    """把追問改寫成完整的搜尋句子。沒有上文、或 AI 出錯時，用原本的問題（加上上一條問題）。"""
    if not history:
        return question
    convo = "\n".join(f"{m['role']}: {m['content'][:300]}" for m in history)
    try:
        query = ai.chat([{"role": "system", "content": REWRITE_PROMPT},
                         {"role": "user", "content": f"Conversation:\n{convo}\n\nLast question: {question}"}],
                        timeout=15, temperature=0, max_tokens=80)
    except OllamaError:
        query = ""
    query = re.sub(r"^(?:query|search query|搜尋)\s*[:：]\s*", "", query.strip(), flags=re.I).strip().strip('"「」')
    query = query.splitlines()[0].strip() if query else ""
    if not query or len(query) > 250:
        last_user = next((m["content"] for m in reversed(history) if m["role"] == "user"), "")
        query = f"{last_user[:150]} {question}".strip()
    return query[:250]


def mentioned_reports(text):
    """問題提到的報告（按報告編號）。"""
    low = re.sub(r"\s+", "", text.lower())
    found = []
    for r in Report.objects.filter(active=True, status=Report.READY).exclude(report_no=""):
        no = re.sub(r"\s+", "", r.report_no.lower())
        if len(no) >= 4 and no in low:
            found.append(r)
    return found


def _fit(sources):
    """原文太多時刪去排得後的，令總長度不超過 SOURCE_CHARS。"""
    kept, size = [], 0
    for s in sources:
        if kept and size + len(s.text) > SOURCE_CHARS:
            continue
        kept.append(s)
        size += len(s.text)
    for i, s in enumerate(kept, start=1):
        s.number = i
    return kept


def gather_sources(question, query, filters):
    """回傳 (sources, mode, 搜尋提示)。"""
    reports = mentioned_reports(f"{question} {query}")
    if filters.get("report") and not reports:
        reports = list(Report.objects.filter(pk=filters["report"], active=True, status=Report.READY))
    ids = [r.pk for r in reports] or None
    sources, mode = [], ReportChatMessage.SEARCH
    if reports and WHOLE_REPORT_RE.search(question):
        mode = ReportChatMessage.SUMMARY
        for r in reports[:MAX_SUMMARY_REPORTS]:
            if r.summary:
                sources.append(ai.Source.from_summary(0, r))
    result = search(query, brand=filters.get("brand", ""), report_ids=ids,
                    report_id=None if ids else filters.get("report"),
                    include_expired=filters.get("expired", False))
    for hit in result.hits[:settings.FB_ANSWER_SOURCES]:
        sources.append(ai.Source.from_chunk(0, hit.chunk))
    sources = _fit(sources)
    note = ""
    if mode == ReportChatMessage.SUMMARY and not any(s.kind == "summary" for s in sources):
        note = "這份報告的摘要還在產生中，AI 只用了部分原文作答，總結可能不完整。"
    return sources, mode, result.warning or note


def run_turn(chat, question, filters, allow_general=True):
    """處理一輪對話：記錄問題，找資料，請 AI 作答，記錄答案。回傳 AI 的訊息。"""
    user_msg = ReportChatMessage.objects.create(chat=chat, role=ReportChatMessage.USER, content=question)
    history = history_for(chat, before=user_msg)
    started = time.monotonic()
    query = rewrite_query(question, history)
    sources, mode, note = gather_sources(question, query, filters)
    answer = ai.generate(question, sources, history=history, allow_general=allow_general)
    warnings = [tr(w) for w in answer.warnings] + ([tr(note)] if note else [])
    msg = ReportChatMessage.objects.create(
        chat=chat, role=ReportChatMessage.ASSISTANT,
        content=answer.text or "", search_query=query, mode=mode,
        sources=[s.as_json() for s in answer.sources], cited=answer.cited,
        general=answer.general, not_found=answer.not_found,
        warnings="\n".join(warnings), error=answer.error,
        model=answer.model, seconds=round(time.monotonic() - started, 1),
    )
    chat.save(update_fields=["updated_at"])
    return msg


def source_links(message):
    links = {}
    for s in message.sources or []:
        base = reverse("report_pdf", args=[s["report"]])
        if s.get("page"):
            links[s["n"]] = (f"{base}?page={s['page']}#page={s['page']}", f"{s.get('label', '')} p.{s['page']}")
        else:
            links[s["n"]] = (base, f"{s.get('label', '')} ({tr('報告摘要')})")
    return links


def message_html(message):
    return ai.render_text_html(message.content, source_links(message))


def new_chat(user, question):
    title = re.sub(r"\s+", " ", question).strip()[:60] or tr("新對話")
    return ReportChat.objects.create(user=user, title=title)
