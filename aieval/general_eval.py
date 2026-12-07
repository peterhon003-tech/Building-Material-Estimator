"""評估「一般能力」：檢查微調後模型有沒有忘記原有能力（災難性遺忘）。

問的是和報告無關的一般問題（常識、寫作、翻譯、計算、寫程式），不給任何報告原文，
也不加 Fireboard 的規則，模擬平時聊天的用法。微調前和微調後各做一次比較。

微調後常見的遺忘跡象：
- 一般問題也加上 [1] 這類出處編號；
- 一般問題也答「報告中找不到相關資料」；
- 答案變得很短（例如電郵只寫一句）；
- 英文問題用中文答。
"""
import re
import time
from dataclasses import dataclass, field

from reports import answer as ai

from . import scoring

CITE_RE = re.compile(r"\[\d{1,2}\]")
NOT_FOUND_RE = re.compile(r"報告中找不到|报告中找不到|找不到相關資料|do(?:es)? not contain this information", re.I)


@dataclass
class GeneralResult:
    id: str
    question: str
    citations: bool = False
    not_found: bool = False
    too_short: bool = False
    language_ok: bool = True
    facts_found: int = 0
    facts_total: int = 0
    missing: list = field(default_factory=list)
    forbidden: list = field(default_factory=list)
    simplified: list = field(default_factory=list)
    length: int = 0
    answer: str = ""
    error: str = ""
    seconds: float = 0.0

    @property
    def passed(self):
        return (not self.error and not self.citations and not self.not_found and not self.too_short
                and self.language_ok and self.facts_found == self.facts_total and not self.forbidden)

    def problems(self):
        out = []
        if self.error:
            out.append(f"錯誤：{self.error}")
        if self.citations:
            out.append("加了出處編號 [n]")
        if self.not_found:
            out.append("答了「找不到」")
        if self.too_short:
            out.append(f"答案太短（{self.length} 字）")
        if not self.language_ok:
            out.append("回答語言和問題不同")
        if self.missing:
            out.append("缺少：" + "、".join(self.missing))
        if self.forbidden:
            out.append("出現不應有的內容：" + "、".join(self.forbidden))
        return out


def evaluate(row):
    res = GeneralResult(id=row["id"], question=row["question"])
    started = time.monotonic()
    try:
        text = ai.chat([{"role": "user", "content": row["question"]}], temperature=0)
    except ai.OllamaError as e:
        res.error = str(e)
        text = ""
    res.seconds = round(time.monotonic() - started, 1)
    res.answer = text
    if res.error:
        return res
    res.length = len(re.sub(r"\s+", "", text))
    try:
        min_chars = int(row.get("min_chars") or 0)
    except ValueError:
        min_chars = 0
    res.citations = bool(CITE_RE.search(text))
    res.not_found = bool(NOT_FOUND_RE.search(text))
    res.too_short = res.length < min_chars
    res.facts_found, res.facts_total, res.missing = scoring.check_facts(text, row.get("must_include"))
    res.forbidden = scoring.forbidden_found(text, row.get("must_not_include"))
    if scoring.has_cjk(row["question"]):
        res.simplified = scoring.simplified_chars(text)
        # 「Translate into Traditional Chinese」這類英文問題要中文答，所以只檢查中文問題
        res.language_ok = scoring.has_cjk(text)
    elif not re.search(r"chinese|中文", row["question"], re.I):
        res.language_ok = not scoring.mostly_cjk(text)
    return res


def summary(results):
    ok = [r for r in results if not r.error]
    zh = [r for r in ok if scoring.has_cjk(r.question)]
    return [
        ("沒有亂加出處編號", sum(1 for r in ok if not r.citations), len(ok)),
        ("沒有錯誤地答「找不到」", sum(1 for r in ok if not r.not_found), len(ok)),
        ("答案長度正常", sum(1 for r in ok if not r.too_short), len(ok)),
        ("回答語言和問題相同", sum(1 for r in ok if r.language_ok), len(ok)),
        ("關鍵資料（逐項）", sum(r.facts_found for r in ok), sum(r.facts_total for r in ok)),
        ("中文問題用繁體回答", sum(1 for r in zh if not r.simplified), len(zh)),
        ("AI 出錯／超時", sum(1 for r in results if r.error), len(results)),
        ("全部通過", sum(1 for r in results if r.passed), len(results)),
    ]


CSV_HEADER = ["id", "passed", "problems", "citations", "not_found", "length", "too_short", "language_ok", "facts",
              "missing", "simplified", "seconds", "question", "answer", "error"]


def csv_row(r):
    yn = {True: "Y", False: "N"}
    return [r.id, yn[r.passed], "；".join(r.problems()), yn[r.citations], yn[r.not_found], r.length,
            yn[r.too_short], yn[r.language_ok], f"{r.facts_found}/{r.facts_total}" if r.facts_total else "",
            "、".join(r.missing), "".join(r.simplified), r.seconds, r.question, r.answer, r.error]
