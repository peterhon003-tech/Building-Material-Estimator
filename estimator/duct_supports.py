"""Durasteel 風管吊桿和膨脹螺栓尺寸：按風管重量和報告的應力上限揀（FSRG 2025/004/001 §4.4、§6.4）。

計法（每個吊架位置，吊架最大 1500mm 一組）：
  每 m 風管重量 = 板 + 岩棉 + 岩棉蓋縫條 + 角鐵 / 扁鐵 / 法蘭 + 加固鋼槽 + 承托角鐵
  每個吊架重量 = 每 m 重量 × 1.5
  每支吊桿拉力 = 每個吊架重量 × 9.81 ÷ 吊桿數目（兩邊 2 支 + 內部吊桿，假設平均分擔）
  需要的受力面積 = 拉力 ÷ 應力上限（1 / 2 / 4 小時：16 / 10 / 6 N/mm²）
  揀受力面積（ISO 898-1 tensile stress area）夠用的最細尺寸。
膨脹螺栓：報告要求全鋼、與吊桿同尺寸；它的應力上限（20 / 14.1 / 8 N/mm²）比吊桿高，所以吊桿尺寸已經夠用。

重量（估價用；正式尺寸要由工程師按實際材料計算確認）：
  Durasteel 板：Promat 資料表 2025-03，6mm 17.54 kg/m²、9.5mm 22.53 kg/m²
  岩棉：密度 × 厚度（60 或 140 kg/m³）
  鋼：50×50×3 角鐵 2.33 kg/m、100×3 扁鐵 2.36 kg/m、50×50×6 角鐵 4.47 kg/m、100×50 槽鋼 10 kg/m
"""
from estimator.seeds import durasteel_vent_duct as D

G = 9.81
BOARD_KG_M2 = {"DURA-6.0": 17.54, "DURA-9.5": 22.53}
WOOL_DENSITY = {"RW-60-30": 60, "RW-60-50": 60, "RW-140-40": 140}
ANGLE_3_KG_M = 2.33          # 50×50×3
FLAT_KG_M = 2.36             # 100×3
ANGLE_6_KG_M = 4.47          # 50×50×6（承托角鐵）
CHANNEL_KG_M = 10.0          # 100×50 槽鋼
# 螺絲牙棒受力面積 mm²（ISO 898-1）
STRESS_AREA = {10: 58.0, 12: 84.3, 16: 157.0, 20: 245.0, 24: 353.0, 27: 459.0, 30: 561.0, 36: 817.0}
SIZES = tuple(sorted(STRESS_AREA))


def weight_per_m(width, height, hours, side):
    """每 m 風管重量（kg），按 quantities() 的數量。width、height 單位 m。傳回 (合計, 分項)。"""
    q = D.quantities(width, height, hours, side)
    board_code = D.BOARD[hours][0]
    code, _, t, _ = D.WOOL[(hours, side)]
    wool_kg_m2 = WOOL_DENSITY[code] * t
    parts = {
        "board": q["board"] * BOARD_KG_M2[board_code],
        "wool": (q["wool"] + q["wool_strips"]) * wool_kg_m2,
        "steel": (q["corner_angle"] + q["flange_angle"]) * ANGLE_3_KG_M
        + (q["joint_flat"] + q["long_flat"]) * FLAT_KG_M,
        "channels": q["channels"] * CHANNEL_KG_M,
        "bearer": q["bearer"] * ANGLE_6_KG_M,
    }
    return sum(parts.values()), parts


def rod_check(width, height, hours, side):
    """每個吊架的重量、每支吊桿拉力、需要的受力面積和揀選的尺寸（M 數字；太重時 None）。"""
    kg_m, parts = weight_per_m(width, height, hours, side)
    rods = 2 + D.internal_rods(round(width * 1000))
    hanger_kg = kg_m * D.HANGER
    tension = hanger_kg * G / rods
    limit = D.ROD_STRESS[hours]
    need = tension / limit
    size = next((s for s in SIZES if STRESS_AREA[s] >= need), None)
    return {"kg_per_m": kg_m, "parts": parts, "hanger_kg": hanger_kg, "rods": rods, "tension_n": tension,
            "limit": limit, "need_mm2": need, "size": size}


def rod_size(brand, hours, side, width_mm, height_mm):
    """計價用：Durasteel 風管的吊桿尺寸（M 數字）。不適用（其他品牌、未揀火向、太重）時 None。"""
    if brand != "DURASTEEL" or side not in ("A", "B") or hours not in D.ROD_STRESS:
        return None
    return rod_check(width_mm / 1000, height_mm / 1000, hours, side)["size"]
