"""由 PDF 內容估計報告資料：報告編號、標題、品牌、測試機構、發出日期、覆核日期（有效期）。

只用規則（不用 AI）：讀第 1–2 頁的文字（掃描件用 OCR 文字），找常見寫法，例如
    REPORT NO.: 2023FE0315          Report No.: R22F02-2A
    Date of issue : 28 JUNE 2023    Issue Date: 14 June, 2022
    Date of next review : 28 JUNE 2028    Date of Review: 13 June, 2027
    Title : An assessment of ...    （或 "ASSESSMENT REPORT" 下一行）
找不到的欄位留空，不會亂填。新的報告格式找不到時，在這裡加規則即可。
"""
import datetime
import re
from pathlib import PurePath

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}

# 測試機構：只看第 1 頁（內文常引用其他機構的舊報告）
LABS = [
    (r"SIRIM", "SIRIM QAS International"),
    (r"RESEARCH\s+ENGINEERING\s+DEVELOPMENT|red\.com\.hk", "RED Façade Consultants"),
    (r"warrington|WARRES|\bWF\s*No", "Warringtonfire"),
    (r"BRE\s+Global|Building\s+Research\s+Establishment", "BRE Global"),
    (r"\bCSIRO\b", "CSIRO"),
    (r"Exova", "Exova"),
    (r"Intertek", "Intertek"),
    (r"Efectis", "Efectis"),
    (r"Applus", "Applus+"),
    (r"Thomas\s+Bell[-\s]?Wright", "Thomas Bell-Wright"),
    (r"\bFIRTO\b", "FIRTO"),
    (r"\bLPCB\b|Loss\s+Prevention\s+Certification", "LPCB"),
]

BRANDS = [
    (r"promat|promina|promaseal|promatect", "Promat"),
    (r"durasteel", "Durasteel"),
]

# OCR 常見差異：逗號前多了空格（June , 2022）、句號當逗號（June. 2022）、月份中間多了空格（J une）
MONTH = r"[A-Za-z](?: ?[A-Za-z]){2,8}"
DATE = (r"(\d{1,2}(?:st|nd|rd|th)?[\s\-./]+" + MONTH + r"\s*[.,]?[\s\-./]+\d{4}"   # 28 JUNE 2023, 14 June, 2022
        r"|" + MONTH + r"\s*\.?\s+\d{1,2}(?:st|nd|rd|th)?\s*[.,]?\s+\d{4}"         # June 14, 2022
        r"|\d{4}[\-./]\d{1,2}[\-./]\d{1,2}"                                   # 2022-06-14
        r"|\d{1,2}[\-./]\d{1,2}[\-./]\d{4})")                                 # 14/06/2022（日/月/年）
# OCR 常把 I 讀成 l 或 1（lssue），冒號讀成分號或句號
SEP = r"\s*[:：;.]?\s*"
ISSUE_RE = re.compile(r"(?:date\s+of\s+[il1|]ssue|[il1|]ssue\s+date|[il1|]ssued\s+on|date\s+[il1|]ssued|發出日期)"
                      + SEP + DATE, re.I)
VALID_RE = re.compile(r"(?:date\s+of\s+(?:next\s+)?review|review\s+date|valid(?:ity)?\s+(?:until|till|to)"
                      r"|expiry\s+date|expires?\s+on|有效期至)" + SEP + DATE, re.I)
REPORT_NO_RE = re.compile(
    r"(?:assessment|test|classification)?\s*report\s*(?:no|number|ref)\.?\s*[:：]?\s*"
    r"([A-Z0-9][A-Z0-9\-/]{3,30}(?:\s+Issue\s+\d+)?)", re.I)
TITLE_START_RE = re.compile(r"^\s*Title\s*[:：]", re.I | re.M)      # 「Title :」要在一行的開頭
TITLE_END_RE = re.compile(r"\s(?:Applicant|Sponsor|Report\s+Sponsor|Client|Job\s+No|Prepared\s+for)\b", re.I)
REPORT_HEADING_RE = re.compile(r"^\s*(?:FIRE\s+RESISTANCE\s+)?(?:ASSESSMENT|TEST|CLASSIFICATION)\s+REPORT\s*$",
                               re.I | re.M)


def parse_date(text):
    text = re.sub(r"\s*[,.]\s+", " ", text.strip().lower()).replace(",", " ")
    text = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", text)
    text = re.sub(r"(?<=[a-z]) (?=[a-z])", "", text)        # "j une" → "june"
    try:
        m = re.fullmatch(r"(\d{4})[\-./](\d{1,2})[\-./](\d{1,2})", text)
        if m:
            return datetime.date(int(m[1]), int(m[2]), int(m[3]))
        m = re.fullmatch(r"(\d{1,2})[\-./](\d{1,2})[\-./](\d{4})", text)
        if m:
            return datetime.date(int(m[3]), int(m[2]), int(m[1]))   # 香港寫法：日/月/年
        m = re.fullmatch(r"(\d{1,2})[\s\-./]+([a-z]{3,9})\.?[\s\-./]+(\d{4})", re.sub(r"\s+", " ", text))
        if m and m[2][:3] in MONTHS:
            return datetime.date(int(m[3]), MONTHS[m[2][:3]], int(m[1]))
        m = re.fullmatch(r"([a-z]{3,9})\.?\s+(\d{1,2})\s+(\d{4})", re.sub(r"\s+", " ", text))
        if m and m[1][:3] in MONTHS:
            return datetime.date(int(m[3]), MONTHS[m[1][:3]], int(m[2]))
    except ValueError:      # 例如 31 June（OCR 讀錯）
        return None
    return None


def _flat(text):
    return re.sub(r"\s+", " ", text).strip()


def _has_letter_and_digit(s):
    return bool(re.search(r"\d", s) and re.search(r"[A-Za-z]", s)) or bool(re.fullmatch(r"\d{6,}", s))


def find_report_no(text):
    for m in REPORT_NO_RE.finditer(_flat(text)):
        value = m.group(1).strip(" .-/")
        if _has_letter_and_digit(value.split()[0]) or re.fullmatch(r"\d{4}[A-Z]{2}\d{3,}", value):
            return value[:50]
    return ""


def _shorten(text, limit=200):
    if len(text) <= limit:
        return text
    cut = text[:limit - 1].rsplit(" ", 1)[0]
    return cut.rstrip(" ,;:") + "…"


def find_title(text):
    m = TITLE_START_RE.search(text)
    if m:
        rest = _flat(text[m.end():m.end() + 1500])
        end = TITLE_END_RE.search(rest)
        title = (rest[:end.start()] if end else rest[:300]).strip(" .:")
        if len(title) >= 10:
            return _shorten(title)
    lines = [ln.strip() for ln in text.splitlines()]
    for i, line in enumerate(lines):
        if REPORT_HEADING_RE.match(line):
            for nxt in lines[i + 1:i + 6]:
                cand = re.sub(r"^[^A-Za-z一-鿿]+", "", nxt).strip()   # OCR 有時在前面多了雜字
                if len(cand) >= 10 and not re.match(r"(report\s*no|page|date|issue)", cand, re.I):
                    return _shorten(cand)
    return ""


def find_lab(first_page):
    for pattern, name in LABS:
        if re.search(pattern, first_page, re.I):
            return name
    return ""


def find_brand(text):
    best, best_count = "", 0
    for pattern, name in BRANDS:
        count = len(re.findall(pattern, text, re.I))
        if count > best_count:
            best, best_count = name, count
    return best


def strip_upload_prefix(stem):
    """去掉某些系統（例如聊天或雲端硬碟下載）在檔案名稱前加上的亂碼，例如 "0d7b29d8-474be4a2-Enclosure"。"""
    return re.sub(r"^(?:[0-9a-f]{8}[-_])+", "", stem)


def report_no_from_name(name):
    """由檔案名稱或 PDF 內置標題估計編號，例如 "R22F02-1A.pdf"、"2023FE0315.pdf"。"""
    stem = strip_upload_prefix(PurePath(name or "").stem)
    for m in re.finditer(r"[A-Za-z0-9]+(?:[-/][A-Za-z0-9]+)*", stem):
        token = m.group(0)
        if len(token) >= 5 and re.search(r"\d", token) and re.search(r"[A-Za-z]", token):
            return token[:50]
    return ""


def extract_details(pages, meta_title="", filename=""):
    """pages = [(頁碼, 文字), ...]。回傳 {欄位: 值}，只包括找到的欄位。"""
    first = pages[0][1] if pages else ""
    head = "\n".join(text for _, text in pages[:2])
    found = {}

    report_no = find_report_no(head) or report_no_from_name(meta_title) or report_no_from_name(filename)
    if report_no:
        found["report_no"] = report_no
    title = find_title(head)
    if title:
        found["title"] = title
    brand = find_brand(head)
    if brand:
        found["brand"] = brand
    lab = find_lab(first)
    if lab:
        found["lab"] = lab
    flat = _flat(head)
    m = ISSUE_RE.search(flat)
    if m and parse_date(m.group(1)):
        found["issue_date"] = parse_date(m.group(1))
    m = VALID_RE.search(flat)
    if m and parse_date(m.group(1)):
        found["valid_until"] = parse_date(m.group(1))
    return found


def apply_details(report, found):
    """把估計到的資料填入報告：上載者自己填的欄位不會改；回傳改了哪些欄位。"""
    manual = set(report.manual_fields or [])
    auto = set(report.auto_fields or [])
    changed = []
    for field, value in found.items():
        if field in manual or field not in report.AUTO_FILL_FIELDS:
            continue
        if getattr(report, field) != value:
            setattr(report, field, value)
            changed.append(field)
        auto.add(field)
    report.auto_fields = sorted(auto)
    return changed
