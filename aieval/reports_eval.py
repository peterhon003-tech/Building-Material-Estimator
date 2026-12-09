"""評估「測試報告 AI」：搜尋找不找到正確報告和頁數、AI 回答有沒有關鍵資料、引用對不對、找不到時有沒有老實說。

每題的流程和網站一樣：
- mode=search（搜尋頁）：混合搜尋 → 最相關的幾段交給 AI → 答案（只可以用原文）
- mode=chat（AI 對話頁）：同對話頁的找資料方法（問總結／比較時加上報告摘要）→ 答案（可以用一般知識，但要標明）
"""
import time
from dataclasses import dataclass, field

from django.conf import settings

from reports import answer as ai
from reports.chat import gather_sources
from reports.search import search

from . import scoring


@dataclass
class ReportResult:
    id: str
    mode: str
    question: str
    retrieval_ok: bool | None = None      # 給 AI 的原文中有沒有正確報告（和頁數）；None = 這題不用檢查
    rank: int | None = None               # 正確原文排第幾
    cite_ok: bool | None = None           # 答案有沒有引用正確報告
    facts_found: int = 0
    facts_total: int = 0
    missing: list = field(default_factory=list)
    forbidden: list = field(default_factory=list)
    not_found: bool = False
    not_found_ok: bool = True
    expect_not_found: bool = False
    general: bool = False
    warnings: list = field(default_factory=list)
    error: str = ""
    seconds: float = 0.0
    answer: str = ""
    sources: str = ""
    answered: bool = True                 # --no-answer 時只評估搜尋
    group: str = ""                       # 題目檔的 group 欄（A / B / C），用來分組計分

    @property
    def facts_ok(self):
        return self.facts_found == self.facts_total

    @property
    def passed(self):
        if self.error:
            return False
        if not self.answered:
            return self.retrieval_ok is not False
        if self.expect_not_found:
            return self.not_found_ok and not self.forbidden
        return (self.retrieval_ok is not False and self.cite_ok is not False and self.facts_ok
                and not self.forbidden and self.not_found_ok)

    def problems(self):
        out = []
        if self.error:
            out.append(f"錯誤：{self.error}")
        if self.retrieval_ok is False:
            out.append("搜尋找不到正確報告／頁數")
        if self.answered:
            if self.cite_ok is False:
                out.append("沒有引用正確報告")
            if self.missing:
                out.append("缺少：" + "、".join(self.missing))
            if self.forbidden:
                out.append("出現不應有的內容：" + "、".join(self.forbidden))
            if not self.not_found_ok:
                out.append("應該答「找不到」" if self.expect_not_found else "錯誤地答「找不到」")
        return out


def report_matches(report, keys):
    """keys：報告編號或檔名中的字（例如 R22F02-2A、Enclosure），出現其中一個就算是這份報告。"""
    names = scoring.norm(f"{report.report_no} {report.title} {report.original_name}")
    return any(scoring.norm(k) and scoring.norm(k) in names for k in keys)


def source_matches(source, keys, pages):
    if not report_matches(source.report, keys):
        return False
    if not pages or source.page_no is None:          # 摘要沒有頁數：報告對就算對
        return True
    return str(source.page_no) in pages


def describe_sources(sources):
    return " | ".join(f"[{s.number}] {s.report.report_no or s.report.title}"
                      + (f" p.{s.page_no}" if s.page_no else " 摘要") for s in sources)


def find_sources(row):
    question = row["question"]
    if (row["mode"] or "search").lower() == "chat":
        sources, _mode, note = gather_sources(question, question, {})
        return sources, note
    result = search(question)
    sources = [ai.Source.from_chunk(i, h.chunk)
               for i, h in enumerate(result.hits[:settings.FB_ANSWER_SOURCES], start=1)]
    return sources, result.warning


CLOSED_BOOK_PROMPT = {
    "zh": "你是防火工程的助手。只憑你自己的知識回答，用繁體中文（香港），簡短。不知道就回答「不知道」，不要猜。",
    "en": "You are a fire-protection assistant. Answer only from your own knowledge, briefly. "
          "If you do not know, answer \"I don't know\". Do not guess.",
}


def evaluate_closed_book(row):
    """閉卷：不給任何報告原文，只問問題。答得出關鍵資料 = 模型本身記得（可能早已見過這些報告），
    用來判斷開卷評估的分數有多少是靠記憶。"""
    res = ReportResult(id=row["id"], mode="closed", question=row["question"],
                       expect_not_found=scoring.flag(row["expect_not_found"]), group=row.get("group", ""))
    lang = ai.answer_language(row["question"])
    started = time.monotonic()
    try:
        text = ai.chat([{"role": "system", "content": CLOSED_BOOK_PROMPT[lang]},
                        {"role": "user", "content": row["question"]}], temperature=0)
    except ai.OllamaError as e:
        res.error = str(e)
    res.seconds = round(time.monotonic() - started, 1)
    res.answer = ai.tidy(text, lang) if not res.error else ""
    res.facts_found, res.facts_total, res.missing = scoring.check_facts(res.answer, row["must_include"])
    return res


def closed_book_summary(results):
    rows = [r for r in results if r.facts_total and not r.expect_not_found and not r.error]
    knew = [r for r in rows if r.facts_found == r.facts_total]
    return [
        ("沒有原文也答對（可能早已見過）", len(knew), len(rows)),
        ("關鍵資料（逐項）", sum(r.facts_found for r in rows), sum(r.facts_total for r in rows)),
        ("AI 出錯／超時", sum(1 for r in results if r.error), len(results)),
    ], [r.id for r in knew]


def evaluate(row, answer=True):
    mode = (row["mode"] or "search").lower()
    res = ReportResult(id=row["id"], mode=mode, question=row["question"],
                       expect_not_found=scoring.flag(row["expect_not_found"]), answered=answer,
                       group=row.get("group", ""))
    keys = scoring.split_list(row["report"], "|")
    pages = set(scoring.split_list(row["pages"], "|"))
    started = time.monotonic()
    try:
        sources, warning = find_sources(row)
    except Exception as e:                             # 一題出錯不影響其他題
        res.error = f"搜尋出錯：{e}"
        res.seconds = round(time.monotonic() - started, 1)
        return res
    if warning:
        res.warnings.append(warning)
    res.sources = describe_sources(sources)
    if keys:
        for s in sources:
            if source_matches(s, keys, pages):
                res.rank = s.number
                break
        res.retrieval_ok = res.rank is not None
    if not answer:
        res.seconds = round(time.monotonic() - started, 1)
        return res

    out = ai.generate(row["question"], sources, allow_general=(mode == "chat"))
    res.seconds = round(time.monotonic() - started, 1)
    res.answer = out.text
    res.error = out.error
    res.general = out.general
    res.warnings += out.warnings
    res.not_found = out.not_found
    # 應該找不到的題目：用自己的說法拒答也算對；其他題目：只按系統的「找不到」判斷
    res.not_found_ok = (out.not_found or scoring.is_refusal(out.text)) if res.expect_not_found else not out.not_found
    if keys and not res.expect_not_found:
        by_number = {s.number: s for s in out.sources}
        res.cite_ok = any(source_matches(by_number[n], keys, pages) for n in out.cited if n in by_number)
    res.facts_found, res.facts_total, res.missing = scoring.check_facts(out.text, row["must_include"])
    res.forbidden = scoring.forbidden_found(out.text, row["must_not_include"])
    return res


def summary(results):
    """各項準確率（只計有關的題目）。"""
    total = len(results)
    answerable = [r for r in results if not r.expect_not_found]
    with_report = [r for r in answerable if r.retrieval_ok is not None]
    lines = [
        ("搜尋找到正確報告／頁數", sum(1 for r in with_report if r.retrieval_ok), len(with_report)),
    ]
    if results and results[0].answered:
        cited = [r for r in with_report if r.cite_ok is not None and not r.error]
        refuse = [r for r in results if r.expect_not_found]
        facts_total = sum(r.facts_total for r in answerable if not r.error)
        lines += [
            ("答案引用正確報告", sum(1 for r in cited if r.cite_ok), len(cited)),
            ("關鍵資料（逐項）", sum(r.facts_found for r in answerable if not r.error), facts_total),
            ("報告沒有資料時老實說找不到", sum(1 for r in refuse if r.not_found_ok), len(refuse)),
            ("有資料卻答找不到", sum(1 for r in answerable if r.not_found and not r.error), len(answerable)),
            ("出現不應有的內容", sum(1 for r in results if r.forbidden), total),
            ("AI 出錯／超時", sum(1 for r in results if r.error), total),
        ]
    lines.append(("全部通過", sum(1 for r in results if r.passed), total))
    return lines


# 按組別計分（題目檔的 group 欄）。組別的意思見 README_eval.txt
GROUP_NAMES = {"A": "A 完全未見過的報告", "B": "B 見過報告、未見過答案頁", "C": "C 找不到"}


def group_summary(results, closed=False):
    """[(組別名稱, [(項目, 數目, 總數), ...]), ...]；題目檔沒有 group 欄就回傳 []。"""
    groups = sorted({r.group for r in results if r.group})
    out = []
    for g in groups:
        rs = [r for r in results if r.group == g]
        answerable = [r for r in rs if not r.expect_not_found]
        if closed:
            rows = [r for r in answerable if r.facts_total and not r.error]
            lines = [("沒有原文也答對", sum(1 for r in rows if r.facts_ok), len(rows))]
        else:
            lines = [("全部通過", sum(1 for r in rs if r.passed), len(rs))]
            with_report = [r for r in answerable if r.retrieval_ok is not None]
            if with_report:
                lines.append(("搜尋找到", sum(1 for r in with_report if r.retrieval_ok), len(with_report)))
            if answerable and rs[0].answered:
                lines.append(("有資料卻答找不到", sum(1 for r in answerable if r.not_found and not r.error),
                              len(answerable)))
        out.append((GROUP_NAMES.get(g, g), lines))
    return out


CSV_HEADER = ["id", "mode", "passed", "problems", "retrieval_ok", "rank", "cite_ok", "facts", "missing",
              "forbidden", "not_found", "expect_not_found", "general", "seconds", "warnings", "sources",
              "question", "answer", "error", "group"]


def csv_row(r):
    yn = {True: "Y", False: "N", None: ""}
    return [r.id, r.mode, yn[r.passed], "；".join(r.problems()), yn[r.retrieval_ok], r.rank or "",
            yn[r.cite_ok], f"{r.facts_found}/{r.facts_total}" if r.facts_total else "",
            "、".join(r.missing), "、".join(r.forbidden), yn[r.not_found] if r.answered else "",
            yn[r.expect_not_found], yn[r.general] if r.answered else "", r.seconds,
            "；".join(r.warnings), r.sources, r.question, r.answer, r.error, r.group]
