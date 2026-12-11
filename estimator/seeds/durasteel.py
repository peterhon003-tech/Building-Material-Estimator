"""Durasteel Enclosure（Ceiling 和 Gas Pipe，1 / 2 / 4 小時）的初始配方和所需材料。

來源：RED 評估報告 R22M15-1A（Intumex，2023-02-27，有效至 2028-02-26，BS 476: Part 20）
      Easy Smart 圖則 F.R.R. -/60/60 & -/120/120（16-05-2024）、-/240/240（12-08-2024）
      Intumex 圖則 1003/23-P（報告附錄 p.18–41）

報告的要求（p.11–12、p.18 材料表）：
  板        6mm Durasteel
  角鐵      50×50×3mm；M5.5 自攻螺絲 @200mm
  岩棉      140kg/m³：60 分鐘 50mm（可單層）、120 分鐘 80mm（2 × 40）、240 分鐘 100mm（2 × 50）
  吊桿      最大應力 60 分鐘 15、120 分鐘 10、240 分鐘 6 N/mm²（圖則：M10、M12、未寫尺寸）
  膨脹螺栓  M10 @ 最大 500mm（Easy Smart 圖則）

計價只輸入總面積，所以角鐵、吊桿、螺栓的每 m² 數量按「典型尺寸」推算（可在系統管理修改）：
  吊架沿長度每 1200mm 一組（Easy Smart 圖則第 5 項；報告 Steel Frame Arrangement Two）

  Ceiling：一塊平面夾在兩幅牆之間（報告圖 1.4 / 4.4「1-sided」），預設闊 1m
    板接縫角鐵    板長 2.4m，每 2.4m 一條：1 ÷ 2.4 = 0.417 m/m²（闊 ≤1.2m 沒有縱向接縫）
    連牆角鐵      兩邊各一條：2 ÷ 闊 = 2.0 m/m²
    吊架、吊桿    闊 ≤1.5m 不用（報告圖 1.4）；闊 >1.5m 每排加（闊 ÷ 1.5 進位 − 1）支
    螺絲 @200mm   板接縫角鐵兩行 0.417 × 2 ÷ 0.2 = 4.2 + 連牆角鐵一行 2.0 ÷ 0.2 = 10.0 → 14.2 粒/m²
    膨脹螺栓      連牆角鐵 @500mm：2.0 ÷ 0.5 = 4.0 粒/m²

  Gas Pipe：400 × 400、4 面包（手稿：10m 長 = 16 m² 板、40m 四角角鐵）
    周長 1.6m
    四角角鐵      4 ÷ 1.6 = 2.5 m/m²
    角鐵框        每 1.2m 一圈（周長 1.6m）：1 ÷ 1.2 = 0.833 m/m²
    托架角鐵      每 1.2m 一條，長約 0.5m（闊 + 100mm）：0.5 ÷ 1.2 ÷ 1.6 = 0.260 m/m²
                  （報告 p.37 表：圍封 300–550mm 用 50×50×6mm）
    吊桿          每 1.2m 兩支：2 ÷ 1.2 ÷ 1.6 = 1.042 支/m²
                  尺寸按報告 p.37 表（圍封 ≤450mm）：2 小時 M8、4 小時 M10（1 小時沒有表，用 2 小時的 M8）
    螺絲 @200mm   四角角鐵兩行 2.5 × 2 ÷ 0.2 = 25.0 + 角鐵框兩行 0.833 × 2 ÷ 0.2 = 8.3 → 33.3 粒/m²
    膨脹螺栓      每支吊桿 1 粒：1.042 粒/m²

角鐵的每 m² 數量以「米」記在「每 m² 固定數量」，公式再除以材料每支長度（涵蓋量），
所以供應商角鐵長度改變（例如 6m），只要在「材料」修改每單位涵蓋量即可。

seed_data 啟動時：先建立未有的材料（不設價錢，價錢顯示「待定」，請用 Excel 匯入），再建立未有的系統。
已存在的材料和系統一律不覆蓋。
"""
REPORT = "R22M15-1A"
WASTE = "10"
BOARD_SHEET_M2 = "2.88"      # 1200 × 2400mm
STEEL_LENGTH_M = "2.44"      # 8 尺（同現有角鐵；如不同請在材料修改）
ROCKWOOL_PC_M2 = "0.72"      # 1200 × 600mm
PER_METRE = "每平方米數量 / 涵蓋量 * (1 + 損耗 / 100)"   # 每 m² 米數 → 每 m² 支數

DRAWING_1_2 = "Easy Smart F.R.R. -/60/60 & -/120/120 Durasteel Enclosure System (16-05-2024)"
DRAWING_4 = "Easy Smart F.R.R. -/240/240 Durasteel Enclosure System (12-08-2024)"

# ---------- 所需材料（未有才建立，不設價錢） ----------
# (編號, 名稱, 規格, 類別, 單位, 每單位涵蓋量, 英文名稱, 英文規格)
MATERIALS = [
    ("DURA-6.0", "Durasteel Panel", "6mm (1200×2400mm)", "BOARD", "件", BOARD_SHEET_M2,
     "Durasteel Panel", "6mm (1200×2400mm)"),
    ("AG-50x50x3.0", "G.I. 角鐵", "50×50×3.0mm × 8尺", "ANGLE", "支", STEEL_LENGTH_M,
     "G.I. angle", "50×50×3.0mm × 8 ft"),
    ("AG-50x50x6.0", "G.I. 角鐵", "50×50×6.0mm × 8尺", "ANGLE", "支", STEEL_LENGTH_M,
     "G.I. angle", "50×50×6.0mm × 8 ft"),
    ("RW-140-40", "岩棉 140kg/m³", "40mm 140kg/m³ (1200×600)", "ROCKWOOL", "件", ROCKWOOL_PC_M2,
     "Mineral wool 140kg/m³", "40mm 140kg/m³ (1200×600)"),
    ("RW-140-50", "岩棉 140kg/m³", "50mm 140kg/m³ (1200×600)", "ROCKWOOL", "件", ROCKWOOL_PC_M2,
     "Mineral wool 140kg/m³", "50mm 140kg/m³ (1200×600)"),
    ("FX-M5.5-SCREW", "M5.5 自攻螺絲", "鋼", "FIXING", "粒", "1", "M5.5 self-tapping screw", "steel"),
    ("FX-M10-ANCHOR", "M10 膨脹螺栓", "全鋼", "FIXING", "粒", "1", "M10 expansion anchor", "all-steel"),
    ("FX-M8-ROD", "M8 吊桿", "螺絲牙棒，長度按現場", "FIXING", "支", "1", "M8 drop rod",
     "threaded rod, length to suit site"),
    ("FX-M10-ROD", "M10 吊桿", "螺絲牙棒，長度按現場", "FIXING", "支", "1", "M10 drop rod",
     "threaded rod, length to suit site"),
    ("FX-M12-ROD", "M12 吊桿", "螺絲牙棒，長度按現場", "FIXING", "支", "1", "M12 drop rod",
     "threaded rod, length to suit site"),
]
for _h in (1, 2, 4):
    MATERIALS.append((f"LB-ENCL-{_h}", "Enclosure 安裝單價", f"{_h} 小時 Ceiling", "LABOUR", "m²", "1",
                      "Enclosure installation price", f"{_h} hr Ceiling"))
    MATERIALS.append((f"LB-ENCL-{_h}-G", "Enclosure 安裝單價", f"{_h} 小時 Gas Pipe", "LABOUR", "m²", "1",
                      "Enclosure installation price", f"{_h} hr Gas Pipe"))

# ---------- 每個耐火時間的分別 ----------
# 岩棉：(材料編號, 層數, 備註, 英文備註)
WOOL = {
    1: ("RW-140-50", 1, "報告：50mm × 140kg/m³，可以單層", "Report: 50mm × 140kg/m³, single layer allowed"),
    2: ("RW-140-40", 2, "報告：80mm × 140kg/m³，用 2 × 40mm，接縫錯開",
        "Report: 80mm × 140kg/m³, 2 × 40mm with staggered joints"),
    4: ("RW-140-50", 2, "報告：100mm × 140kg/m³，用 2 × 50mm，接縫錯開",
        "Report: 100mm × 140kg/m³, 2 × 50mm with staggered joints"),
}
STRESS = {1: 15, 2: 10, 4: 6}            # 吊桿最大應力 N/mm²（報告 p.12）
# Ceiling 吊桿：Easy Smart 圖則（240 分鐘圖則沒有寫尺寸）
CEILING_ROD = {1: "FX-M10-ROD", 2: "FX-M12-ROD", 4: "FX-M12-ROD"}
# Gas Pipe 吊桿：報告 p.37 表（圍封 ≤450mm）
GAS_ROD = {1: "FX-M8-ROD", 2: "FX-M8-ROD", 4: "FX-M10-ROD"}
FRR = {1: "-/60/60", 2: "-/120/120", 4: "-/240/240"}
THICKNESS = {1: 69, 2: 69, 4: 106}       # 圖則所寫（120 分鐘岩棉較厚，69mm 請核對）


def _rod_note(code, hours, extra, extra_en, confirm=False):
    size = code.split("-")[1]
    zh = f"{size}，最大應力 {STRESS[hours]} N/mm²；{extra}"
    en = f"{size}, max. stress {STRESS[hours]} N/mm²; {extra_en}"
    if confirm:
        zh += "；240 分鐘圖則未寫尺寸，請確認"
        en += "; size not shown on the 240-min drawing, please confirm"
    return zh, en


# 元組：(圖例編號, 項目, 英文項目, 材料編號, 計算方式, 層數, 間距 m, 每 m² 固定數量, 損耗 %, 備註, 英文備註, 自訂公式)
def _ceiling(hours):
    wool, layers, wnote, wnote_en = WOOL[hours]
    rod_zh, rod_en = _rod_note(CEILING_ROD[hours], hours,
                               "闊 ≤1.5m 不用；闊 >1.5m 每 1.2m 一排，每 m² = 每排支數 ÷ 1.2 ÷ 闊",
                               "not needed up to 1.5m wide; over 1.5m one row every 1.2m, "
                               "per m² = rods per row ÷ 1.2 ÷ width", confirm=hours == 4)
    return [
        (1, "Durasteel 板", "Durasteel board", "DURA-6.0", "AREA", 1, None, None, WASTE,
         "6mm，1 層", "6mm, 1 layer", ""),
        (2, "G.I. 角鐵（板接縫）", "G.I. steel angle (board joints)", "AG-50x50x3.0", "FIXED", 1, None, "0.4167",
         WASTE, "每 m² 0.417m：板長 2.4m，每 2.4m 一條（闊 ≤1.2m 沒有縱向接縫）",
         "0.417 m per m²: one at each 2.4m board joint (no long joints up to 1.2m wide)", PER_METRE),
        (3, "連牆角鐵", "G.I. steel angle connect to wall", "AG-50x50x3.0", "FIXED", 1, None, "2.0", WASTE,
         "每 m² 2.0m：兩邊連牆，2 ÷ 闊 1m（預設闊 1m）",
         "2.0 m per m²: both walls, 2 ÷ 1m width (default width 1m)", PER_METRE),
        (4, "連板角鐵（吊架）", "G.I. steel angle to board connection (hanger)", "AG-50x50x3.0", "FIXED", 1, None,
         "0", WASTE, "闊 ≤1.5m 不用吊架；闊 >1.5m 每 1.2m 一排，按現場修改（每 m² 米數）",
         "No hanger up to 1.5m wide; over 1.5m one row every 1.2m, enter metres per m²", PER_METRE),
        (5, "吊桿", "Drop rod", CEILING_ROD[hours], "FIXED", 1, None, "0", "0", rod_zh, rod_en, ""),
        (6, "岩棉", "Mineral wool", wool, "AREA", layers, None, None, WASTE, wnote, wnote_en, ""),
        (7, "M5.5 自攻螺絲", "M5.5 self-tapping screw", "FX-M5.5-SCREW", "FIXED", 1, None, "14.2", "0",
         "@200mm：板接縫角鐵兩行 4.2 + 連牆角鐵一行 10.0 = 14.2 粒/m²",
         "@200mm: board joint angle 2 rows 4.2 + wall angle 1 row 10.0 = 14.2 nos/m²", ""),
        (8, "M10 膨脹螺栓", "M10 expansion anchor", "FX-M10-ANCHOR", "FIXED", 1, None, "4.0", "0",
         "連牆角鐵 @500mm：2.0 ÷ 0.5 = 4.0 粒/m²（有吊桿時每支另加 1 粒）",
         "Wall angle @500mm: 2.0 ÷ 0.5 = 4.0 nos/m² (plus 1 per drop rod)", ""),
        (9, "安裝人工", "Installation labour", f"LB-ENCL-{hours}", "FIXED", 1, None, "1", "0", "", "", ""),
    ]


def _gas_pipe(hours):
    wool, layers, wnote, wnote_en = WOOL[hours]
    rod_zh, rod_en = _rod_note(GAS_ROD[hours], hours, "每 1.2m 兩支：2 ÷ 1.2 ÷ 1.6 = 1.042 支/m²；長度按現場",
                               "2 every 1.2m: 2 ÷ 1.2 ÷ 1.6 = 1.042 nos/m²; length to suit site")
    rod_zh += "（報告 p.37 表）"
    rod_en += " (report p.37 table)"
    return [
        (1, "Durasteel 板", "Durasteel board", "DURA-6.0", "AREA", 1, None, None, WASTE,
         "6mm，1 層", "6mm, 1 layer", ""),
        (2, "G.I. 角鐵（四角）", "G.I. steel angle (corners)", "AG-50x50x3.0", "FIXED", 1, None, "2.5", WASTE,
         "每 m² 2.5m：四角各一條，4 ÷ 周長 1.6m（預設 400×400，4 面包）",
         "2.5 m per m²: 4 corners, 4 ÷ 1.6m perimeter (default 400×400, 4-sided)", PER_METRE),
        (3, "連板角鐵（角鐵框）", "G.I. steel angle to board connection (frame)", "AG-50x50x3.0", "FIXED", 1, None,
         "0.8333", WASTE, "每 m² 0.833m：每 1.2m 一圈，1 ÷ 1.2",
         "0.833 m per m²: one frame every 1.2m, 1 ÷ 1.2", PER_METRE),
        (4, "托架角鐵", "Steel cradle angle", "AG-50x50x6.0", "FIXED", 1, None, "0.2604", WASTE,
         "每 m² 0.26m：每 1.2m 一條，長約 0.5m；報告 p.37 表：圍封 300–550mm 用 50×50×6",
         "0.26 m per m²: one 0.5m cradle every 1.2m; report p.37: 50×50×6 for 300–550mm", PER_METRE),
        (5, "吊桿", "Drop rod", GAS_ROD[hours], "FIXED", 1, None, "1.0417", "0", rod_zh, rod_en, ""),
        (6, "岩棉", "Mineral wool", wool, "AREA", layers, None, None, WASTE, wnote, wnote_en, ""),
        (7, "M5.5 自攻螺絲", "M5.5 self-tapping screw", "FX-M5.5-SCREW", "FIXED", 1, None, "33.3", "0",
         "@200mm：四角角鐵兩行 25.0 + 角鐵框兩行 8.3 = 33.3 粒/m²",
         "@200mm: corner angles 2 rows 25.0 + frames 2 rows 8.3 = 33.3 nos/m²", ""),
        (8, "M10 膨脹螺栓（吊桿）", "M10 expansion anchor (drop rod)", "FX-M10-ANCHOR", "FIXED", 1, None,
         "1.0417", "0", "每支吊桿 1 粒", "1 per drop rod", ""),
        (9, "安裝人工", "Installation labour", f"LB-ENCL-{hours}-G", "FIXED", 1, None, "1", "0", "", "", ""),
    ]


CEILING_NOTES = ("Durasteel 天花：一塊平面夾在兩幅牆之間（報告 1-sided）。預設闊 1m；角鐵、吊桿、螺栓按闊度推算，"
                 "闊度不同請在系統管理或臨時調整修改。")
GAS_NOTES = ("Durasteel 煤氣喉圍封。預設 400×400、4 面包；角鐵、吊桿、螺絲按這個尺寸推算，"
             "尺寸不同請在系統管理或臨時調整修改。鐵料尺寸見報告 p.37 表。")


def _system(system_type, hours, components, notes):
    return {"brand": "DURASTEEL", "system_type": system_type, "fire_rating_hours": hours,
            "frr_label": FRR[hours], "report_no": REPORT,
            "drawing_ref": DRAWING_4 if hours == 4 else DRAWING_1_2,
            "overall_thickness_mm": THICKNESS[hours], "notes": notes, "components": components}


CEILING, GAS_PIPE = 1, 3
DURASTEEL = ([_system(CEILING, h, _ceiling(h), CEILING_NOTES) for h in (1, 2, 4)]
             + [_system(GAS_PIPE, h, _gas_pipe(h), GAS_NOTES) for h in (1, 2, 4)])


def required_codes(spec):
    return sorted({c[3] for c in spec["components"]})
