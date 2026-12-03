"""把 AI 填的參數（可能不太標準）準確地對上計價系統的選項。全部用固定規則，不用 AI。

例子：
    "天花膜 2"、"ceiling membrane system 2"、"System 2"  → Ceiling Membrane System 2
    "2"、"2小時"、"120 min"、"-/120/120"、"兩個鐘"        → 2 小時
    5、"5m"、"5米"、"5000"、"5000mm"                       → 5000 mm
不確定就不猜：找不到或有多個可能時拋出 MatchError，訊息列出可選項目，讓 AI 再試或問用戶。
"""
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from estimator import partition
from estimator.models import FireSystem


class MatchError(ValueError):
    """參數對不上；訊息會原文交回給 AI。"""


# 只轉單個中文數字（「兩個鐘」「系統二」）；複雜的寫法（「一百二十分鐘」）請 AI 用阿拉伯數字
CN_DIGITS = {"零": 0, "〇": 0, "一": 1, "壹": 1, "二": 2, "兩": 2, "两": 2, "貳": 2, "三": 3, "叁": 3,
             "四": 4, "肆": 4, "五": 5, "伍": 5, "六": 6, "陸": 6, "七": 7, "八": 8, "九": 9}

# 系統類別的別名（比對前已轉成細楷、刪除空格；繁簡都要寫）
CATEGORY_ALIASES = {
    "membrane": ["ceilingmembrane", "membrane", "天花膜", "天花板膜", "膜系統", "吊頂", "天花吊頂"],
    "gas": ["enclosureforgaspipe", "gaspipe", "gas", "煤氣喉", "煤气喉", "氣喉", "气喉", "燃氣喉", "燃气管"],
    "ceiling_enclosure": ["enclosureforceiling", "ceilingenclosure", "天花包封", "包天花", "天花enclosure"],
    "partition": ["partition", "間牆", "间墙", "隔牆", "隔墙", "防火牆", "防火墙"],
}
CATEGORY_TYPES = {"membrane": (5, 6, 7), "gas": (3,), "ceiling_enclosure": (1,), "partition": (2, 4)}
# Partition 用板材分辨
PARTITION_BOARDS = {4: ["promina", "普明娜"], 2: ["promat-h", "promath", "promatect-h", "promatecth", "h板"]}
BRANDS = {"PROMAT": ["promat", "普美達", "普美达"], "DURASTEEL": ["durasteel", "杜拉鋼", "杜拉钢"]}


def normalize(text):
    """細楷、全形轉半形、刪除空格和大部分標點、中文數字轉阿拉伯數字。"""
    text = str(text or "")
    text = text.translate({c: c - 0xFEE0 for c in range(0xFF01, 0xFF5F)})       # 全形 → 半形
    text = text.lower().replace("　", " ")
    text = "".join(str(CN_DIGITS[ch]) if ch in CN_DIGITS else ch for ch in text)
    return re.sub(r"[\s_,，。:：;；()（）\[\]【】「」\"'·•]+", "", text)


@dataclass
class Choice:
    system: FireSystem
    part: object = None          # SpanInput / PartitionInput / None
    notes: list = None           # 例如「5.2 m 按 5.5 m 計算」


def active_systems():
    return list(FireSystem.objects.filter(active=True).prefetch_related("span_rules", "stud_rules"))


def system_names(systems=None):
    names = sorted({s.get_system_type_display() for s in (systems or active_systems())})
    return "、".join(names)


def parse_hours(value):
    """耐火時間 → 1 / 2 / 4。看不明白就拋出 MatchError。"""
    if value is None or str(value).strip() == "":
        raise MatchError("請提供耐火時間，例如 2 小時。")
    if isinstance(value, (int, float, Decimal)):
        n = Decimal(str(value))
        return int(n) if n == int(n) else _bad_hours(value)
    t = normalize(value)
    m = re.search(r"-?/?(\d{2,3})/(\d{2,3})", t)                   # F.R.R. -/120/120
    if m:
        return _minutes(int(m.group(2)), value)
    m = re.search(r"(\d+(?:\.\d+)?)(分鐘|分钟|mins?|minutes?|分)", t)
    if m:
        return _minutes(Decimal(m.group(1)), value)
    m = re.search(r"frr(\d{2,3})", t)
    if m:
        return _minutes(int(m.group(1)), value)
    m = re.search(r"(\d+(?:\.\d+)?)(?:小時|小时|個鐘|个钟|鐘|钟|hours?|hrs?|h)?", t)
    if m:
        n = Decimal(m.group(1))
        if n >= 30:                                                  # 例如 "120"：當作分鐘
            return _minutes(n, value)
        if n == int(n):
            return int(n)
    return _bad_hours(value)


def _minutes(minutes, original):
    hours = Decimal(minutes) / 60
    if hours != int(hours):
        return _bad_hours(original)
    return int(hours)


def _bad_hours(value):
    raise MatchError(f"看不明白耐火時間「{value}」。請用 1、2 或 4（小時）。")


def parse_length_mm(value, what="長度"):
    """長度 → mm。有單位就按單位；沒有單位：小於 100 當作米，否則當作 mm。"""
    if value is None or str(value).strip() == "":
        return None
    if isinstance(value, (int, float, Decimal)):
        n, unit = Decimal(str(value)), ""
    else:
        t = normalize(value)
        m = re.search(r"(\d+(?:\.\d+)?)(mm|毫米|cm|厘米|公分|m|米|公尺|meters?|metres?)?", t)
        if not m:
            raise MatchError(f"看不明白{what}「{value}」。請寫例如 5 m 或 5000 mm。")
        n, unit = Decimal(m.group(1)), m.group(2) or ""
    if unit in ("mm", "毫米"):
        mm = n
    elif unit in ("cm", "厘米", "公分"):
        mm = n * 10
    elif unit or n < 100:
        mm = n * 1000
    else:
        mm = n
    return int(mm.to_integral_value())


def parse_area(value):
    """面積 → m²（Decimal）。平方呎會換算。沒有提供就回傳 None（只計每 m²）。"""
    if value is None or str(value).strip() == "":
        return None, ""
    if isinstance(value, (int, float, Decimal)):
        n, note = Decimal(str(value)), ""
    else:
        t = normalize(value)
        m = re.search(r"(\d+(?:\.\d+)?)", t)
        if not m:
            raise MatchError(f"看不明白面積「{value}」。請寫例如 120 m²。")
        n, note = Decimal(m.group(1)), ""
        if re.search(r"平方呎|平方尺|sqft|ft2|squarefe?e?t|呎", t):
            note = f"{m.group(1)} 平方呎 = {(n * Decimal('0.092903')).quantize(Decimal('0.01'))} m²"
            n = n * Decimal("0.092903")
    if n <= 0 or n > 1000000:
        raise MatchError("面積要大於 0。")
    return n.quantize(Decimal("0.01")), note


def _category(t):
    found = [cat for cat, words in CATEGORY_ALIASES.items() if any(w in t for w in words)]
    # 「enclosure for ceiling」和「ceiling membrane」都有 ceiling：別名已分開寫，這裏只處理含糊的 enclosure
    if not found and "enclosure" in t:
        return None, "請指明是 Enclosure for Ceiling 還是 Enclosure for Gas Pipe。"
    # 只寫板名（例如「Promina」「Promat-H」）：只有間牆按板名分系統，當作間牆
    if not found and any(w in t for words in PARTITION_BOARDS.values() for w in words):
        return "partition", ""
    if len(found) > 1:
        return None, None
    return (found[0] if found else None), ""


def match_system(system_text, hours, brand=""):
    """系統名稱 + 耐火時間 → FireSystem。對不上就拋出 MatchError（附可選項目）。"""
    systems = active_systems()
    t = normalize(system_text)
    hours_n = parse_hours(hours)

    candidates = systems
    b = normalize(brand) if brand else t
    brand_hits = [code for code, words in BRANDS.items() if any(w in b for w in words)]
    if brand_hits and len(brand_hits) == 1:
        candidates = [s for s in candidates if s.brand == brand_hits[0]]

    cat, msg = _category(t)
    if msg:
        raise MatchError(msg)
    if cat:
        candidates = [s for s in candidates if s.system_type in CATEGORY_TYPES[cat]]
        if cat == "membrane":
            num = re.search(r"(?:system|系統|系统|sys|no\.?|號|号|#)?([1-3])(?!\d)", t.replace("membrane", ""))
            if num:
                wanted = 4 + int(num.group(1))                        # System 1/2/3 → 5/6/7
                candidates = [s for s in candidates if s.system_type == wanted]
        if cat == "partition":
            for stype, words in PARTITION_BOARDS.items():
                if any(w in t for w in words):
                    candidates = [s for s in candidates if s.system_type == stype]
    else:
        # 直接寫完整英文名稱，例如 "Partition Promat-H"
        exact = [s for s in candidates if normalize(s.get_system_type_display()) in t]
        if exact:
            candidates = exact
        else:
            raise MatchError(f"找不到系統「{system_text}」。可選：{system_names(systems)}。")

    types = sorted({s.system_type for s in candidates})
    if not types:
        raise MatchError(f"找不到系統「{system_text}」。可選：{system_names(systems)}。")
    if len(types) > 1:
        # 只有一個有這個耐火時間：可以確定（例如「天花膜 4 小時」只有 System 3）
        with_hours = sorted({s.system_type for s in candidates if s.fire_rating_hours == hours_n})
        if len(with_hours) == 1:
            types = with_hours
        else:
            pool = [s for s in candidates if s.system_type in with_hours] or candidates
            names = "、".join(sorted({s.get_system_type_display() for s in pool}))
            when = f"{hours_n} 小時" if with_hours else ""
            raise MatchError(f"「{system_text}」{when}可以是：{names}。請指明是哪一個。")

    same_type = [s for s in candidates if s.system_type == types[0]]
    exact = [s for s in same_type if s.fire_rating_hours == hours_n]
    if not exact:
        avail = "、".join(f"{h} 小時" for h in sorted({s.fire_rating_hours for s in same_type}))
        raise MatchError(f"{same_type[0].get_system_type_display()} 沒有 {hours_n} 小時。可選：{avail}。")
    if len({s.brand for s in exact}) > 1:
        raise MatchError("有多個品牌，請指明品牌：" + "、".join(sorted({s.get_brand_display() for s in exact})) + "。")
    return exact[0]


def _round_up(value_mm, options, what):
    """向上取下一級（越大越保守）；超出範圍就不計算。"""
    if not options:
        raise MatchError(f"這個系統未有{what}的選項。")
    if value_mm in options:
        return value_mm, None
    bigger = [o for o in options if o > value_mm]
    if not bigger:
        raise MatchError(f"{what}最大 {Decimal(max(options)) / 1000:g} m，{Decimal(value_mm) / 1000:g} m 超出範圍。")
    chosen = bigger[0]
    return chosen, f"{what} {Decimal(value_mm) / 1000:g} m 按 {Decimal(chosen) / 1000:g} m 計算（向上取下一級）"


def match_part(system, span="", wall_height="", stress=""):
    """Ceiling Membrane 要跨度；Partition 要牆高（及屈服強度）。回傳 (part, notes)。"""
    from estimator.services import PartitionInput, SpanInput

    notes = []
    name = system.get_system_type_display()
    if system.is_membrane and str(span or "").strip() and str(wall_height or "").strip():
        notes.append(f"牆高不適用於 {name}，已忽略（只用跨度）")
    if system.is_partition and str(span or "").strip() and str(wall_height or "").strip():
        notes.append(f"跨度不適用於 {name}，已忽略（只用牆高）")
    if not system.is_membrane and not system.is_partition and (str(span or "").strip()
                                                              or str(wall_height or "").strip()):
        notes.append(f"{name} 不需要跨度或牆高，已忽略")
    if system.is_membrane:
        mm = parse_length_mm(span or wall_height, "跨度")
        options = system.span_options()
        if mm is None:
            raise MatchError("Ceiling Membrane 要提供 RHS 跨度，可選："
                             + "、".join(f"{Decimal(o) / 1000:g} m" for o in options) + "。")
        chosen, note = _round_up(mm, options, "跨度")
        if note:
            notes.append(note)
        return SpanInput(chosen), notes
    if system.is_partition:
        s = partition.DEFAULT_STRESS
        if str(stress).strip():
            digits = re.search(r"\d+", str(stress))
            if not digits or int(digits.group()) not in dict(partition.STRESS_CHOICES):
                raise MatchError("Stud 屈服強度只可以是 350 或 200 N/mm²。")
            s = int(digits.group())
        mm = parse_length_mm(wall_height or span, "牆高")
        options = system.height_options(s)
        if mm is None:
            raise MatchError("Partition 要提供牆高，可選："
                             + "、".join(f"{Decimal(o) / 1000:g} m" for o in options) + "。")
        chosen, note = _round_up(mm, options, "牆高")
        if note:
            notes.append(note)
        return PartitionInput(chosen, s), notes
    return None, notes
