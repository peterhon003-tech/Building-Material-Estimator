"""PROMATECT-H 風管：尺寸範圍和計算用的尺寸數值（不依賴 Django，方便測試）。

計價頁揀「闊度範圍」和「高度範圍」；每個範圍按上限尺寸計（即手稿的計法）。
配方的自訂公式可用四個變數（services._formula_values 提供，單位 m）：
  風管闊 duct_width     範圍的闊度上限，例如 2.44
  風管高 duct_height    範圍的高度上限，例如 1.22
  周長 perimeter        內周長 = 2 × (闊 + 高)
  縱向接口 long_joints  縱向板接口數目：每面每 1220 一條，即 2 × (⌈闊 ÷ 1.22⌉ − 1) + 2 × (⌈高 ÷ 1.22⌉ − 1)

尺寸上限按報告 FSRG 2024/004/001 §4.10：闊 ≤3660、高 ≤2440。
"""
import math
from decimal import Decimal

PANEL_MM = 1220
WIDTHS = (1220, 2440, 3660)      # 闊度範圍上限 (mm)
HEIGHTS = (1220, 2440)           # 高度範圍上限 (mm)


def range_text(upper, options):
    """範圍顯示文字，例如 ≤1220、1221–2440。"""
    i = list(options).index(upper)
    return f"≤{upper}" if i == 0 else f"{options[i - 1] + 1}–{upper}"


def lines_across(size_mm):
    """一面板之內的縱向接口數目（每 1220 一條）。"""
    return max(0, math.ceil(size_mm / PANEL_MM) - 1)


def long_joints(width_mm, height_mm):
    return 2 * lines_across(width_mm) + 2 * lines_across(height_mm)


def values(width_mm, height_mm):
    """自訂公式的四個變數（中文鍵，m）。"""
    w, h = Decimal(width_mm) / 1000, Decimal(height_mm) / 1000
    return {"風管闊": w, "風管高": h, "周長": 2 * (w + h), "縱向接口": Decimal(long_joints(width_mm, height_mm))}
