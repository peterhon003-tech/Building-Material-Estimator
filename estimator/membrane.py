"""Ceiling Membrane（自承式天花膜）：按 RHS 跨度揀 RHS、同高槽鐵和頂帽槽（不依賴 Django，方便測試）。

來源：SIRIM QAS 評估報告 2023FE0315（Promat PROMATECT-H 天花膜，System 1–3）
  Table 1（System 1、2）、Table 2（System 3）：每個「跨度上限」所需 RHS 的最少截面模數 Z 和建議尺寸。

揀選方法（用戶確認：按建議尺寸）：
  1. 跨度 → 表內「跨度上限 ≥ 跨度」最小的一行（SpanRule）；
  2. RHS：材料表（與組件材料同一類別、已啟用）中，深、闊、厚都 ≥ 該行尺寸的 RHS，揀用鋼最少的；
  3. 槽鐵：web ≥ RHS 深度（報告：與 RHS 同高），flange 和厚度 ≥ 組件所設定材料的 flange 和厚度，揀用鋼最少的；
  4. 頂帽槽（System 3）：深、闊 ≥ RHS 尺寸，厚度 ≥ 組件所設定材料的厚度，揀用鋼最少的。
  用鋼一樣時按編號。找不到合用的材料 → 傳回 None，計價頁顯示報告要求的尺寸。

RHS 和頂帽槽的尺寸由材料「規格」讀取，格式「深 × 闊 × 厚mm」，例如 101×43×3.0mm；
槽鐵沿用 Partition 的格式「邊 × 底 × 邊 × 厚mm」，例如 50×101×50×0.6mm（flange 50、web 101）。
"""
import re
from dataclasses import dataclass
from decimal import Decimal

from .partition import parse_channel

DEFAULT_SPACING = Decimal("1.22")      # RHS 最大間距 1220mm c/c

_NUM = r"(\d+(?:\.\d+)?)"
_SEP = r"\s*[×xX*]\s*"
# 前面不可以緊接數字或乘號，避免把槽鐵的「邊×底×邊×厚」當成三個數字
RHS_SPEC = re.compile(r"(?<![\d.×xX*])" + _NUM + _SEP + _NUM + _SEP + _NUM + r"\s*mm")


def _n(d):
    return f"{Decimal(d).normalize():f}"


@dataclass(frozen=True)
class BoxSize:
    """RHS 或頂帽槽的尺寸（mm）。"""
    depth: Decimal
    width: Decimal
    thickness: Decimal

    @property
    def steel(self):
        """用鋼量指標（截面周長 × 厚度）。"""
        return 2 * (self.depth + self.width) * self.thickness

    def label(self):
        return f"{_n(self.depth)}×{_n(self.width)}×{_n(self.thickness)}mm"


def parse_box(spec):
    """由規格文字讀出「深 × 闊 × 厚mm」；讀不到傳回 None。"""
    m = RHS_SPEC.search(spec or "")
    if not m:
        return None
    d, w, t = (Decimal(x) for x in m.groups())
    if min(d, w, t) <= 0:
        return None
    return BoxSize(depth=d, width=w, thickness=t)


@dataclass(frozen=True)
class SpanRule:
    max_span_mm: int
    min_z_mm3: int | None
    depth: Decimal
    width: Decimal
    thickness: Decimal

    @property
    def size(self):
        return BoxSize(self.depth, self.width, self.thickness)

    def label(self):
        z = f"（Z ≥ {self.min_z_mm3} mm³）" if self.min_z_mm3 else ""
        return self.size.label() + z


def rule_for(rules, span_mm):
    """跨度上限 ≥ 跨度的最小一行；超出表的範圍傳回 None。"""
    ok = [r for r in rules if r.max_span_mm >= span_mm]
    return min(ok, key=lambda r: r.max_span_mm) if ok else None


def span_options(rules):
    return sorted({r.max_span_mm for r in rules})


def _lightest(candidates):
    """candidates：[(用鋼量, 編號, 材料)] → 用鋼最少的材料；沒有就 None。"""
    if not candidates:
        return None
    candidates.sort(key=lambda c: (c[0], c[1]))
    return candidates[0][2]


def pick_rhs(rule, materials):
    """深、闊、厚都 ≥ 表內尺寸的 RHS 中最輕的。"""
    need = rule.size
    found = []
    for m in materials:
        s = parse_box(m.spec)
        if s and s.depth >= need.depth and s.width >= need.width and s.thickness >= need.thickness:
            found.append((s.steel, m.code, m))
    return _lightest(found)


def pick_channel(depth, minimum, materials):
    """web ≥ RHS 深度，flange 和厚度 ≥ minimum（ChannelSize 或 None）的槽鐵中最輕的。"""
    found = []
    for m in materials:
        s = parse_channel(m.spec)
        if s is None or s.web < depth:
            continue
        if minimum is not None and (s.flange < minimum.flange or s.thickness < minimum.thickness):
            continue
        found.append((s.steel, m.code, m))
    return _lightest(found)


def pick_tophat(rule, min_thickness, materials):
    """深、闊 ≥ RHS 尺寸，厚度 ≥ min_thickness 的頂帽槽中最輕的。"""
    need = rule.size
    found = []
    for m in materials:
        s = parse_box(m.spec)
        if s is None or s.depth < need.depth or s.width < need.width:
            continue
        if min_thickness is not None and s.thickness < min_thickness:
            continue
        found.append((s.steel, m.code, m))
    return _lightest(found)
