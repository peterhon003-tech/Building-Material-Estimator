"""Durasteel 自承式風管（4 面，1 / 2 / 4 小時，Duct A 火在外 / Duct B 火在內）的初始配方和所需材料。

來源：FSRG 評估報告 FSRG 2025/004/001（2025-05-09，覆核日期 2030-05-09，BS 476: Part 24）
      圖則 PK-C200938-01（報告 p.16）、PK-SSSEVD-01（2011-07-07，只作參考；報告 §5：文字優先於圖則）

報告的要求（§2、§4、§7）：
  系統  板（Durasteel）  岩棉 Duct A（火在外）       岩棉 Duct B（火在內）       穩定 / 完整 / 隔熱（分鐘）
  1     6mm             1 × 30mm × 60kg/m³          1 × 50mm × 60kg/m³          120 / 120 / 60   → 1 小時
  2     6mm             1 × 50mm × 60kg/m³          2 × 40mm × 140kg/m³ *       120 / 120 / 120  → 2 小時
  3     9.5mm           2 × 40mm × 140kg/m³ *       3 × 40mm × 140kg/m³ **      240 / 240 / 240  → 4 小時
  *  報告另一選擇 1 × 90mm × 165kg/m³（可在計價頁「調整」替換材料）
  ** §2、§4.1 寫 2 × 50mm，§7 結論及 2011 圖則寫 3 × 40mm；決定（2026-12-28）用 3 × 40mm（較厚）

  框架    50×50×3mm 鋼角鐵焊接，在四角及所有接口（§4.2；圖則寫 40×40×3，以報告文字為準）
  接口    風管段接口：兩段的角鐵法蘭用 M8 螺栓（圖則 @300）或點焊 @150 連接；
          闊 ≤2400 而且 高 ≤1200：可改用 100 × 3mm 扁鐵，焊在四角角鐵上（§4.2）
          縱向板接口：100 × 3mm 扁鐵（圖則 ⑧）
  螺絲    M5.5 自攻螺絲 @200mm（板鎖角鐵、法蘭、扁鐵，接口兩邊）
  岩棉    外包；2.5mm 碰焊岩棉釘 + 38mm 彈簧墊圈，最大 400 × 400，頂底面離每條縱向角 50mm 加一行（§4.3）；
          接口位 130mm、吊架位 150mm 闊的岩棉蓋縫條（Conlit 膠，膠水不計）；多層時接縫錯開 300mm
  吊架    最大 1500mm 一組；吊桿最大應力 1 / 2 / 4 小時 16 / 10 / 6 N/mm²；
          膨脹螺栓最大應力 20 / 14.1 / 8 N/mm²，入石屎最少 50 / 50 / 65mm（§4.4）
          闊 >1500：每個吊架位置加一支穿過風管的吊桿（中間）；闊 >3000：加兩支或以上，相距 ≤1500（§4.4、§6.4）
  尺寸    闊 ≤15000、高 ≤3000（§4.4）

計價頁揀闊度範圍、高度範圍和火向（Duct A / B），再輸入板面積（m²）。各材料的每 m² 數量用自訂公式按範圍的
上限尺寸計（變數 風管闊、風管高、周長、縱向接口、內部吊桿、細風管，見 estimator/vent_duct.py）。
板 1200 × 2400，長邊沿風管：風管段 / 橫向接口每 2.4m；縱向接口每面每 1.2m 一條。
quantities() 用同一套計法（每 m 風管）給計算書 PDF 和測試。

決定（2026-12-28）：一個系統加火向選擇（只有岩棉和岩棉蓋縫條分 A / B）；闊度範圍至 15000。
決定（2026-12-29）：
  加固鋼槽（§6.4）：闊 >1500 的風管，頂面和底面加 100×50 熱軋槽鋼（10kg/m），沿長度和橫跨闊度都 @1500。
  吊桿和膨脹螺栓：按風管重量和應力上限自動揀尺寸（estimator/duct_supports.py；組件「按重量揀尺寸」）。
  配方預設 M10 / M12 只在未能計算時使用。

不計（已決定不計，計算書有列出）：穿牆位（Durasteel 圍邊條、角鐵、M8 膨脹螺栓 @400、岩棉填塞）、
Conlit 膠、內部吊桿穿板位的防火膠和 100 × 100 × 3 墊片、垂直風管、3 / 2 / 1 面風管。

seed_data 啟動時：先建立未有的材料（不設價錢，請用 Excel 匯入），再建立未有的系統。已存在的一律不覆蓋。
"""
from estimator.vent_duct import internal_rods, is_small, long_joints as joint_lines

REPORT = "FSRG 2025/004/001"
DRAWING = "PK-C200938-01 (FSRG 2025/004/001 p.16); PK-SSSEVD-01"
WASTE = "10"
STEEL_LENGTH_M = "2.44"       # 8 尺（同現有角鐵）
BOARD_SHEET_M2 = "2.88"       # 1200 × 2400
ROCKWOOL_PC_M2 = "0.72"       # 1200 × 600

PANEL = 1.2           # 板闊（縱向接口）(m)
SECTION = 2.4         # 板長 = 風管段長 = 橫向接口間距 (m)
HANGER = 1.5          # 吊架間距 (m)
SCREW = 0.2           # M5.5 螺絲間距 (m)
BOLT = 0.3            # M8 螺栓間距（法蘭）(m)
PIN_GRID = 0.4        # 岩棉釘網格 (m)
STRIP_JOINT = 0.13    # 接口位岩棉蓋縫條闊 (m)
STRIP_HANGER = 0.15   # 吊架位岩棉蓋縫條闊 (m)
BEARER_EXTRA = 0.2    # 承托角鐵比風管外闊長 (m)
CHANNEL = 1.5         # 加固鋼槽間距，兩個方向 (m)（§6.4）
CHANNEL_FROM = 1.5    # 闊度超過這個數才加鋼槽 (m)

BOARD = {1: ("DURA-6.0", 0.006), 2: ("DURA-6.0", 0.006), 4: ("DURA-9.5", 0.0095)}
FRR = {1: "120/120/60", 2: "120/120/120", 4: "240/240/240"}
# 岩棉：(時數, 火向) → (材料, 層數, 每層厚 m, 文字)
WOOL = {
    (1, "A"): ("RW-60-30", 1, 0.03, "1 × 30mm × 60kg/m³"),
    (1, "B"): ("RW-60-50", 1, 0.05, "1 × 50mm × 60kg/m³"),
    (2, "A"): ("RW-60-50", 1, 0.05, "1 × 50mm × 60kg/m³"),
    (2, "B"): ("RW-140-40", 2, 0.04, "2 × 40mm × 140kg/m³（或 1 × 90mm × 165kg/m³）"),
    (4, "A"): ("RW-140-40", 2, 0.04, "2 × 40mm × 140kg/m³（或 1 × 90mm × 165kg/m³）"),
    (4, "B"): ("RW-140-40", 3, 0.04, "3 × 40mm × 140kg/m³"),
}
WOOL_EN = {
    (1, "A"): "1 × 30mm × 60kg/m³", (1, "B"): "1 × 50mm × 60kg/m³", (2, "A"): "1 × 50mm × 60kg/m³",
    (2, "B"): "2 × 40mm × 140kg/m³ (or 1 × 90mm × 165kg/m³)",
    (4, "A"): "2 × 40mm × 140kg/m³ (or 1 × 90mm × 165kg/m³)", (4, "B"): "3 × 40mm × 140kg/m³",
}
ROD = {1: "FX-M10-ROD", 2: "FX-M10-ROD", 4: "FX-M12-ROD"}          # 預設；計價時按重量自動揀（duct_supports）
ANCHOR = {1: "FX-M10-ANCHOR", 2: "FX-M10-ANCHOR", 4: "FX-M12-ANCHOR"}
ROD_STRESS = {1: 16, 2: 10, 4: 6}
ANCHOR_STRESS = {1: "20", 2: "14.1", 4: "8"}
EMBED = {1: 50, 2: 50, 4: 65}

VENT_DUCT = 8


def wool_total(hours, side):
    _, layers, t, _ = WOOL[(hours, side)]
    return layers * t


def wool_extra(hours, side):
    """岩棉面積（每 m 風管）= 層數 × 周長 + 這個常數。每層按板外（加內層岩棉）尺寸，上下面蓋過兩邊。"""
    b = BOARD[hours][1]
    _, layers, t, _ = WOOL[(hours, side)]
    extra, below = 0.0, 0.0
    for _ in range(layers):
        # 2 × (闊 + 2b + 2·below + 2t) + 2 × (高 + 2b + 2·below) − 周長
        extra += 2 * (2 * b + 2 * below + 2 * t) + 2 * (2 * b + 2 * below)
        below += t
    return extra


def outer_extra(hours, side):
    """岩棉外周長 − 內周長。"""
    return 8 * (BOARD[hours][1] + wool_total(hours, side))


def bearer_extra(hours):
    """承托角鐵長 − 風管內闊（按較厚的 Duct B 岩棉）。"""
    return 2 * (BOARD[hours][1] + max(wool_total(hours, "A"), wool_total(hours, "B"))) + BEARER_EXTRA


def quantities(width, height, hours, side):
    """每 m 風管（闊 × 高，m）的材料數量。"""
    w, h = width, height
    p = 2 * (w + h)
    b = BOARD[hours][1]
    small = is_small(round(w * 1000), round(h * 1000))
    lines = joint_lines(round(w * 1000), round(h * 1000), round(PANEL * 1000))
    inner = internal_rods(round(w * 1000))
    rods = 2 + inner
    _, layers, _, _ = WOOL[(hours, side)]
    # 加固鋼槽（闊 >1500）：頂底兩面；橫向每 1.5m 一條（長 = 闊），縱向每面 ⌈闊 ÷ 1.5⌉ − 1 條（= 內部吊桿數）
    channels = 2 * w / CHANNEL + 2 * inner if w > CHANNEL_FROM + 1e-9 else 0.0
    return {
        "perimeter": p,
        "board": p,
        "corner_angle": 4.0,
        "flange_angle": 0.0 if small else 2 * p / SECTION,
        "joint_flat": p / SECTION if small else 0.0,
        "long_flat": float(lines),
        "screws": 8 / SCREW + 2 * p / SCREW / SECTION + 2 * lines / SCREW,
        "bolts": 0.0 if small else p / BOLT / SECTION,
        "wool": layers * p + wool_extra(hours, side),
        "wool_strips": (STRIP_JOINT / SECTION + STRIP_HANGER / HANGER) * (p + outer_extra(hours, side)),
        "pins": (1 / PIN_GRID ** 2) * (p + 8 * b) + 4 / PIN_GRID,
        "rods": rods / HANGER,
        "anchors": rods / HANGER,
        "bearer": (w + bearer_extra(hours)) / HANGER,
        "channels": channels,
        "long_lines": lines,
        "internal_rods": rods - 2,
        "small": small,
    }


def rates(width, height, hours, side):
    """每 m² 板面積的數量（未除每單位涵蓋量、未計損耗）。"""
    q = quantities(width, height, hours, side)
    skip = ("perimeter", "board", "long_lines", "internal_rods", "small")
    return {k: v / q["board"] for k, v in q.items() if k not in skip}


# ---------- 所需材料（未有才建立，不設價錢） ----------
# (編號, 名稱, 規格, 類別, 單位, 每單位涵蓋量, 英文名稱, 英文規格)
MATERIALS = [
    ("DURA-6.0", "Durasteel Panel", "6mm (1200×2400mm)", "BOARD", "件", BOARD_SHEET_M2,
     "Durasteel Panel", "6mm (1200×2400mm)"),
    ("DURA-9.5", "Durasteel Panel", "9.5mm (1200×2400mm)", "BOARD", "件", BOARD_SHEET_M2,
     "Durasteel Panel", "9.5mm (1200×2400mm)"),
    ("AG-50x50x3.0", "G.I. 角鐵", "50×50×3.0mm × 8尺", "ANGLE", "支", STEEL_LENGTH_M,
     "G.I. angle", "50×50×3.0mm × 8 ft"),
    ("AG-50x50x6.0", "G.I. 角鐵", "50×50×6.0mm × 8尺", "ANGLE", "支", STEEL_LENGTH_M,
     "G.I. angle", "50×50×6.0mm × 8 ft"),
    ("FL-100x3.0", "鋼扁鐵", "100×3mm × 8尺", "ANGLE", "支", STEEL_LENGTH_M,
     "Steel flat bar", "100×3mm × 8 ft"),
    ("RW-60-30", "岩棉 60kg/m³", "30mm 60kg/m³ (1200×600)", "ROCKWOOL", "件", ROCKWOOL_PC_M2,
     "Mineral wool 60kg/m³", "30mm 60kg/m³ (1200×600)"),
    ("RW-60-50", "岩棉 60kg/m³", "50mm 60kg/m³ (1200×600)", "ROCKWOOL", "件", ROCKWOOL_PC_M2,
     "Mineral wool 60kg/m³", "50mm 60kg/m³ (1200×600)"),
    ("RW-140-40", "岩棉 140kg/m³", "40mm 140kg/m³ (1200×600)", "ROCKWOOL", "件", ROCKWOOL_PC_M2,
     "Mineral wool 140kg/m³", "40mm 140kg/m³ (1200×600)"),
    ("FX-M5.5-SCREW", "M5.5 自攻螺絲", "鋼", "FIXING", "粒", "1", "M5.5 self-tapping screw", "steel"),
    ("FX-M8-BOLT", "M8 螺栓連螺母", "鋼", "FIXING", "套", "1", "M8 bolt and nut", "steel"),
    ("FX-WOOL-PIN", "岩棉釘連墊圈", "鋼釘 + 38mm 彈簧墊圈", "FIXING", "套", "1",
     "Insulation pin with washer", "steel pin + 38mm spring washer"),
    ("FX-M10-ROD", "M10 吊桿", "螺絲牙棒，長度按現場", "FIXING", "支", "1", "M10 drop rod",
     "threaded rod, length to suit site"),
    ("FX-M12-ROD", "M12 吊桿", "螺絲牙棒，長度按現場", "FIXING", "支", "1", "M12 drop rod",
     "threaded rod, length to suit site"),
    ("FX-M10-ANCHOR", "M10 膨脹螺栓", "全鋼", "FIXING", "粒", "1", "M10 expansion anchor", "all-steel"),
    ("FX-M12-ANCHOR", "M12 膨脹螺栓", "全鋼", "FIXING", "粒", "1", "M12 expansion anchor", "all-steel"),
    ("CH-100x50-PFC", "熱軋槽鋼", "100×50mm 10kg/m × 6m", "CHANNEL", "支", "6",
     "Hot-rolled channel", "100×50mm 10kg/m × 6m"),
]
# 按重量揀的吊桿和膨脹螺栓尺寸（M10、M12 已在上面）
ROD_SIZES = (16, 20, 24, 27, 30, 36)
for _s in ROD_SIZES:
    MATERIALS.append((f"FX-M{_s}-ROD", f"M{_s} 吊桿", "螺絲牙棒，長度按現場", "FIXING", "支", "1", f"M{_s} drop rod",
                      "threaded rod, length to suit site"))
    MATERIALS.append((f"FX-M{_s}-ANCHOR", f"M{_s} 膨脹螺栓", "全鋼", "FIXING", "粒", "1", f"M{_s} expansion anchor",
                      "all-steel"))
for _h in (1, 2, 4):
    MATERIALS.append((f"LB-DDUCT-{_h}", "Durasteel 風管安裝單價", f"{_h} 小時", "LABOUR", "m²", "1",
                      "Durasteel duct installation price", f"{_h} hr"))

PCT = " * (1 + 損耗 / 100)"


def _f(x):
    return f"{x:.4f}".rstrip("0").rstrip(".")


# 元組：(圖例編號, 項目, 英文項目, 材料編號, 計算方式, 層數, 間距 m, 每 m² 固定數量, 損耗 %, 備註, 英文備註,
#        自訂公式, 火向, 按重量揀尺寸)
def _components(hours):
    board, b = BOARD[hours]

    def fx(item, zh, en, code, waste, note, note_en, text, side="", layers=1, auto=""):
        return (item, zh, en, code, "FIXED", layers, None, None, waste, note, note_en, text, side, auto)

    rows = [
        (1, "Durasteel 板", "Durasteel board", board, "AREA", 1, None, None, WASTE,
         f"{_f(b * 1000)}mm，1 層（1200 × 2400，長邊沿風管）", f"{_f(b * 1000)}mm, 1 layer (1200 × 2400, long side along duct)",
         "", ""),
        fx(2, "鋼角鐵（四角）", "Steel angle (corners)", "AG-50x50x3.0", WASTE,
           "50×50×3mm，四角", "50×50×3mm, 4 corners", f"4 / 周長 / 涵蓋量{PCT}"),
        fx(3, "鋼角鐵法蘭（風管段接口）", "Steel angle flange (section joints)", "AG-50x50x3.0", WASTE,
           "每 2.4m 一個接口，兩段各一圈；闊 ≤2400 而且 高 ≤1200 改用扁鐵（第 4 項）",
           "joint every 2.4m, one frame on each section; flat bar instead up to 2400 × 1200 (item 4)",
           f"2 * (1 - 細風管) / 2.4 / 涵蓋量{PCT}"),
        fx(4, "鋼扁鐵（風管段接口）", "Steel flat (section joints)", "FL-100x3.0", WASTE,
           "100 × 3mm 內法蘭，每 2.4m 一圈，焊在四角角鐵；只用於闊 ≤2400 而且 高 ≤1200",
           "100 × 3mm internal flange every 2.4m, welded to corner angles; only up to 2400 × 1200",
           f"細風管 / 2.4 / 涵蓋量{PCT}"),
        fx(5, "鋼扁鐵（縱向板接口）", "Steel flat (longitudinal joints)", "FL-100x3.0", WASTE,
           "100 × 3mm，每條縱向板接口（每面每 1.2m 一條）", "100 × 3mm on each longitudinal joint (every 1.2m per face)",
           f"縱向接口 / 周長 / 涵蓋量{PCT}"),
        fx(6, "M5.5 自攻螺絲", "M5.5 self-tapping screw", "FX-M5.5-SCREW", "0",
           "@200mm：四角每角兩行、風管段接口兩邊、縱向扁鐵兩邊",
           "@200mm: 2 rows per corner, both sides of section joints and longitudinal flats",
           f"(40 / 周長 + 10 / 2.4 + 10 * 縱向接口 / 周長){PCT}"),
        fx(7, "M8 螺栓連螺母（法蘭）", "M8 bolt and nut (flanges)", "FX-M8-BOLT", "0",
           "法蘭 @300mm（圖則）；或點焊 @150；扁鐵接口不用",
           "flanges @300mm (drawing); or stitch weld @150; not needed with flat joints",
           f"(1 - 細風管) / 0.3 / 2.4{PCT}"),
    ]
    item = 8
    for side in ("A", "B"):
        code, layers, t, text = WOOL[(hours, side)]
        label = "火在外" if side == "A" else "火在內"
        label_en = "fire outside" if side == "A" else "fire inside"
        rows.append(fx(item, f"岩棉（Duct {side}）", f"Mineral wool (Duct {side})", code, WASTE,
                       f"Duct {side}（{label}）：{text}，外包，上下面蓋過兩邊；多層接縫錯開 300mm",
                       f"Duct {side} ({label_en}): {WOOL_EN[(hours, side)]}, outside, top and bottom over the sides; "
                       "stagger joints 300mm",
                       f"(層數 * 周長 + {_f(wool_extra(hours, side))}) / 周長 / 涵蓋量{PCT}", side, layers))
        rows.append(fx(item + 1, f"岩棉蓋縫條（Duct {side}）", f"Mineral wool cover strip (Duct {side})", code, WASTE,
                       "接口位 130mm（每 2.4m）、吊架位 150mm（每 1.5m）闊，圍岩棉外周；Conlit 膠另計",
                       "130mm at joints (every 2.4m), 150mm at hangers (every 1.5m), around the outside; "
                       "Conlit glue not included",
                       f"(0.13 / 2.4 + 0.15 / 1.5) * (周長 + {_f(outer_extra(hours, side))}) / 周長 / 涵蓋量{PCT}",
                       side))
        item += 2
    rows += [
        fx(12, "岩棉釘連墊圈", "Insulation pin with washer", "FX-WOOL-PIN", "0",
           "2.5mm 碰焊釘 + 38mm 彈簧墊圈，最大 400 × 400；頂底面離縱向角 50mm 各加一行；長度按岩棉厚",
           "2.5mm stud-welded pin + 38mm spring washer, max. 400 × 400; extra row 50mm from each long corner on "
           "top and bottom; length to suit wool",
           f"(6.25 * (周長 + {_f(8 * b)}) + 10) / 周長{PCT}"),
        fx(13, "吊桿", "Drop rod", ROD[hours], "0",
           f"每 1500 一組：兩邊各 1 支 + 內部吊桿（闊 >1500）；尺寸按風管重量揀，最大應力 {ROD_STRESS[hours]} N/mm²"
           "（估價用，正式尺寸請工程師確認）；長度按現場",
           f"one set @1500: 1 each side + internal rods (width >1500); size by duct weight, max. stress "
           f"{ROD_STRESS[hours]} N/mm² (for estimating; engineer to confirm); length to suit site",
           f"(2 + 內部吊桿) / 1.5 / 周長{PCT}", auto="ROD"),
        fx(14, "膨脹螺栓（吊桿）", "Expansion anchor (drop rod)", ANCHOR[hours], "0",
           f"每支吊桿 1 粒，全鋼，與吊桿同尺寸；入石屎最少 {EMBED[hours]}mm，最大應力 {ANCHOR_STRESS[hours]} N/mm²",
           f"1 per rod, all-steel, same size as rod; min. {EMBED[hours]}mm into concrete, max. stress "
           f"{ANCHOR_STRESS[hours]} N/mm²",
           f"(2 + 內部吊桿) / 1.5 / 周長{PCT}", auto="ANCHOR"),
        fx(15, "承托角鐵（吊架）", "Hanger bearer angle", "AG-50x50x6.0", WASTE,
           "每 1500 一條，長 = 風管外闊 + 200mm；尺寸請確認（測試 FSRG 2025-011 用 50×50×6）",
           "one @1500, length = outside width + 200mm; confirm size (test FSRG 2025-011 used 50×50×6)",
           f"(風管闊 + {_f(bearer_extra(hours))}) / 1.5 / 周長 / 涵蓋量{PCT}"),
        fx(16, "加固鋼槽（特大風管）", "Stiffening channels (oversize duct)", "CH-100x50-PFC", WASTE,
           "闊 >1500：頂面和底面，沿長度和橫跨闊度都 @1500（§6.4）；100×50 熱軋槽鋼 10kg/m",
           "width >1500: top and bottom, @1500 along the length and across the width (§6.4); "
           "100×50 hot-rolled channel 10kg/m",
           f"(2 * 風管闊 / 1.5 * 最小(內部吊桿, 1) + 2 * 內部吊桿) / 周長 / 涵蓋量{PCT}"),
        (17, "安裝人工", "Installation labour", f"LB-DDUCT-{hours}", "FIXED", 1, None, "1", "0", "", "", "", "", ""),
    ]
    return rows


NOTES = ("Durasteel 自承式風管（4 面）。計價時揀闊度範圍、高度範圍和火向（Duct A 火在外 / Duct B 火在內），"
         "再輸入板面積（m²）；各材料按範圍的上限尺寸計，只有岩棉分 A / B。"
         "闊 >1500 加頂底加固鋼槽；吊桿和膨脹螺栓按風管重量揀尺寸。"
         "不包括穿牆位、Conlit 膠、內部吊桿穿板位的防火膠和墊片；不適用於垂直風管和 3 / 2 / 1 面風管。")


def _system(hours):
    thick = round(BOARD[hours][1] * 1000 + 1000 * max(wool_total(hours, "A"), wool_total(hours, "B")))
    return {"brand": "DURASTEEL", "system_type": VENT_DUCT, "fire_rating_hours": hours,
            "frr_label": FRR[hours], "report_no": REPORT, "drawing_ref": DRAWING,
            "overall_thickness_mm": thick, "notes": NOTES, "components": _components(hours)}


DURASTEEL_VENT_DUCTS = [_system(h) for h in (1, 2, 4)]


def required_codes(spec):
    return sorted({c[3] for c in spec["components"]})
