"""混合搜尋：關鍵字搜尋 + 向量（意思）搜尋，再合併排名。

- 關鍵字：適合找編號、型號、數字，例如「R23D34」「2 hours」「150mm」。
- 向量：適合用自己的說法問，例如「天花吊頂兩小時用甚麼板」也找到英文的報告內容。
  距離用 cosine（pgvector 的 <=> 運算符）。
- 合併：Reciprocal Rank Fusion（RRF）——每段的分數 = Σ 1 / (60 + 在該排名中的名次)。
  兩邊都排得前的段落會排最前；只用名次，不用比較兩種分數的大小。
- 連不到 Ollama 時，自動只用關鍵字搜尋，並顯示提示。
- 問題寫了報告編號（例如「R22F02-2A 最高幾高？」）：先只在那份報告搜尋。排名合併兩種問法：
  拿走編號的（否則印有編號的封面、目錄會排最前，真正有答案的頁被擠出去），以及原句的
  （問發出日期這類題目，答案正正在封面）。問日期、有效期、測試機構這類「報告本身」的資料時，
  封面一定放在最前。結果不夠才用其他報告補上。
"""
import re
from dataclasses import dataclass, field

from django.conf import settings
from django.db import connection
from django.db.models import Q
from django.utils.html import escape
from django.utils.safestring import mark_safe

from .embeddings import EmbeddingError, embed_query
from .models import Report, ReportChunk

RRF_K = 60
CANDIDATES = 50        # 每種搜尋各取最前多少段來合併
MAX_TERMS = 12
STOPWORDS = {
    "the", "and", "for", "with", "what", "which", "how", "are", "is", "of", "to", "in", "on",
    "a", "an", "or", "by", "be", "can", "do", "does",
    "甚麼", "什麼", "怎樣", "如何", "是否", "可以", "請問", "有沒", "沒有", "哪個", "哪些", "多少",
}
CJK = r"㐀-䶿一-鿿豈-﫿"


@dataclass
class Hit:
    chunk: ReportChunk
    score: float = 0.0
    keyword_rank: int | None = None
    vector_rank: int | None = None
    similarity: float | None = None
    snippet: str = ""

    @property
    def report(self):
        return self.chunk.report

    @property
    def page_no(self):
        return self.chunk.page_no


@dataclass
class SearchResult:
    hits: list = field(default_factory=list)
    terms: list = field(default_factory=list)
    used_vector: bool = False
    warning: str = ""
    scope: list = field(default_factory=list)     # 問題提到、先只搜尋的報告編號


MIN_REPORT_NO = 5      # 太短的編號（例如 "2-A"）容易和問題中的數字誤配

# 問「報告本身」的資料：答案幾乎一定在封面（第 1 頁）
REPORT_META_RE = re.compile(
    r"日期|發出|簽發|覆核|審核|有效|到期|過期|測試機構|實驗室|申請人|贊助|編號|"
    r"\b(?:date|issued?|review(?:ed)?|valid(?:ity)?|expir\w*|laborator\w*|lab|sponsor|applicant)\b", re.I)


def _no_pattern(report_no):
    """完整配對：前後不可以緊貼英文字母或數字（R22F02-2A 不會配對到 R22F02-2AB）。"""
    return re.compile(rf"(?<![A-Za-z0-9]){re.escape(report_no.strip())}(?![A-Za-z0-9])", re.I)


def reports_mentioned(query):
    """問題提到的報告：[(Report id, 報告編號), ...]（只計使用中、已處理的報告）。"""
    found = []
    rows = (Report.objects.filter(active=True, status=Report.READY).exclude(report_no="")
            .values_list("id", "report_no"))
    for rid, report_no in rows:
        if len(report_no.strip()) >= MIN_REPORT_NO and _no_pattern(report_no).search(query):
            found.append((rid, report_no.strip()))
    return found


def without_report_nos(query, numbers):
    """排名用的問題：拿走報告編號（只剩編號就保留原句）。"""
    out = query
    for no in numbers:
        out = _no_pattern(no).sub(" ", out)
    out = re.sub(r"\s+", " ", out).strip(" ，,、的")
    return out if query_terms(out) else query


def query_terms(query):
    """關鍵字：英文／數字詞語（例如 R23D34-1A、150mm），中文每兩個字一組（「防火」「火板」）。"""
    query = query.strip()
    terms = []
    for token in re.findall(r"[A-Za-z0-9][A-Za-z0-9.\-/]*", query):
        token = token.strip(".-/")
        if token and token.lower() not in STOPWORDS and (len(token) >= 2 or token.isdigit()):
            terms.append(token)
    for run in re.findall(f"[{CJK}]+", query):
        if len(run) == 1:
            grams = [run]
        else:
            grams = [run[i:i + 2] for i in range(len(run) - 1)]
        terms.extend(g for g in grams if g not in STOPWORDS)
    seen, out = set(), []
    for t in terms:
        key = t.lower()
        if key not in seen:
            seen.add(key)
            out.append(t)
    return out[:MAX_TERMS]


def base_queryset(brand="", report_id=None, include_expired=False, report_ids=None):
    from django.utils import timezone

    qs = ReportChunk.objects.filter(report__active=True, report__status=Report.READY)
    if brand:
        qs = qs.filter(report__brand__iexact=brand)
    if report_id:
        qs = qs.filter(report_id=report_id)
    if report_ids:
        qs = qs.filter(report_id__in=report_ids)
    if not include_expired:
        qs = qs.filter(Q(report__valid_until__isnull=True) |
                       Q(report__valid_until__gte=timezone.localdate()))
    return qs


def keyword_ranking(qs, terms, limit=CANDIDATES):
    """有最多關鍵字的段落排最前（同分時，報告編號／標題有關鍵字的先）。回傳 chunk id 列表。"""
    if not terms:
        return []
    any_term = Q()
    for t in terms:
        any_term |= Q(text__icontains=t) | Q(report__title__icontains=t) | Q(report__report_no__icontains=t)
    rows = list(qs.filter(any_term).values_list("id", "text", "report__title", "report__report_no")[:2000])
    scored = []
    for cid, text, title, report_no in rows:
        low = text.lower()
        head = f"{title} {report_no}".lower()
        matched = sum(1 for t in terms if t.lower() in low)
        in_head = sum(1 for t in terms if t.lower() in head)
        occurrences = sum(low.count(t.lower()) for t in terms)
        scored.append(((matched + in_head * 0.5, occurrences), cid))
    scored.sort(key=lambda x: (-x[0][0], -x[0][1], x[1]))
    return [cid for _, cid in scored[:limit]]


def vector_ranking(qs, query, limit=CANDIDATES):
    """回傳 [(chunk id, 相似度), ...]，最相似的先。只適用於 PostgreSQL（pgvector）。"""
    from pgvector.django import CosineDistance

    vector = embed_query(query)
    rows = (qs.filter(embedding__isnull=False)
            .annotate(distance=CosineDistance("embedding", vector))
            .order_by("distance")
            .values_list("id", "distance")[:limit])
    return [(cid, 1 - float(dist)) for cid, dist in rows]


def search(query, *, brand="", report_id=None, include_expired=False, limit=20, use_vector=True,
           report_ids=None):
    result = SearchResult(terms=query_terms(query))
    query = query.strip()
    if not query:
        return result

    mentioned = reports_mentioned(query)
    if not mentioned:
        top = _rank(query, base_queryset(brand, report_id, include_expired, report_ids), limit, use_vector, result)
    else:
        result.scope = sorted({no for _, no in mentioned})
        ranked_query = without_report_nos(query, result.scope)
        ids = report_ids or ([] if report_id else [rid for rid, _ in mentioned])
        scoped = base_queryset(brand, report_id, include_expired, ids or None)
        # 同一份報告內用兩種問法各排一次名，再用 RRF 合併：
        #   拿走編號：問「內容」的題目（例如最高牆高）→ 內容頁排前
        #   原句：    問「報告本身」的題目（例如發出／覆核日期）→ 封面、頁首排前
        top = _rank(ranked_query, scoped, limit, use_vector, result)
        if ranked_query != query:
            top = _merge(top, _rank(query, scoped, limit, use_vector, result), limit)
        if REPORT_META_RE.search(ranked_query):
            top = _pin_covers(top, [rid for rid, _ in mentioned if not ids or rid in ids], limit)
        # 不夠的話，用其他報告補上（排在後面；只在沒有指定報告時）
        fallbacks = []
        if not report_id and not report_ids:
            fallbacks.append(base_queryset(brand, None, include_expired, None))
        for qs in fallbacks:
            if len(top) >= limit:
                break
            have = {cid for cid, _ in top}
            more = _rank(query, qs, limit, use_vector, result)
            top += [(cid, info) for cid, info in more if cid not in have][:limit - len(top)]

    chunks = ReportChunk.objects.select_related("report").in_bulk([cid for cid, _ in top])
    for cid, info in top:
        chunk = chunks.get(cid)
        if chunk is None:
            continue
        hit = Hit(chunk=chunk, **info)
        hit.snippet = make_snippet(chunk.text, result.terms)
        result.hits.append(hit)
    return result


def _pin_covers(top, report_ids, limit):
    """問發出日期、有效期這類資料時，把報告第 1 頁的第一段放在最前（已在結果中的也移到最前）。"""
    covers = list(ReportChunk.objects.filter(report_id__in=report_ids, page_no=1)
                  .order_by("report_id", "chunk_no").values_list("report_id", "id"))
    first = {}
    for rid, cid in covers:
        first.setdefault(rid, cid)
    pinned = [cid for cid in first.values()]
    info = dict(top)
    head = [(cid, info.get(cid, {"score": 0.0})) for cid in pinned]
    rest = [(cid, i) for cid, i in top if cid not in pinned]
    return (head + rest)[:limit]


def _merge(first, second, limit):
    """兩個排名合併：同一段的分數相加（兩者都是 RRF 分數），名次資料用第一個排名的。"""
    merged = {cid: dict(info) for cid, info in first}
    for cid, info in second:
        if cid in merged:
            merged[cid]["score"] += info["score"]
        else:
            merged[cid] = dict(info)
    return sorted(merged.items(), key=lambda kv: -kv[1]["score"])[:limit]


def _rank(query, qs, limit, use_vector, result):
    """關鍵字 + 向量排名，用 RRF 合併。回傳 [(chunk id, 排名資料), ...]，最相關的先。"""
    keyword_ids = keyword_ranking(qs, query_terms(query))
    vector_rows = []
    if use_vector and settings.FB_OLLAMA_URL and connection.vendor == "postgresql":
        try:
            vector_rows = vector_ranking(qs, query)
            result.used_vector = True
        except EmbeddingError:
            result.warning = "暫時未能使用意思搜尋（Ollama 太忙或連接不到），以下只是關鍵字搜尋的結果。"

    hits = {}
    for rank, cid in enumerate(keyword_ids, start=1):
        hits.setdefault(cid, {"score": 0.0})
        hits[cid]["score"] += 1 / (RRF_K + rank)
        hits[cid]["keyword_rank"] = rank
    for rank, (cid, sim) in enumerate(vector_rows, start=1):
        hits.setdefault(cid, {"score": 0.0})
        hits[cid]["score"] += 1 / (RRF_K + rank)
        hits[cid]["vector_rank"] = rank
        hits[cid]["similarity"] = sim
    return sorted(hits.items(), key=lambda kv: -kv[1]["score"])[:limit]


def make_snippet(text, terms, width=320):
    """取出有關鍵字的一小段（約 width 字），關鍵字用 <mark> 標示。先轉義 HTML，所以 PDF 內容不會變成網頁程式碼。"""
    low = text.lower()
    positions = [low.find(t.lower()) for t in terms if t and low.find(t.lower()) >= 0]
    if positions and len(text) > width:
        start = max(0, min(positions) - width // 3)
    else:
        start = 0
    end = min(len(text), start + width)
    piece = text[start:end]
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(text) else ""
    return highlight(prefix + piece + suffix, terms)


def highlight(text, terms):
    """關鍵字加上 <mark>。先按關鍵字切開原文，每部分各自轉義，PDF 內容不會變成網頁程式碼。"""
    text = text.replace("\n", " ")
    words = sorted({t for t in terms if t}, key=len, reverse=True)
    if not words:
        return mark_safe(escape(text))
    pattern = re.compile("(" + "|".join(re.escape(w) for w in words) + ")", re.IGNORECASE)
    parts = pattern.split(text)
    out = []
    for i, part in enumerate(parts):
        # split 有括號分組：單數位置是關鍵字本身
        out.append(f"<mark>{escape(part)}</mark>" if i % 2 else escape(part))
    return mark_safe("".join(out))
