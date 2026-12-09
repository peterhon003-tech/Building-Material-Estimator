"""微調（QLoRA）用的訓練資料：由報告原文半自動產生，人手核對後才用。

每條訓練資料和網站真正使用時一模一樣：
    system：reports/answer.py 的規則
    user  ：搜尋找到的原文 [1] [2] … + 問題
    assistant：理想答案（人手核對）
所以模型學的是「怎樣讀 Fireboard 給它的原文、照規則回答」，不是記住報告內容。

兩種資料：
- answer   ：從一段原文，請本地模型擬一條「這段原文能回答」的問題，再用真正的搜尋和規則擬答案草稿
- not_found：報告沒有的資料（價錢、保養期、其他品牌……），理想答案 = 「報告中找不到相關資料。」

評估題目用過的報告頁數一律排除，避免「考試前看了答案」令評估分數失真。
"""
import json
import random
from difflib import SequenceMatcher
import re
from contextlib import contextmanager
from dataclasses import dataclass, field
from types import SimpleNamespace

from django.conf import settings

from reports import answer as ai
from reports.models import Report, ReportChunk
from reports.search import search

from . import questions as eval_questions
from . import scoring
from .reports_eval import report_matches

QUESTION_PROMPT = {
    "zh": ("你協助製作訓練資料。下面是一段防火測試報告的原文。請寫一條香港防火工程估價員在計價或選系統時會問、"
           "而這段原文能夠直接回答的問題。答案必須是原文中的具體技術資料：尺寸、厚度、跨度、高度、間距、密度、"
           "物料、螺絲或鋼材規格、耐火時間、測試結果。不要問法律聲明、商標、報告有效期、圖片標題或報告編號本身。"
           "{report_hint}用繁體中文（香港），一句，不超過 40 字，以問號結尾。只輸出問題本身，不要寫答案。"
           "如果原文沒有這類技術資料，只輸出 SKIP。"),
    "en": ("You help build training data. Below is a passage from a fire test report. Write ONE question that a "
           "fire-protection estimator in Hong Kong would ask when pricing or choosing a system, and that this "
           "passage answers directly with specific technical data: a size, thickness, span, height, spacing, "
           "density, material, screw or steel specification, fire rating or test result. Do not ask about legal "
           "notices, logos, report validity, figure captions or the report number itself. {report_hint}Write it in "
           "English, one sentence, at most 25 words, ending with a question mark. Output only the question, not the "
           "answer. If the passage has no such technical data, output only SKIP."),
}
# 這次只寫草稿用（訓練資料仍然用網站原本的規則）：令草稿簡短，核對時少改
DRAFT_BRIEF = {
    "zh": "\n9. 用一至兩句簡短回答，只答問題本身，不加背景、推測或其他報告的資料。",
    "en": "\n9. Answer in one or two short sentences. Answer only the question; no background, guesses or other reports.",
}
REPORT_HINT = {
    "zh": "問題要提到報告編號 {no}。",
    "en": "Mention the report number {no} in the question. ",
}

# 報告沒有的資料：教模型老實說「找不到」。{s} = 系統名稱
NOT_FOUND_TOPICS = [
    ("{s}每平方米幾多錢？", "How much does {s} cost per square metre?"),
    ("{s}的保養期有多長？", "What is the warranty period of {s}?"),
    ("{s}的交貨期要幾耐？", "How long is the delivery time for {s}?"),
    ("{s}的安裝人工費是多少？", "What is the installation labour cost of {s}?"),
    ("{s}可以配合哪一款防火門？", "Which fire door can be used with {s}?"),
    ("{s}可以改用 Knauf 的板嗎？", "Can Knauf boards be used for {s}?"),
    ("{s}的防水等級是多少？", "What is the waterproof rating of {s}?"),
    ("{s}有甚麼顏色可以選？", "What colours are available for {s}?"),
    ("{s}的供應商電話是多少？", "What is the supplier phone number for {s}?"),
    ("{s}的運輸費怎樣計？", "How is the transport cost for {s} charged?"),
    ("{s}的碳排放是多少？", "What is the carbon footprint of {s}?"),
    ("{s}的隔音值（STC）是多少？", "What is the sound insulation (STC) rating of {s}?"),
]
NOT_FOUND_SUBJECTS = [
    ("天花膜系統", "the ceiling membrane system"), ("Promat-H 間牆", "the Promat-H partition"),
    ("Promina 間牆", "the Promina partition"), ("機電包覆系統", "the E&M enclosure system"),
]

MIN_CHUNK_CHARS = 200


@dataclass
class Item:
    id: str
    kind: str                       # answer / not_found
    lang: str
    question: str
    report_no: str = ""
    page: int | None = None
    source_found: bool | None = None   # 擬問題用的那段原文，搜尋時有沒有交給 AI
    sources: str = ""
    draft: str = ""
    messages: list = field(default_factory=list)
    source_meta: list = field(default_factory=list)   # 交給模型的每段原文：報告和頁數（檢查洩漏用）
    removed: int = 0                  # 剔除了多少段評估答案頁
    note: str = ""


@contextmanager
def chat_settings(model="", url="", think="", timeout=0):
    """暫時改用另一個模型／Ollama／思考設定（只在這次匯出生效）。"""
    saved = (settings.FB_CHAT_MODEL, settings.FB_CHAT_OLLAMA_URL, settings.FB_CHAT_THINK, settings.FB_CHAT_TIMEOUT)
    if model:
        settings.FB_CHAT_MODEL = model
    if url:
        settings.FB_CHAT_OLLAMA_URL = url
    if think:
        settings.FB_CHAT_THINK = {"on": "1", "off": "0", "default": ""}.get(think, think)
    if timeout:
        settings.FB_CHAT_TIMEOUT = timeout
    try:
        yield
    finally:
        (settings.FB_CHAT_MODEL, settings.FB_CHAT_OLLAMA_URL, settings.FB_CHAT_THINK,
         settings.FB_CHAT_TIMEOUT) = saved


def eval_pages():
    """評估題目的答案所在的 (報告關鍵字, 頁數集合)：這些頁不會用來擬訓練題目。
    沒有寫頁數的題目（例如總結整份報告）不排除整份報告，否則可用的原文太少。"""
    rows = eval_questions.load("reports")
    out = []
    for r in rows:
        keys = scoring.split_list(r["report"], "|")
        pages = set(scoring.split_list(r["pages"], "|"))
        if keys and pages:
            out.append((keys, pages))
    return out, [scoring.norm(r["question"]) for r in rows]


def rows_without_pages():
    """搜尋題目寫了報告卻沒有寫頁數：答案頁不會被排除，可能洩漏到訓練資料。
    總結類題目（chat）和「找不到」題目不用頁數。"""
    return [r["id"] for r in eval_questions.load("reports")
            if (r["mode"] or "search").lower() == "search" and r["report"] and not r["pages"]
            and not scoring.flag(r["expect_not_found"])]


def excluded(chunk, pages):
    return any(report_matches(chunk.report, keys) and str(chunk.page_no) in page_set for keys, page_set in pages)


# 技術數據：數字 + 單位（mm、m、kg/m³、N/mm²、分鐘、小時、°C……）
MEASURE_RE = re.compile(r"\d+(?:\.\d+)?\s*(?:mm|m\b|m2|m²|m3|m³|kg|N/mm|minutes?|mins?|hours?|hrs?|°C|分鐘|小時|米|毫米)",
                        re.I)
BOILERPLATE_RE = re.compile(r"logo|trademark|reproduc|withdraw|liabilit|confidential|copyright|prior written|"
                            r"advertis|signature|signed by|approved by", re.I)
MIN_MEASURES = 2


def usable(chunk):
    """只用有技術數據的段落：夠長、不是 OCR 亂碼、至少有兩個「數字 + 單位」、不是法律聲明。"""
    text = chunk.text.strip()
    if len(text) < MIN_CHUNK_CHARS:
        return False
    letters = len(re.findall(r"[A-Za-z㐀-鿿]", text))
    if letters / max(len(text), 1) <= 0.5:              # OCR 亂碼太多的段落不用
        return False
    if len(MEASURE_RE.findall(text)) < MIN_MEASURES:   # 沒有數字資料（例如目錄、聲明、圖片標題）
        return False
    return len(BOILERPLATE_RE.findall(text)) < 2       # 法律聲明、商標用法等


def candidate_chunks(seed=1):
    pages, _ = eval_pages()
    qs = (ReportChunk.objects.select_related("report")
          .filter(report__active=True, report__status=Report.READY).order_by("id"))
    chunks = [c for c in qs if usable(c) and not excluded(c, pages)]
    random.Random(seed).shuffle(chunks)
    # 各報告輪流取，令題目分佈在不同報告
    by_report = {}
    for c in chunks:
        by_report.setdefault(c.report_id, []).append(c)
    ordered = []
    while any(by_report.values()):
        for rid in list(by_report):
            if by_report[rid]:
                ordered.append(by_report[rid].pop())
    return ordered


# 模型沒有擬問題、而是在解釋或寫答案（例如「這段文字沒有提供……」「答案是：……」）
BAD_QUESTION_RE = re.compile(r"SKIP|這段|此段|原文|沒有提供|未提供|無法|不能提出|答案|若需|請提供|passage|"
                             r"cannot|no specific|answer is|does not (?:contain|provide)", re.I)


def clean_question(text, lang):
    text = (text or "").strip().splitlines()[0] if (text or "").strip() else ""
    text = re.sub(r"^(?:問題|question|q)\s*[:：]\s*", "", text, flags=re.I).strip().strip('"「」*')
    if lang == "zh":
        text = ai.to_traditional(text)
    if BAD_QUESTION_RE.search(text) or not re.search(r"[?？]$", text):
        return ""                                       # 不合格：丟棄
    return text


def make_question(chunk, lang, with_report_no):
    hint = REPORT_HINT[lang].format(no=chunk.report.report_no) if (with_report_no and chunk.report.report_no) else ""
    prompt = QUESTION_PROMPT[lang].format(report_hint=hint)
    raw = ai.chat([{"role": "system", "content": prompt},
                   {"role": "user", "content": chunk.text[:2500]}], temperature=0.7, max_tokens=120)
    return clean_question(raw, lang)


def sources_for(question, pages=()):
    """和網站一樣搜尋，但剔除評估題目的答案頁（避免模型在訓練時「見過」評估答案），再重新編號。
    回傳 (sources, 剔除了多少段)。"""
    result = search(question)
    kept = [h.chunk for h in result.hits if not excluded(h.chunk, pages)]
    removed = len([h for h in result.hits[:settings.FB_ANSWER_SOURCES] if excluded(h.chunk, pages)])
    sources = [ai.Source.from_chunk(i, c) for i, c in enumerate(kept[:settings.FB_ANSWER_SOURCES], start=1)]
    return sources, removed


def source_meta(sources):
    return [{"report_no": s.report.report_no, "title": s.report.title, "original_name": s.report.original_name,
             "page": s.page_no} for s in sources]


def describe(sources):
    return " | ".join(f"[{s.number}] {s.report.report_no or s.report.title} p.{s.page_no}" for s in sources)


def draft_answer(item, sources):
    """請本地模型擬答案草稿；回傳 (草稿, 訓練用的 messages, 問題)。
    擬草稿時在規則後面加一句「一至兩句簡短回答」，令草稿接近理想答案；
    但存入訓練資料的仍然是網站原本的規則（模型將來實際收到的內容）。"""
    messages = ai.build_messages(item.question, sources, item.lang)
    if not sources:
        return ai.NOT_FOUND[item.lang], messages, ""
    draft_messages = [dict(m) for m in messages]
    draft_messages[0]["content"] += DRAFT_BRIEF[item.lang]
    try:
        raw = ai.chat(draft_messages)
    except ai.OllamaError as e:
        return "", messages, str(e)
    out = ai.Answer(text=ai.tidy(raw, item.lang), sources=list(sources))
    out.not_found = ai.is_not_found(out.text)
    ai.check_citations(out)
    return out.text, messages, "；".join(out.warnings)


def too_similar(question, seen, threshold=0.8):
    """和已擬好的問題太相似（例如同一段原文擬了兩次差不多的問題）。"""
    q = scoring.norm(question)
    return any(SequenceMatcher(None, q, s).ratio() >= threshold for s in seen)


def answer_item(n, chunk, lang, with_report_no, eval_norms, pages=(), seen=None):
    item = Item(id=f"T{n:04d}", kind="answer", lang=lang, question="", report_no=chunk.report.report_no,
                page=chunk.page_no)
    item.question = make_question(chunk, lang, with_report_no)
    if not item.question or len(item.question) > 200:
        return None
    if any(q and (q in scoring.norm(item.question) or scoring.norm(item.question) in q) for q in eval_norms):
        return None                                     # 太像評估題目
    if seen is not None:
        if too_similar(item.question, seen):
            return None                                 # 和已擬好的問題太相似
        seen.append(scoring.norm(item.question))
    sources, item.removed = sources_for(item.question, pages)
    item.source_meta = source_meta(sources)
    item.source_found = any(s.chunk_id == chunk.pk for s in sources)
    if not item.source_found:
        item.note = "擬題用的原文段落沒有被搜尋找到：請特別核對答案是否正確"
    item.sources = describe(sources)
    item.draft, item.messages, problem = draft_answer(item, sources)
    if item.removed:
        item.note = "；".join(x for x in (item.note, f"已剔除 {item.removed} 段評估答案頁") if x)
    if problem:
        item.note = "；".join(x for x in (item.note, problem) if x)
    return item


def not_found_items(start, count, seed, eval_norms, pages=()):
    rnd = random.Random(seed + 7)
    combos = [(t, s) for t in NOT_FOUND_TOPICS for s in NOT_FOUND_SUBJECTS]
    rnd.shuffle(combos)
    items = []
    for (topic_zh, topic_en), (subj_zh, subj_en) in combos:
        if len(items) >= count:
            break
        lang = "en" if rnd.random() < 0.2 else "zh"
        question = topic_zh.format(s=subj_zh) if lang == "zh" else topic_en.format(s=subj_en)
        if any(q and (q in scoring.norm(question) or scoring.norm(question) in q) for q in eval_norms):
            continue
        sources, removed = sources_for(question, pages)
        item = Item(id=f"T{start + len(items):04d}", kind="not_found", lang=lang, question=question,
                    sources=describe(sources), draft=ai.NOT_FOUND[lang], removed=removed,
                    messages=ai.build_messages(question, sources, lang), source_meta=source_meta(sources),
                    note="報告應該沒有這資料：如果原文其實有答案，請改寫答案或刪去這題")
        items.append(item)
    return items


REVIEW_HEADER = ["id", "kind", "lang", "approved", "question", "final_answer", "draft_answer", "report_no", "page",
                 "source_found", "sources", "note"]


def review_row(item):
    yn = {True: "Y", False: "N", None: ""}
    return [item.id, item.kind, item.lang, "", item.question, "", item.draft, item.report_no, item.page or "",
            yn[item.source_found], item.sources, item.note]


def context_line(item):
    return json.dumps({"id": item.id, "kind": item.kind, "lang": item.lang, "question": item.question,
                       "messages": item.messages, "sources": item.source_meta}, ensure_ascii=False)


SOURCE_HEAD_RE = re.compile(r"^\[\d+\] Report (.+?), (?:page (\d+)|summary)", re.M)


def context_sources(ctx):
    """一條訓練資料交給模型的原文（報告、頁數）。舊檔案沒有 sources 欄，就從原文的標題讀出來。"""
    if ctx.get("sources") is not None:
        return ctx["sources"]
    user = next((m["content"] for m in ctx.get("messages", []) if m.get("role") == "user"), "")
    return [{"report_no": m.group(1), "title": "", "original_name": "", "page": int(m.group(2)) if m.group(2) else None}
            for m in SOURCE_HEAD_RE.finditer(user)]


def find_leaks(contexts, pages):
    """哪些訓練資料的原文包括評估題目的答案頁：[(id, 報告, 頁數), …]"""
    leaks = []
    for ctx in contexts:
        for s in context_sources(ctx):
            fake = SimpleNamespace(report_no=s.get("report_no") or "", title=s.get("title") or "",
                                   original_name=s.get("original_name") or "", page_no=s.get("page"))
            if fake.page_no is not None and any(report_matches(fake, keys) and str(fake.page_no) in page_set
                                                 for keys, page_set in pages):
                leaks.append((ctx["id"], fake.report_no or fake.title, fake.page_no))
    return leaks


# ---------- 核對後 → 訓練檔 ----------

class BuildError(ValueError):
    pass


def approved(value):
    return str(value or "").strip().lower() in ("y", "yes", "1", "ok", "✓", "是", "true")


def build(review_rows, contexts, val_ratio=0.1, seed=1):
    """回傳 (train, val, 略過的原因清單)。每條 = {"messages": [system, user, assistant]}。"""
    by_id = {c["id"]: c for c in contexts}
    examples, skipped = [], []
    for row in review_rows:
        if not approved(row.get("approved")):
            continue
        rid = (row.get("id") or "").strip()
        ctx = by_id.get(rid)
        if ctx is None:
            skipped.append(f"{rid}：找不到原文資料（context 檔案）")
            continue
        answer = (row.get("final_answer") or "").strip() or (row.get("draft_answer") or "").strip()
        if not answer:
            skipped.append(f"{rid}：沒有答案")
            continue
        question = (row.get("question") or "").strip()
        messages = [dict(m) for m in ctx["messages"]]
        if question and question != ctx["question"]:
            # 核對時改了問題：把 user 訊息最後的問題換成新問題（原文不變）
            messages[-1]["content"] = re.sub(r"Question: .*\Z", f"Question: {question}", messages[-1]["content"],
                                             flags=re.S)
        messages.append({"role": "assistant", "content": answer})
        examples.append({"id": rid, "kind": ctx["kind"], "messages": messages})
    if not examples:
        raise BuildError("沒有已核對的資料：請在 approved 欄填 Y。")
    random.Random(seed).shuffle(examples)
    n_val = max(1, round(len(examples) * val_ratio)) if len(examples) >= 10 else 0
    return examples[n_val:], examples[:n_val], skipped
