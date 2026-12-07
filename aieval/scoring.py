"""評分用的小工具：全部是固定規則，不用 AI 評分（結果可以重複，也容易看懂為甚麼對或錯）。

- 關鍵資料（must_include）：「;」分隔多項，每項全部都要出現；同一項不同寫法用「|」分隔，出現其中一個就算有。
  例如「6 m|6米|6000;M12」= 要有 6 m（或 6米、6000），而且要有 M12。
- 比較前先「正規化」：簡體轉繁體、全形轉半形、細楷、刪除空格和常見符號，所以「6 m」和「6m」、「M12」和「m12」都算一樣。
- 數字有沒有根據：答案中的數字，要在工具結果或問題中出現過（容許 m ↔ mm 換算），否則當作「沒有根據的數字」。
"""
import re
from decimal import Decimal, InvalidOperation
from functools import lru_cache

# 常見而且只會在簡體出現的字（用來檢查答案有沒有用簡體）
SIMPLIFIED_ONLY = set(
    "这个们时说为发对见实点经过还没让从门间问题东车长开关应该么样种动价钱块单总数据报录统类书义写电话机认识设请语读谁讲员"
    "规则计号码钢热层际质务检测试验结论项围释输边达选择"
    "矿纤维铁丝胶页贴扩张墙锚钉条带护盖缝览币额级资讯术构筑")


@lru_cache(maxsize=1)
def _converter():
    from opencc import OpenCC
    return OpenCC("s2hk")            # 建立一次就夠（每次建立要讀入字典，很慢）


def to_traditional(text):
    try:
        return _converter().convert(text)
    except Exception:          # 沒有 opencc 時照用原文
        return text


def norm(text):
    """正規化：簡轉繁、全形轉半形、細楷、刪除空格和常見符號。"""
    text = to_traditional(str(text or ""))
    text = text.translate({c: c - 0xFEE0 for c in range(0xFF01, 0xFF5F)})
    text = text.lower().replace("×", "x").replace("²", "2").replace("³", "3").replace("®", "")
    return re.sub(r"[\s,，。、:：;；()（）\[\]【】「」\"'·•*_]+", "", text)


def split_list(value, sep=";"):
    return [x.strip() for x in str(value or "").split(sep) if x.strip()]


def parse_facts(value):
    """「a|b;c」→ [["a", "b"], ["c"]]"""
    return [[alt.strip() for alt in item.split("|") if alt.strip()] for item in split_list(value)]


def check_facts(text, value):
    """回傳 (有的項目數, 總項目數, 缺少的項目)。"""
    facts = parse_facts(value)
    plain = norm(text)
    missing = [f[0] for f in facts if not any(norm(alt) in plain for alt in f)]
    return len(facts) - len(missing), len(facts), missing


def forbidden_found(text, value):
    """答案出現了不可以出現的內容（例如 HK$）。"""
    plain = norm(text)
    return [x for x in split_list(value) if norm(x) and norm(x) in plain]


def simplified_chars(text):
    return sorted({ch for ch in str(text or "") if ch in SIMPLIFIED_ONLY})


# 報告沒有資料時，模型用自己的說法拒答（例如「報告並未提及防火門」）也算對
REFUSAL_RE = re.compile(
    r"找不到|無法找到|沒有(?:相關|任何)?(?:資料|資訊|數據|提及|提到|包含|記載)|未(?:有)?(?:提及|提到|包含|記載|列出)|"
    r"並(?:未|沒有)(?:提及|提到|包含|記載|列出)|不包含|"
    r"do(?:es)? not (?:contain|mention|include|provide)|not mentioned|no information|cannot find|could not find",
    re.I)


def is_refusal(text):
    return bool(REFUSAL_RE.search(to_traditional(str(text or ""))))


def has_cjk(text):
    return bool(re.search(r"[㐀-鿿]", str(text or "")))


def mostly_cjk(text):
    """中文字比英文字多（用來檢查英文問題有沒有被用中文回答）。"""
    text = str(text or "")
    cjk = len(re.findall(r"[㐀-鿿]", text))
    latin = len(re.findall(r"[A-Za-z]+", text))           # 英文按「字」計
    return cjk > latin


NUMBER_RE = re.compile(r"(?<![0-9.])\d+(?:,\d{3})*(?:\.\d+)?")
# 以英文字母開頭的編號／型號（R22F02-2A、M12、PROMATECT-H）整個略過，不當作數字；「150x69」中的 x 不算
CODE_RE = re.compile(r"(?<![0-9.])[A-Za-z][A-Za-z0-9]*(?:[-/][A-Za-z0-9]+)*")


def numbers_in(text, skip_list_markers=False):
    """文字中的數字（Decimal）。skip_list_markers：略過每行開頭的編號「1.」「2)」。"""
    text = str(text or "")
    if skip_list_markers:
        text = re.sub(r"(?m)^\s*\d{1,2}\s*[.)、．]\s*", " ", text)
        text = re.sub(r"\[\d{1,2}\]", " ", text)             # 出處編號 [1]
    text = CODE_RE.sub(" ", text)
    out = []
    for m in NUMBER_RE.finditer(text):
        try:
            out.append(Decimal(m.group(0).replace(",", "")))
        except InvalidOperation:
            pass
    return out


def unsupported_numbers(answer, *evidence):
    """答案中有、但工具結果／問題中沒有的數字（容許 ×1000 或 ÷1000：m ↔ mm）。"""
    known = set()
    for text in evidence:
        for n in numbers_in(text):
            known.update({n.normalize(), (n * 1000).normalize(), (n / 1000).normalize()})
    bad = []
    for n in numbers_in(answer, skip_list_markers=True):
        if n.normalize() not in known:
            s = f"{n.normalize():f}"
            if s not in bad:
                bad.append(s)
    return bad


def parse_args(value):
    """「system=Gas Pipe; hours=1」→ {"system": "Gas Pipe", "hours": "1"}"""
    out = {}
    for item in split_list(value):
        if "=" in item:
            k, v = item.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def flag(value):
    return str(value or "").strip().lower() in ("1", "y", "yes", "true", "是")


def percent(n, total):
    return f"{n}/{total} = {n / total:.0%}" if total else "-"
