"""PROMATECT-H 自承式風管（4 面，2 / 4 小時）的初始配方和所需材料。

來源：FSRG 評估報告 FSRG 2024/004/001（2024-10-29，覆核日期 2029-10-28，BS 476: Part 24）
      Promat 圖則 1006/20-P（報告 p.12–28）、手稿計算（10m 長，2 / 4 小時，闊 1220 / 2440 / 3660）

報告的要求：
  板        25mm PROMATECT-H（2 小時和 4 小時相同）
  封口條    9mm × 100mm PROMATECT-H，所有板接口（§4.9、§4.10）
  角鐵      30×30×1.0mm，四個內角（§4.9）
  鋼槽      50×30×1.2mm：鋼槽框每 1220 一圈（圖例 ⑥）；闊 / 高 >1220 加格網，每格 ≤1220×1220（§4.10）
  岩棉      140kg/m³：2 小時 1 × 50mm、4 小時 2 × 50mm（§4.2、§4.3）
  螺絲      M4 × 45mm 角位 @200mm（§4.9）；板鎖鋼件、封口條兩邊 M4 @200mm
  吊架      每 1220 一組（§4.4），吊桿最大應力 2 小時 10、4 小時 6 N/mm²
  尺寸上限  闊 ≤3660、高 ≤2440（§4.10；≤1220 × 1220 見 §4.9）

計價頁揀闊度範圍和高度範圍，再輸入板面積（m²）。各材料的每 m² 數量用自訂公式按範圍的上限尺寸計
（變數 風管闊、風管高、周長、縱向接口，見 estimator/vent_duct.py），以 10m 長推算；
quantities() 用同一套計法給計算書 PDF 和測試。決定（2026-12-11）：
  - 板接口：兩個方向都每 1220（板切成 1220 × 1220 使用）
  - 縱向鋼件：用鋼槽（不分 top-hat）
  - 礦棉外層：鐵絲網（以後可改鋼帶或紮線）
  - 不計：闊 >1220 的額外吊桿、拉釘、穿牆框條及礦棉填塞（按現場另計）

seed_data 啟動時：先建立未有的材料（不設價錢，請用 Excel 匯入），再建立未有的系統。已存在的一律不覆蓋。
"""
from estimator.vent_duct import long_joints as joint_lines

REPORT = "FSRG 2024/004/001"
DRAWING = "Promat 1006/20-P (FSRG 2024/004/001 Figures 1–6)"
WASTE = "10"
STEEL_LENGTH_M = "2.44"
BOARD_SHEET_M2 = "2.9768"     # 1220 × 2440
ROCKWOOL_PC_M2 = "0.72"       # 1200 × 600

PANEL = 1.22          # 板接口、鋼槽框、格網、吊架的間距 (m)
RUN = 10.0            # 推算用的典型長度 (m)
BOARD_T = 0.025       # 板厚 (m)
WOOL_T = 0.05         # 每層岩棉厚 (m)
SCREW_PITCH = 0.2     # 螺絲間距 (m)
PINS_PER_M2 = 4       # 岩棉釘 500 × 500
FRR = {2: "120/120/120", 4: "240/240/240"}
WOOL_LAYERS = {2: 1, 4: 2}
THICKNESS = {2: 75, 4: 125}                 # 板 25 + 岩棉
ROD = {2: "FX-M10-ROD", 4: "FX-M12-ROD"}    # 暫定，請按風管重量和應力計算
ANCHOR = {2: "FX-M10-ANCHOR", 4: "FX-M12-ANCHOR"}

VENT_DUCT = 8


def quantities(width, height, hours, length=RUN):
    """一段風管（闊 × 高 × 長，m）的材料數量。手稿計算的修正版。"""
    w, h, L = width, height, length
    p = 2 * (w + h)                                   # 內周長
    frames = L / PANEL                                # 橫向接口 / 鋼槽框 / 吊架數目
    long_lines = joint_lines(round(w * 1000), round(h * 1000))
    long_joints = long_lines * L                      # 縱向接口總長
    joints = frames * p + long_joints                 # 所有板接口總長
    layers = WOOL_LAYERS[hours]
    t = WOOL_T * layers

    wool = 0.0
    ow, oh = w + 2 * BOARD_T, h + 2 * BOARD_T         # 板外尺寸
    for _ in range(layers):                           # 上下面蓋過兩邊
        wool += (2 * (ow + 2 * WOOL_T) + 2 * oh) * L
        ow += 2 * WOOL_T
        oh += 2 * WOOL_T
    hangers = frames
    return {
        "perimeter": p,
        "board": p * L,
        "cover_strip": joints * 0.1,
        "angle": 4 * L,
        "channel": joints,
        "sealant": frames * p + 2 * p + 4 * L + long_joints,
        "wool": wool,
        "corner_screws": 4 * 2 * L / SCREW_PITCH,
        "steel_screws": 2 * joints / SCREW_PITCH,
        "strip_screws": 2 * joints / SCREW_PITCH,
        "wool_pins": PINS_PER_M2 * (w + 2 * h) * L,
        "mesh": 2 * ((w + 2 * BOARD_T + 2 * t) + (h + 2 * BOARD_T + 2 * t)) * L,
        "hangers": hangers,
        "rods": 2 * hangers,
        "bearer": hangers * (w + 2 * (BOARD_T + t) + 0.2),
        "anchors": 2 * hangers,
        "long_lines": long_lines,
        "frames": frames,
    }


def rates(width, height, hours):
    """每 m² 板面積的數量。"""
    q = quantities(width, height, hours)
    return {k: v / q["board"] for k, v in q.items() if k not in ("perimeter", "board", "long_lines", "frames")}


# ---------- 所需材料（未有才建立，不設價錢） ----------
# (編號, 名稱, 規格, 類別, 單位, 每單位涵蓋量, 英文名稱, 英文規格)
MATERIALS = [
    ("PTH-25", "Promatect-H", "25mm", "BOARD", "張", BOARD_SHEET_M2, "PROMATECT-H", "25mm"),
    ("PTH-09", "Promatect-H", "9mm", "BOARD", "張", BOARD_SHEET_M2, "PROMATECT-H", "9mm"),
    ("AG-30x30x1.0", "G.I. 角鐵", "30×30×1.0mm × 8尺", "ANGLE", "支", STEEL_LENGTH_M,
     "G.I. angle", "30×30×1.0mm × 8 ft"),
    ("CH-50x30x1.2", "G.I. 槽鐵", "50×30×1.2mm × 8尺", "CHANNEL", "支", STEEL_LENGTH_M,
     "G.I. channel", "50×30×1.2mm × 8 ft"),
    ("AG-50x50x3.0", "G.I. 角鐵", "50×50×3.0mm × 8尺", "ANGLE", "支", STEEL_LENGTH_M,
     "G.I. angle", "50×50×3.0mm × 8 ft"),
    ("RW-140-50", "岩棉 140kg/m³", "50mm 140kg/m³ (1200×600)", "ROCKWOOL", "件", ROCKWOOL_PC_M2,
     "Mineral wool 140kg/m³", "50mm 140kg/m³ (1200×600)"),
    ("FX-M4x45-SCREW", "M4 × 45mm 自攻螺絲", "鋼", "FIXING", "粒", "1", "M4 × 45mm self-tapping screw", "steel"),
    ("FX-M4-SCREW", "M4 自攻螺絲", "", "FIXING", "粒", "1", "M4 self-tapping screw", ""),
    ("FX-WOOL-PIN", "岩棉釘連墊圈", "鋼釘 + 38mm 彈簧墊圈", "FIXING", "套", "1",
     "Insulation pin with washer", "steel pin + 38mm spring washer"),
    ("MESH-WIRE", "鐵絲網", "雞籠網 ≥0.5mm", "FIXING", "m²", "1", "Wire mesh", "chicken wire ≥0.5mm"),
    ("SL-PROMASEAL-AC", "PROMASEAL 防火膠", "Intumescent acrylic", "SEALANT", "m", "1",
     "PROMASEAL sealant", "intumescent acrylic"),
    ("FX-M10-ROD", "M10 吊桿", "螺絲牙棒，長度按現場", "FIXING", "支", "1", "M10 drop rod",
     "threaded rod, length to suit site"),
    ("FX-M12-ROD", "M12 吊桿", "螺絲牙棒，長度按現場", "FIXING", "支", "1", "M12 drop rod",
     "threaded rod, length to suit site"),
    ("FX-M10-ANCHOR", "M10 膨脹螺栓", "全鋼", "FIXING", "粒", "1", "M10 expansion anchor", "all-steel"),
    ("FX-M12-ANCHOR", "M12 膨脹螺栓", "全鋼", "FIXING", "粒", "1", "M12 expansion anchor", "all-steel"),
    ("LB-DUCT-2", "風管安裝單價", "2 小時", "LABOUR", "m²", "1", "Duct installation price", "2 hr"),
    ("LB-DUCT-4", "風管安裝單價", "4 小時", "LABOUR", "m²", "1", "Duct installation price", "4 hr"),
]


PCT = " * (1 + 損耗 / 100)"
PER_FRAME = "(1 / 1.22 + 縱向接口 / 周長)"        # 每 m² 板的接口米數 = 橫向每 1220 一圈 + 縱向接口
WOOL = {
    2: "(2 * (風管闊 + 0.15) + 2 * (風管高 + 0.05))",
    4: "(2 * (風管闊 + 0.15) + 2 * (風管高 + 0.05) + 2 * (風管闊 + 0.25) + 2 * (風管高 + 0.15))",
}
MESH = {2: "2 * (風管闊 + 風管高 + 0.3)", 4: "2 * (風管闊 + 風管高 + 0.5)"}
BEARER = {2: "(風管闊 + 0.35)", 4: "(風管闊 + 0.45)"}


# 元組：(圖例編號, 項目, 英文項目, 材料編號, 計算方式, 層數, 間距 m, 每 m² 固定數量, 損耗 %, 備註, 英文備註, 自訂公式)
def _components(hours):
    layers = WOOL_LAYERS[hours]
    stress = 10 if hours == 2 else 6
    embed = 50 if hours == 2 else 60

    def fx(item, zh, en, code, waste, note, note_en, text):
        return (item, zh, en, code, "FIXED", 1, None, None, waste, note, note_en, text)

    return [
        (1, "PROMATECT-H 板", "PROMATECT-H board", "PTH-25", "AREA", 1, None, None, WASTE,
         "25mm，1 層", "25mm, 1 layer", ""),
        fx(2, "封口條", "Cover strip", "PTH-09", WASTE,
           "9 × 100mm，所有板接口（橫向每 1220、縱向每面每 1220）",
           "9 × 100mm on all board joints (transverse @1220, longitudinal @1220 per face)",
           f"0.1 * {PER_FRAME} / 涵蓋量{PCT}"),
        fx(3, "G.I. 角鐵（四角）", "G.I. steel angle (corners)", "AG-30x30x1.0", WASTE,
           "30×30×1.0mm，四個內角", "30×30×1.0mm, 4 inside corners", f"4 / 周長 / 涵蓋量{PCT}"),
        fx(4, "G.I. 鋼槽（框及格網）", "G.I. steel channel (frames and grid)", "CH-50x30x1.2", WASTE,
           "50×30×1.2mm：鋼槽框每 1220 一圈 + 每條縱向接口", "50×30×1.2mm: frames @1220 + each longitudinal joint",
           f"{PER_FRAME} / 涵蓋量{PCT}"),
        fx(5, "M4 × 45mm 角位螺絲", "M4 × 45mm corner screw", "FX-M4x45-SCREW", "0",
           "四角 @200mm，每角兩行", "4 corners @200mm, 2 rows each", f"40 / 周長{PCT}"),
        fx(6, "M4 自攻螺絲（板鎖鋼槽）", "M4 screw (board to steel)", "FX-M4-SCREW", "0",
           "每個接口兩邊 @200mm", "both sides of every joint @200mm", f"10 * {PER_FRAME}{PCT}"),
        fx(7, "M4 自攻螺絲（封口條）", "M4 screw (cover strip)", "FX-M4-SCREW", "0",
           "封口條兩邊 @200mm", "both sides of cover strip @200mm", f"10 * {PER_FRAME}{PCT}"),
        fx(8, "PROMASEAL 防火膠", "PROMASEAL sealant", "SL-PROMASEAL-AC", WASTE,
           "橫向接口 + 兩端各一圈（按 10m）+ 四角 + 縱向接口（米）；如按支計價，請在材料填每支可打米數",
           "transverse joints + 2 ends (per 10m) + corners + longitudinal joints (m); "
           "set metres per tube as coverage if priced per tube",
           f"(1 / 1.22 + 0.2 + (4 + 縱向接口) / 周長) / 涵蓋量{PCT}"),
        fx(9, "岩棉", "Mineral wool", "RW-140-50", WASTE,
           f"50mm × 140kg/m³ × {layers} 層，按板外尺寸計（上下面蓋過兩邊）",
           f"50mm × 140kg/m³ × {layers} layer(s), outside the board (top and bottom over the sides)",
           f"{WOOL[hours]} / 周長 / 涵蓋量{PCT}"),
        fx(10, "岩棉釘連墊圈", "Insulation pin with washer", "FX-WOOL-PIN", "0",
           "500 × 500，兩側及底面（頂面報告容許不用）",
           "500 × 500 on sides and bottom (not needed on top per report)", f"4 * (風管闊 + 2 * 風管高) / 周長{PCT}"),
        fx(11, "鐵絲網", "Wire mesh", "MESH-WIRE", WASTE,
           "包住岩棉外層（可改鋼帶 @400 或紮線 @300）",
           "wrapped around the wool (or steel bands @400 / wire @300)", f"{MESH[hours]} / 周長 / 涵蓋量{PCT}"),
        fx(12, "吊桿", "Drop rod", ROD[hours], "0",
           f"每 1220 一組兩支；長度按現場；最大應力 {stress} N/mm²，尺寸請按風管重量確認",
           f"2 per hanger @1220; length to suit site; max. stress {stress} N/mm², confirm size by duct weight",
           f"2 / 1.22 / 周長{PCT}"),
        fx(13, "吊架承托角鐵", "Hanger bearer angle", "AG-50x50x3.0", WASTE,
           "每 1220 一條，長 = 外闊 + 200mm；尺寸請確認", "one @1220, length = outside width + 200mm; confirm size",
           f"{BEARER[hours]} / 1.22 / 周長 / 涵蓋量{PCT}"),
        fx(14, "膨脹螺栓（吊桿）", "Expansion anchor (drop rod)", ANCHOR[hours], "0",
           f"每支吊桿 1 粒，入石屎最少 {embed}mm", f"1 per rod, min. {embed}mm into concrete", f"2 / 1.22 / 周長{PCT}"),
        (15, "安裝人工", "Installation labour", f"LB-DUCT-{hours}", "FIXED", 1, None, "1", "0", "", "", ""),
    ]


NOTES = ("PROMATECT-H 自承式風管（4 面）。計價時揀闊度和高度範圍，再輸入板面積（m²）；"
         "各材料按範圍的上限尺寸計，尺寸較小時角鐵和角位螺絲會偏少。"
         "不包括闊 >1220 的額外吊桿、拉釘、穿牆框條和礦棉填塞。")


def _system(hours):
    return {"brand": "PROMAT", "system_type": VENT_DUCT, "fire_rating_hours": hours,
            "frr_label": FRR[hours], "report_no": REPORT, "drawing_ref": DRAWING,
            "overall_thickness_mm": THICKNESS[hours], "notes": NOTES, "components": _components(hours)}


VENT_DUCTS = [_system(h) for h in (2, 4)]


def required_codes(spec):
    return sorted({c[3] for c in spec["components"]})
