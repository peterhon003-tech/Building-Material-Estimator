"""風管（Vent Duct）：尺寸範圍和計算用的尺寸數值（不依賴 Django，方便測試）。

計價頁揀「闊度範圍」和「高度範圍」；每個範圍按上限尺寸計（即手稿的計法）。範圍按品牌不同：
  Promat     PROMATECT-H，板 1220；FSRG 2024/004/001 §4.10：闊 ≤3660、高 ≤2440
  Durasteel  板 1200 × 2400；FSRG 2025/004/001 §4.4：闊 ≤15000、高 ≤3000；
             另要揀 Duct A（火在外）或 Duct B（火在內），兩者的岩棉不同

配方的自訂公式可用以下變數（services._formula_values 提供，單位 m）：
  風管闊 duct_width       範圍的闊度上限，例如 2.44
  風管高 duct_height      範圍的高度上限，例如 1.22
  周長 perimeter          內周長 = 2 × (闊 + 高)
  縱向接口 long_joints    縱向板接口數目：每面每一塊板闊一條，
                          即 2 × (⌈闊 ÷ 板闊⌉ − 1) + 2 × (⌈高 ÷ 板闊⌉ − 1)；板闊 Promat 1.22、Durasteel 1.2
  內部吊桿 internal_rods  每個吊架位置要穿過風管的額外吊桿數目（Durasteel §4.4）：
                          闊 ≤1500：0；≤3000：1（中間）；>3000：⌈闊 ÷ 1.5⌉ − 1（平均分佈，相距 ≤1500）
  細風管 small_duct       1 = 闊 ≤2400 而且 高 ≤1200（Durasteel 橫向接口可用 100 × 3 扁鐵，§4.2），否則 0
"""
import math
from decimal import Decimal

PROMAT, DURASTEEL = "PROMAT", "DURASTEEL"

# 品牌 → (板闊 mm, 闊度範圍上限, 高度範圍上限, 要揀 Duct A / B)
RANGES = {
    PROMAT: (1220, (1220, 2440, 3660), (1220, 2440), False),
    DURASTEEL: (1200, (1200, 1500, 2400, 3000, 4500, 6000, 9000, 12000, 15000), (1200, 2400, 3000), True),
}
SIDES = (("A", "Duct A（火在外）"), ("B", "Duct B（火在內）"))
SIDE_CODES = tuple(s for s, _ in SIDES)

# Promat 的值（沿用舊名稱）
PANEL_MM = RANGES[PROMAT][0]
WIDTHS = RANGES[PROMAT][1]
HEIGHTS = RANGES[PROMAT][2]

ROD_SPAN_MM = 1500          # Durasteel：闊 >1500 加內部吊桿，吊桿之間 ≤1500
SMALL_DUCT = (2400, 1200)   # Durasteel：闊 ≤2400、高 ≤1200 的橫向接口可用扁鐵


def ranges(brand):
    """(板闊, 闊度範圍, 高度範圍, 要揀 A / B)。未知品牌用 Promat。"""
    return RANGES.get(brand, RANGES[PROMAT])


def widths(brand):
    return ranges(brand)[1]


def heights(brand):
    return ranges(brand)[2]


def needs_side(brand):
    return ranges(brand)[3]


def side_text(side):
    return dict(SIDES).get(side, "")


def range_text(upper, options):
    """範圍顯示文字，例如 ≤1220、1221–2440。"""
    i = list(options).index(upper)
    return f"≤{upper}" if i == 0 else f"{options[i - 1] + 1}–{upper}"


def lines_across(size_mm, panel_mm=PANEL_MM):
    """一面板之內的縱向接口數目（每一塊板闊一條）。"""
    return max(0, math.ceil(size_mm / panel_mm) - 1)


def long_joints(width_mm, height_mm, panel_mm=PANEL_MM):
    return 2 * lines_across(width_mm, panel_mm) + 2 * lines_across(height_mm, panel_mm)


def internal_rods(width_mm):
    """每個吊架位置穿過風管的額外吊桿數目（Durasteel FSRG 2025/004/001 §4.4）。"""
    if width_mm <= ROD_SPAN_MM:
        return 0
    if width_mm <= 2 * ROD_SPAN_MM:
        return 1
    return math.ceil(width_mm / ROD_SPAN_MM) - 1


def is_small(width_mm, height_mm):
    return width_mm <= SMALL_DUCT[0] and height_mm <= SMALL_DUCT[1]


def values(width_mm, height_mm, brand=PROMAT):
    """自訂公式的尺寸變數（中文鍵，m）。"""
    panel = ranges(brand)[0]
    w, h = Decimal(width_mm) / 1000, Decimal(height_mm) / 1000
    return {"風管闊": w, "風管高": h, "周長": 2 * (w + h),
            "縱向接口": Decimal(long_joints(width_mm, height_mm, panel)),
            "內部吊桿": Decimal(internal_rods(width_mm)),
            "細風管": Decimal(1 if is_small(width_mm, height_mm) else 0)}
