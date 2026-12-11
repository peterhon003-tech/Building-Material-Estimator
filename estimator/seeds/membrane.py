"""Ceiling Membrane（自承式天花膜）的初始配方、RHS 表和所需材料。

來源：SIRIM QAS 評估報告 2023FE0315（2023-06-28，有效至 2028-06-28），Promat 圖則 1024a/b/c/23-P
  System 1：120 分鐘，上下各 1 層 9mm PROMATECT-H + 蓋縫板條，80mm 岩棉（Table 1）
  System 2：120 分鐘，底面 2 層 9mm PROMATECT-H，80mm 岩棉鋪在板及鐵架上（Table 1）
  System 3：240 分鐘，上下各 2 層 12mm PROMATECT-H，100mm 岩棉，RHS 上加頂帽槽（Table 2）

seed_data 啟動時：先建立未有的材料（不設價錢，價錢顯示「待定」，請用 Excel 匯入），再建立未有的系統。
已存在的材料和系統一律不覆蓋。

每 m² 用量的假設（報告沒有直接寫每 m² 數量，按報告的間距推算，可在系統管理修改）：
  鐵架：RHS @1220mm → 1 ÷ 1.22 = 0.8197 m/m²；橫槽 @610mm → 1 ÷ 0.61 = 1.6393 m/m²
        System 1、2 的 RHS 兩邊各有同高槽鐵 → 2 ÷ 1.22 = 1.6393 m/m²
        System 3 沒有兩邊槽鐵，改為 RHS 上蓋頂帽槽 → 0.8197 m/m²
  周邊槽鐵和周邊 M6 膨脹螺栓：要按現場周長計（每 m² = 周長 ÷ 面積），所以列為「待定」
  蓋縫板條（System 1）：100mm 闊，RHS 和橫槽上下各一條
        → (0.8197 + 1.6393) × 2 × 0.1 = 0.4918 m² 板/m² ÷ 2.9768 = 0.1652 張
  No.8 自攻螺絲 @200mm 沿鐵架（每面板 2.459 m ÷ 0.2 = 12.3 粒）
        System 1：上下兩面 24.6 + RHS 兩邊槽鐵（每邊每 610mm 一對）5.4 = 30.0 粒/m²
        System 2：底面兩層 24.6 + 5.4 = 30.0 粒/m²
        System 3：上下各兩層共 4 層 49.2 粒/m²
  端板：每支 RHS 兩端各 1 塊 → 2 ÷ 1.22 ÷ 跨度
  端板膨脹螺栓：每塊最少 2 粒 → 4 ÷ 1.22 ÷ 跨度；
        System 1、2 跨度 > 5m、System 3 跨度 > 4m 用 M12，否則 M10
"""
REPORT = "SIRIM 2023FE0315"
WASTE = "10"
SPACING = "1.220"
STEEL_LENGTH_M = "2.44"     # 槽鐵、頂帽槽：8 尺（同現有槽鐵；如不同請在材料修改）
RHS_LENGTH_M = "6.0"        # RHS 每支長度（假設 6m，請按供應商確認）
BOARD_SHEET_M2 = "2.9768"
ROCKWOOL_PC_M2 = "0.72"

# ---------- RHS 表：(跨度上限 mm, 最少截面模數 Z mm³, 深, 闊, 厚) ----------
TABLE_1 = [
    (3500, 20500, "101", "43", "3.0"),
    (4000, 27400, "101", "67", "3.0"),
    (4500, 36500, "125", "65", "3.0"),
    (5000, 49500, "150", "69", "3.0"),
    (5500, 60000, "150", "93", "3.0"),
    (6000, 76200, "150", "76", "4.5"),
]
TABLE_2 = [
    (3500, 47500, "125", "96", "3.0"),
    (4000, 62500, "150", "99", "3.0"),
    (4500, 84000, "200", "82", "3.0"),
    (5000, 107000, "200", "122", "3.0"),
    (5500, 133000, "200", "166", "3.0"),
    (6000, 175000, "200", "143", "4.5"),
]


def _rhs_code(d, w, t):
    return f"RHS-{d}x{w}x{t}"


def _channel_code(web, t):
    return f"CH-50x{web}x50x{t}"


def _tophat_code(d, w, t):
    return f"TH-{d}x{w}x{t}"


# ---------- 所需材料（未有才建立，不設價錢） ----------
# (編號, 名稱, 規格, 類別, 單位, 每單位涵蓋量, 英文名稱, 英文規格)
MATERIALS = []
for _d, _w, _t in sorted({(d, w, t) for _, _, d, w, t in TABLE_1 + TABLE_2}, key=lambda x: (int(x[0]), int(x[1]))):
    MATERIALS.append((_rhs_code(_d, _w, _t), "RHS 方通", f"{_d}×{_w}×{_t}mm × 6m", "RHS", "支", RHS_LENGTH_M,
                      "RHS", f"{_d}×{_w}×{_t}mm × 6m"))
# 與 RHS 同高的槽鐵：System 1、2 厚 0.6mm（Table 1 的深度）；System 3 厚 1.2mm（Table 2 的深度）
for _web, _t in sorted({(d, "0.6") for _, _, d, _, _ in TABLE_1} | {(d, "1.2") for _, _, d, _, _ in TABLE_2},
                       key=lambda x: (int(x[0]), x[1])):
    MATERIALS.append((_channel_code(_web, _t), "G.I. 槽鐵", f"50×{_web}×50×{_t}mm × 8尺", "CHANNEL", "支",
                      STEEL_LENGTH_M, "G.I. channel", f"50×{_web}×50×{_t}mm × 8 ft"))
for _, _, _d, _w, _ in TABLE_2:
    MATERIALS.append((_tophat_code(_d, _w, "1.2"), "頂帽槽", f"{_d}×{_w}×1.2mm（翼最少 30mm）× 8尺", "TOPHAT", "支",
                      STEEL_LENGTH_M, "Top hat section", f"{_d}×{_w}×1.2mm (min. 30mm flanges) × 8 ft"))
MATERIALS += [
    ("PL-END-3", "RHS 端板", "最少 3mm，連 150mm RHS 短接", "FIXING", "件", "1",
     "RHS end plate", "min. 3mm, with 150mm RHS stub"),
    ("FX-M10-ANCHOR", "M10 膨脹螺栓", "全鋼", "FIXING", "粒", "1", "M10 expansion anchor", "all-steel"),
    ("FX-M12-ANCHOR", "M12 膨脹螺栓", "全鋼", "FIXING", "粒", "1", "M12 expansion anchor", "all-steel"),
    ("FX-M6-ANCHOR", "M6 膨脹螺栓", "", "FIXING", "粒", "1", "M6 expansion anchor", ""),
    ("FX-NO8-SCREW", "No.8 自攻螺絲", "鋼", "FIXING", "粒", "1", "No.8 self-tapping screw", "steel"),
    ("RW-R100-40", "TANDA 岩棉 R100", "40mm 100kg/m³ (1200×600)", "ROCKWOOL", "件", ROCKWOOL_PC_M2,
     "TANDA rockwool R100", "40mm 100kg/m³ (1200×600)"),
    ("SL-PROMASEAL-A", "PROMASEAL-A 防火膠", "", "SEALANT", "支", "1", "PROMASEAL-A sealant", ""),
    ("LB-CM-2", "天花膜安裝人工（2 小時）", "", "LABOUR", "m²", "1", "Ceiling membrane installation labour (2 hr)", ""),
    ("LB-CM-4", "天花膜安裝人工（4 小時）", "", "LABOUR", "m²", "1", "Ceiling membrane installation labour (4 hr)", ""),
]

# ---------- 配方 ----------
# (圖例編號, 項目, 英文項目, 材料編號, 計算方式, 層數, 間距 m, 每 m² 固定數量, 損耗 %, 備註, 英文備註, 自訂公式)
END_PLATES = "2 / 間距 / 跨度 * (1 + 損耗 / 100)"


def _anchors(limit_m):
    """端板膨脹螺栓：每塊端板最少 2 粒；跨度 > limit_m 用 M12，否則 M10。"""
    over = f"最小(1, 最大(0, (跨度 - {limit_m}) * 1000))"     # 跨度 > limit → 1，否則 0
    return (f"4 / 間距 / 跨度 * (1 - {over})", f"4 / 間距 / 跨度 * {over}")


def _steel(first_item, rhs, channel, side_channels, tophat, limit_m):
    """RHS、槽鐵、頂帽槽、端板和螺栓（三個系統大致相同）。"""
    m10, m12 = _anchors(limit_m)
    rows = [
        (first_item, "RHS 方通", "RHS", rhs, "RHS", 1, SPACING, None, WASTE,
         "@1220mm c/c；按跨度揀（報告 RHS 表）", "@1220mm c/c; picked by span (report RHS table)", ""),
    ]
    n = first_item + 1
    if side_channels:
        rows.append((n, "RHS 兩邊槽鐵", "Channels on RHS sides", channel, "MCHANNEL", 1, None, "1.6393", WASTE,
                     "與 RHS 同高，RHS 兩邊各一條：2 ÷ 1.22 = 1.639 m/m²",
                     "Same depth as RHS, one on each side: 2 ÷ 1.22 = 1.639 m/m²", ""))
        n += 1
    if tophat:
        rows.append((n, "頂帽槽", "Top hat section", tophat, "TOPHAT", 1, SPACING, None, WASTE,
                     "蓋在 RHS 上，深、闊與 RHS 相同：1 ÷ 1.22 = 0.820 m/m²",
                     "Over the RHS, same depth and width as RHS: 1 ÷ 1.22 = 0.820 m/m²", ""))
        n += 1
    rows += [
        (n, "橫槽", "Cross channels", channel, "MCHANNEL", 1, None, "1.6393", WASTE,
         "@610mm c/c：1 ÷ 0.61 = 1.639 m/m²", "@610mm c/c: 1 ÷ 0.61 = 1.639 m/m²", ""),
        (n + 1, "周邊槽鐵", "Perimeter channel", channel, "MCHANNEL", 1, None, None, WASTE,
         "沿牆周邊：每 m² = 周長 ÷ 面積，按現場填入", "Along the perimeter: per m² = perimeter ÷ area, "
         "enter for the site", ""),
        (n + 2, "RHS 端板", "RHS end plate", "PL-END-3", "FIXED", 1, SPACING, None, "0",
         "每支 RHS 兩端各 1 塊（RHS 同高，闊 RHS + 100mm）", "One at each end of every RHS "
         "(same depth as RHS, RHS width + 100mm)", END_PLATES),
        (n + 3, "M10 膨脹螺栓（端板）", "M10 anchor (end plate)", "FX-M10-ANCHOR", "FIXED", 1, SPACING, None, "0",
         f"每塊端板最少 2 粒；跨度 ≤ {limit_m}m", f"Min. 2 per end plate; span ≤ {limit_m}m", m10),
        (n + 4, "M12 膨脹螺栓（端板）", "M12 anchor (end plate)", "FX-M12-ANCHOR", "FIXED", 1, SPACING, None, "0",
         f"每塊端板最少 2 粒；跨度 > {limit_m}m 用 M12", f"Min. 2 per end plate; M12 for spans > {limit_m}m", m12),
        (n + 5, "M6 膨脹螺栓（周邊槽）", "M6 anchor (perimeter)", "FX-M6-ANCHOR", "FIXED", 1, None, None, "0",
         "周邊槽 @600mm c/c，按現場周長填入", "Perimeter channel @600mm c/c; enter for the site", ""),
    ]
    return rows, n + 6


def _system_1():
    rows = [
        (1, "PROMATECT-H 板", "PROMATECT-H board", "PTH-09", "AREA", 2, None, None, WASTE,
         "上下各 1 層 9mm", "1 layer of 9mm top and bottom", ""),
        (2, "蓋縫板條", "Cover strip", "PTH-09", "FIXED", 1, None, "0.1652", WASTE,
         "100mm 闊 × 9mm，RHS 和橫槽上下各一條：約 0.492 m² 板/m²",
         "100mm × 9mm above and below each RHS and channel: approx. 0.492 m² board/m²", ""),
        (3, "岩棉", "Mineral wool", "RW-R100-40", "AREA", 2, None, None, WASTE,
         "報告最少 80mm × 100kg/m³：用 2 × 40mm", "Report min. 80mm × 100kg/m³: 2 × 40mm used", ""),
    ]
    steel, n = _steel(4, _rhs_code("101", "43", "3.0"), _channel_code("101", "0.6"), True, None, 5)
    return rows + steel + _finish(n, "30.0", "上下兩面 @200mm 沿鐵架 24.6 + RHS 兩邊槽鐵 5.4 = 30.0 粒/m²",
                                  "Top and bottom @200mm along the grid 24.6 + RHS side channels 5.4 = 30.0 nos/m²",
                                  "LB-CM-2")


def _system_2():
    rows = [
        (1, "PROMATECT-H 板", "PROMATECT-H board", "PTH-09", "AREA", 2, None, None, WASTE,
         "底面 2 層 9mm，接縫錯開", "2 layers of 9mm on the underside, joints staggered", ""),
        (2, "岩棉", "Mineral wool", "RW-R100-40", "AREA", 2, None, None, WASTE,
         "報告最少 80mm × 100kg/m³，鋪在板及鐵架上：用 2 × 40mm",
         "Report min. 80mm × 100kg/m³ laid over boards and grid: 2 × 40mm used", ""),
    ]
    steel, n = _steel(3, _rhs_code("101", "43", "3.0"), _channel_code("101", "0.6"), True, None, 5)
    return rows + steel + _finish(n, "30.0", "底面兩層 @200mm 沿鐵架 24.6 + RHS 兩邊槽鐵 5.4 = 30.0 粒/m²",
                                  "Two underside layers @200mm along the grid 24.6 + RHS side channels 5.4 "
                                  "= 30.0 nos/m²", "LB-CM-2")


def _system_3():
    rows = [
        (1, "PROMATECT-H 板", "PROMATECT-H board", "PTH-12", "AREA", 4, None, None, WASTE,
         "上下各 2 層 12mm，接縫錯開", "2 layers of 12mm top and bottom, joints staggered", ""),
        (2, "岩棉", "Mineral wool", "RW-R100-50", "AREA", 2, None, None, WASTE,
         "100mm × 100kg/m³：用 2 × 50mm", "100mm × 100kg/m³: 2 × 50mm used", ""),
    ]
    steel, n = _steel(3, _rhs_code("125", "96", "3.0"), _channel_code("125", "1.2"), False,
                      _tophat_code("125", "96", "1.2"), 4)
    return rows + steel + _finish(n, "49.2", "上下各兩層共 4 層，@200mm 沿鐵架：4 × 12.3 = 49.2 粒/m²",
                                  "4 layers (2 top, 2 bottom) @200mm along the grid: 4 × 12.3 = 49.2 nos/m²",
                                  "LB-CM-4")


def _finish(n, screws, note, note_en, labour):
    return [
        (n, "No.8 自攻螺絲", "No.8 self-tapping screw", "FX-NO8-SCREW", "FIXED", 1, None, screws, "0",
         note, note_en, ""),
        (n + 1, "PROMASEAL-A 防火膠", "PROMASEAL-A sealant", "SL-PROMASEAL-A", "FIXED", 1, None, None, "0",
         "所有縫隙，每 m² 數量待定", "All gaps; quantity per m² to be confirmed", ""),
        (n + 2, "安裝人工", "Installation labour", labour, "FIXED", 1, None, "1", "0", "", "", ""),
    ]


MEMBRANES = [
    {"brand": "PROMAT", "system_type": 5, "fire_rating_hours": 2, "frr_label": "-/120/120",
     "report_no": f"{REPORT} System 1", "drawing_ref": "Promat 1024a/23-P",
     "notes": "自承式天花膜，跨度最多 6m；RHS 按跨度揀（報告 Table 1）。", "rules": TABLE_1,
     "components": _system_1()},
    {"brand": "PROMAT", "system_type": 6, "fire_rating_hours": 2, "frr_label": "-/120/120",
     "report_no": f"{REPORT} System 2", "drawing_ref": "Promat 1024b/23-P",
     "notes": "自承式天花膜，跨度最多 6m；RHS 按跨度揀（報告 Table 1）。", "rules": TABLE_1,
     "components": _system_2()},
    {"brand": "PROMAT", "system_type": 7, "fire_rating_hours": 4, "frr_label": "-/240/240",
     "report_no": f"{REPORT} System 3", "drawing_ref": "Promat 1024c/23-P",
     "notes": "自承式天花膜，跨度最多 6m；RHS 按跨度揀（報告 Table 2）。", "rules": TABLE_2,
     "components": _system_3()},
]


def required_codes(spec):
    return sorted({c[3] for c in spec["components"]})
