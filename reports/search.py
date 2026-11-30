"""混合搜尋：關鍵字搜尋 + 向量（意思）搜尋，再合併排名。

- 關鍵字：適合找編號、型號、數字，例如「R23D34」「2 hours」「150mm」。
- 向量：適合用自己的說法問，例如「天花吊頂兩小時用甚麼板」也找到英文的報告內容。
  距離用 cosine（pgvector 的 <=> 運算符）。
- 合併：Reciprocal Rank Fusion（RRF）——每段的分數 = Σ 1 / (60 + 在該排名中的名次)。
  兩邊都排得前的段落會排最前；只用名次，不用比較兩種分數的大小。
- 連不到 Ollama 時，自動只用關鍵字搜尋，並顯示提示。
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
    qs = base_queryset(brand, report_id, include_expired, report_ids)

    keyword_ids = keyword_ranking(qs, result.terms)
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

    top = sorted(hits.items(), key=lambda kv: -kv[1]["score"])[:limit]
    chunks = ReportChunk.objects.select_related("report").in_bulk([cid for cid, _ in top])
    for cid, info in top:
        chunk = chunks.get(cid)
        if chunk is None:
            continue
        hit = Hit(chunk=chunk, **info)
        hit.snippet = make_snippet(chunk.text, result.terms)
        result.hits.append(hit)
    return result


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
