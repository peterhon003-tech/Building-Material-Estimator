# 設計：PROMATECT-H 自承式風管（Vent Duct）

- 狀態：待用戶確認
- 簡報：`docs/briefs/vent_duct.md`
- 數字來源：`docs/briefs/vent_duct_calculation.pdf`（計算書，簡報指定以此為準）
- 分支：`feature/vent-duct`（由 `production` 開出）
- 基礎版本：`production` @ `6f1f34a`

## 0. 做法摘要

- 沿用 Ceiling Membrane 的做法：新系統類型 `8 = Vent Duct`、純計算模組 `estimator/duct.py`、種子檔 `estimator/seeds/vent_duct.py`。
- **尺寸借用 Partition 的儲存位置（已決定，做法 A）：**
  - 風管**高度**存入網址參數 / 紀錄鍵 `height`；
  - 風管**闊度**存入網址參數 / 紀錄鍵 `stress`。
  - 好處：網址、計價紀錄 `options`、報價 payload、臨時調整 payload 都不用改，`history`、`quotes` 不用改程式（只改一句註解），不用額外 migration。
  - 代價：`stress` 原本是 Partition 的屈服強度（N/mm²），名稱和「闊度」不相稱。所以在 `DuctInput` 和 `history/models.py` 的欄位註解寫明用法；用戶在畫面、Excel、紀錄、報價只會看到「闊 … mm × 高 … mm」。
- 用量用**自訂公式**計：公式引擎加 3 個變數 `風管闊`、`風管高`（m，範圍上限）、`縱向接口`（條數，Python 用 ⌈⌉ 計好）。組件用 `FIXED` / `AREA` 方式加自訂公式（同 Membrane 端板的做法），管理員可在系統管理修改；計算依據自動顯示公式和變數值。

---

## 1. 改動清單

| 檔案 | 改甚麼 |
|---|---|
| `estimator/duct.py`（新） | 純計算，不依賴 Django：`WIDTH_OPTIONS = (1220, 2440, 3660)`、`HEIGHT_OPTIONS = (1220, 2440)`、`STEP_MM = 1220`；`range_label(upper, options)` → `≤1220` / `1221–2440` / `2441–3660`；`long_joints(w_mm, h_mm) = 2·(⌈w/1220⌉−1) + 2·(⌈h/1220⌉−1)`。 |
| `estimator/models.py` | `TYPE_CHOICES` 最後加 `(8, "Vent Duct")`；加 `DUCT_TYPES = (8,)` 和 property `is_duct`；`SystemComponent.clean()` 把 `allow_duct=system.is_duct` 傳給 `formula.check`；`formula` 欄 help_text 加入 3 個新變數。 |
| `estimator/migrations/0013_vent_duct.py`（新） | 依賴 `0012_ceiling_membrane`；只有兩個 `AlterField`：`firesystem.system_type` 的 choices、`systemcomponent.formula` 的 help_text。 |
| `estimator/formula.py` | `VARIABLES`、`DISPLAY_ORDER` 加 `風管闊`、`風管高`、`縱向接口`；`ENGLISH` 加 `duct_width`、`duct_height`、`long_joints`；`_ALIASES` 加簡體 `风管阔`、`风管高`、`纵向接口`；「不認識…可用變數…」訊息加入新變數；`check()` 加參數 `allow_duct=True`，非 Vent Duct 系統用了新變數 → 「只有 Vent Duct 系統才可以用「{v}」。」。 |
| `estimator/services.py` | 見下表。 |
| `estimator/views.py` | `calculator()` 的 context 加 `duct_types`、`duct_widths`、`duct_heights`（`[(值, 範圍文字)]`）和 `selected.duct_w = stress_raw`（原始值，不用預設的 350）；`_xlsx_response()` 加 duct 分支，檔名尾段 `-W{width_mm}-H{duct_h_mm}`，例如 `-W2440-H1220`。 |
| `templates/estimator/calculator.html` | ① 揀 Vent Duct 時，現有 `#height` 選單改作「風管高度（mm）」（`#height-label` 加 `data-duct`），選項 `≤1220`、`1221–2440`；② 新增 `<label class="duct-only">風管闊度（mm）<select name="stress" id="duct-width">`，放在 `#height` 之前（畫面次序：闊度 → 高度），只在 Vent Duct 時啟用；Partition 的 `#stress` 同時停用，所以兩個 `name="stress"` 不會同時送出；③ 結果標題附近原本的 `{% elif result.partition %}`（會顯示「Stud：…」）要先判斷 `result.system.is_duct`，改為顯示尺寸範圍。 |
| `estimator/export.py` | `_partition_info()` 加 duct 分支：「風管闊度」「風管高度」兩行，內容是範圍文字。 |
| `estimator/admin.py` | `qty_preview` 加 duct 分支，例如「（闊 ≤1220 × 高 ≤1220 mm）」（現時會跌入 else 顯示「牆高 … N/mm²」）；變數單位表加 `風管闊`、`風管高`（m）。`get_inlines` 不用改。 |
| `estimator/seeds/vent_duct.py`（新） | 8 項新材料、2 個系統配方、`required_codes()`，見第 4 節。 |
| `estimator/management/commands/seed_data.py` | 加 `_seed_vent_ducts()`，用現有 `_seed_recipes()`；在 Durasteel **之後**執行（角鐵 50×50、岩棉、吊桿、M10 螺栓由 Durasteel 種子建立；M12 螺栓由 Membrane 種子建立）。 |
| `estimator/translations_en.py` | 新句子的英文；修改 3 句舊句子（公式錯誤訊息、help_text、變數清單）的 key 和英文。 |
| `history/models.py` | **只改註解**：`options` 欄的註解加「Vent Duct：`{"height": 風管高度 mm, "stress": 風管闊度 mm}`」。不需要 migration。 |
| `estimator/tests/test_vent_duct.py`（新） | 見第 5 節。 |
| `estimator/tests/test_formula.py` | 如有斷言直接比對「不認識…可用變數…」原文，要跟着更新。 |

`services.py` 的改動：

| 位置 | 改甚麼 |
|---|---|
| 新增 `DuctInput` | 欄位 `width_mm`、`duct_h_mm`。**借用 Partition 的儲存位置**：property `height_mm → duct_h_mm`、`stress → width_mm`（加註解說明，寫法同 `SpanInput`）。另有 `width_m`、`duct_h_m`、`long_joints`；`label()` → `tr("闊 {w} mm × 高 {h} mm")`，`w`、`h` 是範圍文字。 |
| 新增 `parse_duct(system, height, stress)` | 高度讀 `height`、闊度讀 `stress`。任何一個未選 → `tr("請選擇風管闊度和高度。")`；不在選項內（例如闊 4880）→ `tr("風管尺寸不在這個系統的選項內，請重新選擇。")`。 |
| `parse_partition()` | 最前面加 `if system is not None and system.is_duct: return parse_duct(system, height, stress)`，所以 `stress` 不會被當作屈服強度檢查。 |
| 新增 `_DuctCtx(part)`、`_duct_ctx()` | `calculate()` 和 `formula_preview()` 改為 `_height_ctx(...) or _span_ctx(...) or _duct_ctx(...)`。 |
| `_formula_values()` | 加 `風管闊`、`風管高`、`縱向接口`；不是 `_DuctCtx` 時三個都是 `None`。 |
| `formula_preview()` | 用第一個選項試算：`DuctInput(width_mm=1220, duct_h_mm=1220)`。 |

**不用改程式：**`history/`（只改上述註解）、`quotes/`、`calc.py`、`adjust.py`。

---

## 2. 資料流

```
計價頁：品牌 PROMAT → 系統 8 → 耐火時間 2/4 → 風管闊度、風管高度 → 板面積
  ↓ GET ?brand=PROMAT&system_type=8&hours=2&stress=2440&height=1220&area=73.2
       （stress = 闊 2440、height = 高 1220）
views.calculator → services.parse_partition → parse_duct → DuctInput(width_mm=2440, duct_h_mm=1220)
  │   └ 有錯誤 → partition_error（現有 warnbox），不計算（驗收 10）
  ↓
services.calculate(system, part=DuctInput) → _DuctCtx
  → 每個組件 formula.evaluate(風管闊=2.44, 風管高=1.22, 縱向接口=2, 層數, 涵蓋量, 損耗)
  → Result.partition = DuctInput
  → Result.label = "Promat · Vent Duct · 2 小時 · 闊 1221–2440 mm × 高 ≤1220 mm"
  ↓
顯示：標題用 result.label；計算依據由 _custom_basis 顯示公式和變數值
匯出：calculator_export / export_adjusted 經 parse_partition；_partition_info 顯示兩行範圍；檔名 -W2440-H1220
計價紀錄：calculation_done 的 params：height = part.height_mm（=1220）、stress = part.stress（=2440）
          → CalcRecord.options = {"height": 1220, "stress": 2440}；system_label 含範圍
          → 去重 key 含 system_label，不同範圍各一筆紀錄（簡報 2.6）
          → calculator_query() 照樣還原 height、stress
報價：adjust_payload 的 height / stress 來自 part.height_mm / part.stress
      → quotes._source_from_calculator → parse_partition → system_label(system, part) 含範圍
```

---

## 3. 資料庫

- Model：只改 `FireSystem.system_type` 的 choices、`SystemComponent.formula` 的 help_text，都不改資料表結構。
- Migration：`estimator/migrations/0013_vent_duct.py`，依賴 `0012_ceiling_membrane`，兩個 `AlterField`。
- 已有資料：不改。系統和材料由 `seed_data` 建立，只新增、不覆蓋。
- `history`、`quotes` 沒有 migration。
- **和 AI 分支的關係（已決定）：**`feature/deployment-with-docker` 已有 `0013`–`0016`。兩個分支合併時，migration 鏈會有兩個尾端（`0013_vent_duct`、`0016_activity_mcp_tool`），到時用 `python manage.py makemigrations --merge` 加一個 merge migration（`operations = []`，不改資料庫）。這屬於合併工作，不在這次開發內。

---

## 4. 計算

### 4.1 符號

W = `風管闊`、H = `風管高`（m，範圍上限）；P = 2 × (W + H)（內周長）；N = `縱向接口`；n = 岩棉層數（2 小時 1、4 小時 2）。

全部公式計「每 m² 板面積的用量」（材料的計價單位），以 10m 長推算（計算書第 2 節）。

### 4.2 新材料（未有才建立，不設價錢）

已有、沿用：`PTH-25`、`PTH-09`、`RW-140-50`、`AG-50x50x3.0`、`FX-M4-SCREW`、`FX-M10-ROD`、`FX-M12-ROD`、`FX-M10-ANCHOR`、`FX-M12-ANCHOR`。

新建（格式同其他種子：編號、名稱、規格、類別、單位、每單位涵蓋量、英文名稱、英文規格）：

| 編號 | 名稱 | 規格 | 類別 | 單位 | 涵蓋量 |
|---|---|---|---|---|---|
| `AG-30x30x1.0` | G.I. 角鐵 | 30×30×1.0mm × 8尺 | ANGLE | 支 | 2.44 |
| `CH-50x30x1.2` | G.I. 鋼槽 | **50×30×1.2mm × 8尺**（三段格式，見第 6 節第 2 點） | CHANNEL | 支 | 2.44 |
| `FX-M4x45-SCREW` | M4 × 45 螺絲 | 角位 | FIXING | 粒 | 1 |
| `FX-WOOL-PIN` | 岩棉釘連 38mm 墊圈 | | FIXING | 粒 | 1 |
| `MESH-WIRE` | 鐵絲網 | 包岩棉外層 | **FIXING** | m² | 1 |
| `SL-PROMASEAL-AC` | PROMASEAL-AC 防火膠 | | SEALANT | **m** | 1 |
| `LB-DUCT-2` / `LB-DUCT-4` | 風管安裝人工（2 / 4 小時） | | LABOUR | m² | 1 |

共 8 項新材料（`LB-DUCT-2`、`LB-DUCT-4` 各算一項）。鋼槽和角鐵每支長度暫用 2.44m（簡報 §7 待確認）。

### 4.3 系統

| 欄位 | 2 小時 | 4 小時 |
|---|---|---|
| brand / system_type | PROMAT / 8 | PROMAT / 8 |
| `frr_label` | `120/120/120` | `240/240/240` |
| `report_no` | `FSRG 2024/004/001` | 同左 |
| `drawing_ref` | `Promat 1006/20-P` | 同左 |
| `notes` | 自承式 4 面風管；闊 ≤3660、高 ≤2440；按範圍上限、10m 長計。較小風管（例如 600×600）角鐵和角位螺絲會少計，需要時在計價頁調整。 | 同左 |

### 4.4 配方

圖例用順序編號 1–15；圖則 1006/20-P 的圖例編號寫入備註（「圖例 x」），沒有圖例的不寫。★ = 2 小時和 4 小時不同。下表的 P 在公式中寫作 `(2 * (風管闊 + 風管高))`。

| # | 項目 | 材料 | 方式 | 損耗 % | 自訂公式 | 備註（圖例） |
|---|---|---|---|---|---|---|
| 1 | PROMATECT-H 板 25mm | PTH-25 | AREA，1 層 | 10 | （預設） | 圖例 1 |
| 2 | 封口條 9×100 | PTH-09 | FIXED | 10 | `0.1 * (1 / 1.22 + 縱向接口 / P) / 涵蓋量 * (1 + 損耗 / 100)` | 圖例 2；所有接口 |
| 3 | 角鐵 30×30×1.0（四內角） | AG-30x30x1.0 | FIXED | 10 | `4 / P / 涵蓋量 * (1 + 損耗 / 100)` | 圖例 4 |
| 4 | 鋼槽 50×30×1.2 | CH-50x30x1.2 | FIXED | 10 | `(1 / 1.22 + 縱向接口 / P) / 涵蓋量 * (1 + 損耗 / 100)` | 圖例 6/7；每 1220 一圈 + 縱向接口 |
| 5 | M4 × 45 角位螺絲 | FX-M4x45-SCREW | FIXED | 0 | `40 / P * (1 + 損耗 / 100)` | 圖例 9；四角各兩行 @200 |
| 6 | M4 螺絲（板鎖鋼槽） | FX-M4-SCREW | FIXED | 0 | `10 * (1 / 1.22 + 縱向接口 / P) * (1 + 損耗 / 100)` | 圖例 10；接口兩邊 @200 |
| 7 | M4 螺絲（封口條） | FX-M4-SCREW | FIXED | 0 | 同 #6 | 封口條兩邊 @200 |
| 8 | 防火膠 | SL-PROMASEAL-AC | FIXED | 10 | `(1 / 1.22 + 2 / 10 + (4 + 縱向接口) / P) / 涵蓋量 * (1 + 損耗 / 100)` | 圖例 13；橫向接口 + 兩端各一圈 + 四角 + 縱向接口 |
| 9 ★ | 岩棉 140kg/m³ | RW-140-50，2 小時 1 層、4 小時 2 層 | FIXED | 10 | `(層數 + 0.2 * 層數 * (1 + 層數) / P) / 涵蓋量 * (1 + 損耗 / 100)` | 圖例 14；按板外尺寸，上下面蓋過兩邊 |
| 10 | 岩棉釘連 38mm 墊圈 | FX-WOOL-PIN | FIXED | **0** | `4 * (風管闊 + 2 * 風管高) / P * (1 + 損耗 / 100)` | 500×500，兩側和底面 |
| 11 ★ | 鐵絲網 | MESH-WIRE | FIXED | 10 | `(1 + K / P) / 涵蓋量 * (1 + 損耗 / 100)`；K：2 小時 `0.6`、4 小時 `1.0` | 包岩棉外層 |
| 12 ★ | 吊桿 | 2 小時 FX-M10-ROD、4 小時 FX-M12-ROD | FIXED | 0 | `2 / 1.22 / P * (1 + 損耗 / 100)` | 圖例 12；每 1220 一組，每組 2 支 |
| 13 ★ | 膨脹螺栓 | 2 小時 FX-M10-ANCHOR、4 小時 FX-M12-ANCHOR | FIXED | 0 | 同 #12 | 每組 2 粒 |
| 14 ★ | 承托角鐵 50×50×3.0 | AG-50x50x3.0 | FIXED | 10 | `(風管闊 + B) / 1.22 / P / 涵蓋量 * (1 + 損耗 / 100)`；B：2 小時 `0.35`、4 小時 `0.45` | 圖例 12；每組 1 條，岩棉外闊 + 200mm |
| 15 ★ | 安裝人工 | 2 小時 LB-DUCT-2、4 小時 LB-DUCT-4 | FIXED，每 m² 數量 1 | 0 | （預設） | |

公式來源（10m 長、範圍上限）：

- 防火膠 `2 / 10`：兩端各一圈 = 2 × P，除以板面積 P × 10 = 0.2 m/m²（沿用手稿，計算書 §4 待確認）。
- 岩棉：第 k 層 = 2(W外 + 2kt) + 2(H外 + 2(k−1)t)，W外 = W + 0.05（板厚 25mm × 2），t = 0.05；n 層合共 = 2n(W+H) + 0.2n(1+n)。
- 鐵絲網：最外層岩棉周長 = 2(W+H) + 0.2 + 0.4n → K = 0.2 + 0.4n。
- 承托角鐵：岩棉外闊 W + 0.05 + 0.1n，加 0.2 → B = 0.25 + 0.1n（由計算書 12.87 / 13.69 倒推吻合）。
- ★ 的常數和材料在 `vent_duct.py` 按耐火時間生成，不需要另加「岩棉層數」變數。
- 最長公式約 80 字，在 `formula` 欄 200 字上限內。

### 4.5 和驗收數字對照（淨數量，損耗 0%）

換算：`Line.qty_w0 × 涵蓋量 × 面積`，面積 = P × 10。`Decimal` 的 `1/1.22` 有 28 位有效數字，比較前先 `quantize(Decimal("0.01"))`。

| # | 尺寸、時間 | 計算 | 應得 |
|---|---|---|---|
| 1 | 1220 × 1220，2 小時 | 板 1 × 48.8；角鐵 4/4.88 × 48.8；鋼槽 (1/1.22) × 48.8 | 48.8 / 40 / 40.0 ✓ |
| 2 | 同上 | 封口條 0.1 × 40；防火膠 (0.8197 + 0.2 + 0.8197) × 48.8；岩棉 48.8 + 4 | 4.0 / 89.76 / 52.8 ✓ |
| 3 | 同上 | 角位螺絲 40/4.88 × 48.8；鐵絲網 48.8 + 6 | 400 / 54.8 ✓ |
| 4 | 2440 × 1220，2 小時 | N = 2；鋼槽 60 + 20；封口條 8.0；防火膠 60 + 14.64 + 60 | 2 / 80.0 / 8.0 / 134.64 ✓ |
| 5 | 3660 × 1220，2 小時 | 鋼槽 80 + 40 | 120.0 ✓ |
| 6 | 2440 × 2440、1220 × 2440、3660 × 2440 | `duct.long_joints` | 4 / 2 / 6 ✓ |
| 7 | 2440 × 1220，4 小時 | 岩棉 (2 + 1.2/7.32) × 73.2；鐵絲網 (1 + 1.0/7.32) × 73.2 | 158.4 / 83.2 ✓ |

計算書第 3 節 12 行 × 12 欄的每 m² 數字（例如鋼槽 1.311、岩棉釘 2.667、承托角鐵 0.324），用上表公式四捨五入至 3 位小數後全部一致（驗收 8）。

---

## 5. 測試計劃（`estimator/tests/test_vent_duct.py`）

| 測試 | 驗收 |
|---|---|
| `DuctPureTests`：`long_joints` 6 個組合；`range_label` 輸出 | 6 |
| `test_net_10m_quantities`：`call_command("seed_data")` 後，用 `qty_w0 × coverage × area` 逐項比對驗收表 1–5、7 | 1–5、7 |
| `test_per_sqm_matches_calculation_sheet`：計算書第 3 節 12 × 12 數字寫成表，subTest 逐格比較（3 位小數） | 8 |
| `test_wastage_applied`：板、封口條、鋼料、岩棉、鐵絲網、防火膠是淨數 × 1.1；螺絲、岩棉釘、吊桿、螺栓、人工不加損耗 | 簡報 §3 |
| `test_4hr_only_differs_in_wool_mesh_hangers`：2 / 4 小時只有 ★ 行不同 | 7 |
| `test_menu_has_one_vent_duct`、`test_two_systems`：類型選單只多「Vent Duct」；Promat 2 小時、4 小時各一個；`frr_label` 分別是 `120/120/120`、`240/240/240` | 9 |
| `test_no_size_prompts`、`test_out_of_range_rejected`：只有闊度、只有高度、`stress=4880`（闊 4880）、`height=3660`（高 3660）→ 有提示、沒有 result；Excel 匯出、調整後匯出、另存報價都拒絕 | 10 |
| `test_existing_systems_unchanged`：跑全部現有測試；另加回歸測試：seed 後 Partition 揀的 stud、Membrane 揀的 RHS / 槽鐵，和沒有 vent duct 材料時相同 | 11 |
| `test_seed_twice`、`test_new_materials_no_price`：seed 兩次數量不變；新材料 `prices.count() == 0` | 12 |
| `test_export_shows_range`：Excel 有「風管闊度 / 風管高度」兩行範圍；檔名含 `-W2440-H1220` | 13 |
| `test_history_record_and_rerun`：`system_label` 含範圍；`options == {"height": 1220, "stress": 2440}`；`calculator_query()` 還原 `height`、`stress`；不同範圍各一筆 | 13 |
| `test_quote_item_label`：由計價頁另存報價，`QuotationItem.system_label` 含範圍 | 13 |
| `test_translations_complete`：新 `tr()` key 都在 `translations_en`；英文介面打開 duct 結果頁，標題、選單、提示沒有中文；所有組件有 `description_en` | 14 |
| `test_duct_variables_only_for_duct`：非 Vent Duct 系統公式用 `風管闊` → `ValidationError`；英文、簡體寫法可用 | 公式安全 |
| `test_admin_preview_duct`：系統管理試算顯示「闊 ≤1220 × 高 ≤1220」，不顯示「牆高」 | 副作用 |
| 全部測試：`docker compose exec web python manage.py test`，寫出通過數目 | 15 |

---

## 6. 副作用

1. **材料變成「使用中」：**`PTH-25`、`PTH-09`、`RW-140-50`、`AG-50x50x3.0`、`FX-M4-SCREW`、`FX-M10/M12-ROD`、`FX-M10/M12-ANCHOR` 多了 Vent Duct 使用，Excel 匯入「停用」會因 `used_in` 被拒絕。如正式資料庫中這些材料已停用（`active=False`），`seed_data` 仍會用它們建立系統——部署前請確認。
2. **新 CHANNEL 材料可能影響現有揀選：**Partition `pick_stud` 和 Membrane `pick_channel` 在所有已啟用的 CHANNEL 材料中揀。`CH-50x30x1.2` 的規格用三段格式 `50×30×1.2mm × 8尺`，`parse_channel` 讀不到，揀選時會略過，現有結果不變（有回歸測試）。
3. **臨時調整的替換選項變多：**新材料會出現在同類別的替換選單（例如 Durasteel 的角鐵可換成 `AG-30x30x1.0`；鐵絲網在 FIXING，螺絲行也會看到它）。這是現有行為。
4. **價錢頁和 Excel 範本**多了沒有價錢的新材料（顯示「待提供」），結果合計標示「未計入」，直到用戶匯入價錢。
5. **公式錯誤訊息和 help_text 改了文字：**翻譯 key 改變，`test_formula` 比對原文的斷言要同步更新。
6. **`stress` 名稱不相稱：**Vent Duct 的 `stress` 是闊度（mm），不是屈服強度。日後如有程式假設 `stress` 一定是屈服強度（例如檢查 350 / 200、加上 N/mm²），要先判斷系統類型。計價頁 `stress` 空白時預設 350 的做法不可用於 Vent Duct（用 `selected.duct_w = stress_raw`）。
7. **Migration 0013 和 AI 分支：**合併時要加 merge migration（見第 3 節）。
8. **計算書的限制：**較小風管的角鐵和角位螺絲會少計，已寫入系統備註。

---

## 7. 已決定事項

| # | 問題 | 決定 |
|---|---|---|
| 1 | 尺寸存放位置 | 做法 A：風管高度存 `height`、風管闊度存 `stress`；加註解說明（包括 `history/models.py` 的欄位註解） |
| 2 | Migration 編號 | `production` 用 `0013_vent_duct`；合併 AI 分支時才加 merge migration |
| 3 | 岩棉釘損耗 | 0% |
| 4 | 鐵絲網類別 | FIXING（不新增類別） |
| 5 | 防火膠單位 | `m` |
| 6 | `frr_label` | 2 小時 `120/120/120`、4 小時 `240/240/240` |
| 7 | 圖例編號 | 順序編號 1–15；圖則圖例編號寫入備註 |

## 8. 仍待確認（簡報 §7，不阻礙開發）

- 吊桿和承托角鐵的尺寸（暫用 M10 / M12、50×50×3.0）；
- 鋼槽和角鐵每支長度（暫用 2.44m）；
- 防火膠按米還是按支計價（暫按米）；
- 防火膠「兩端各一圈」是否保留（暫保留）。
