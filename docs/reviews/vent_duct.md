# 檢查結果：vent_duct

我讀過的資料：簡報 `C:\fireboard\docs\briefs\vent_duct.md`、設計 `C:\fireboard\docs\design\vent_duct.md`、`git diff production...feature/vent-duct`，以及改動涉及的檔案。

我也讀了計算書 `C:\fireboard\docs\briefs\vent_duct_calculation.pdf`。原因是驗收第 8 項要求和「計算書第 3 節」逐格比較，但分支的測試沒有把計算書的數字寫進去，不讀就無法核對。除此以外，我沒有讀其他 PDF、`.env`、價錢資料或備份。我沒有改任何檔案。

分支：`feature/vent-duct`，HEAD 是 bbc6524，工作目錄沒有未 commit 的改動。

## 測試

- 執行 `docker compose up -d --build`，再執行 `docker compose exec web python manage.py test`：**共 255 個測試，全部通過，0 個失敗**（`Ran 255 tests in 50.011s — OK`）。
- 執行 `python manage.py makemigrations --check --dry-run`：結果是 `No changes detected`，即 model 和 migration 一致。
- 我另外做了一次核對：用 Python 照 `estimator/seeds/vent_duct.py` 的公式，計出計算書第 3 節全部 12 行 × 12 欄（144 格）的每 m² 用量，四捨五入到 3 位小數。**144 格全部一致，沒有一格不同。**

## 驗收清單

| # | 項目 | 結果 | 根據 |
|---|---|---|---|
| 1 | 1220×1220，2 小時：板 48.8 / 角鐵 40 / 鋼槽 40.0 | 通過 | `test_vent_duct.VentDuctTests.test_net_10m_quantities` |
| 2 | 同上：封口條 4.0 / 防火膠 89.76 / 岩棉 52.8 | 通過 | 同上 |
| 3 | 同上：角位螺絲 400 / 鐵絲網 54.8 | 通過 | 同上 |
| 4 | 2440×1220，2 小時：縱向接口 2 條 / 鋼槽 80.0 / 封口條 8.0 / 防火膠 134.64 | 通過 | `test_net_10m_quantities`、`test_long_joints_in_formula_values` |
| 5 | 3660×1220：鋼槽 120.0 | 通過 | `test_net_10m_quantities` |
| 6 | 縱向接口 4 / 2 / 6 條 | 通過 | `DuctPureTests.test_long_joints`；`estimator/duct.py` 的 `long_joints()` |
| 7 | 2440×1220，4 小時：岩棉 158.4 / 鐵絲網 83.2；其他項目和 2 小時相同 | 通過 | `test_net_10m_quantities`、`test_4hr_only_differs_in_wool_mesh_hangers` |
| 8 | 6 個尺寸 × 2 個時間的每 m² 用量和計算書第 3 節一致 | 通過（附註） | `test_per_sqm_matches_geometry` 是和一套另外寫的幾何計算比較，不是和計算書的數字比較。我自己用公式逐格核對了計算書 144 格，全部一致。附註：設計要求把計算書的數字寫成表來測試，這一點沒有做到（見「問題」第 3 項）。 |
| 9 | 下拉選單只多「Vent Duct」；2 小時、4 小時各一個系統 | 通過 | `test_menu_has_one_vent_duct`、`test_two_systems`、`test_views.SystemTypeTests.test_type_choices_order`；`estimator/models.py` 的 `TYPE_CHOICES` 加了 `(8, "Vent Duct")` |
| 10 | 沒揀尺寸時提示、不計算；尺寸超出範圍時拒絕 | 通過 | `test_no_size_prompts`、`test_out_of_range_rejected`（闊 4880、高 3660、350、abc）、`test_export_and_quote_reject_bad_size`（Excel 匯出、調整後匯出、另存報價都拒絕）；`services.parse_duct` |
| 11 | 現有系統的計算結果完全不變 | 通過（間接證據） | 現有測試全部通過。`test_existing_picks_unchanged` 確認新鋼槽的規格讀不到，Partition 和 Membrane 揀材料不受影響。附註：沒有一個測試把每個現有系統改動前後的結果逐項比較，Partition 的回歸測試只用了一條自訂的規則。 |
| 12 | `seed_data` 執行兩次不會重複建立；新材料沒有價錢 | 通過 | `test_seed_twice`、`test_new_materials_no_price`、`test_seed_does_not_overwrite_existing_material`、`test_views.test_seed_is_idempotent`（17 個系統） |
| 13 | Excel 匯出、計價紀錄、報價都正確保存和顯示尺寸範圍 | 通過 | `test_export_shows_range`（「風管闊度」「風管高度」兩行，檔名含 `-W2440-H1220-`）、`test_adjusted_export_shows_range`、`test_history_record_and_rerun`（options、`calculator_query`、不同範圍各一筆）、`test_quote_item_label`、`test_result_label` |
| 14 | 中文和英文介面都有文字，沒有缺翻譯 | 通過 | `test_translations_complete`、`test_english_page_has_no_chinese`；`estimator/translations_en.py` 新增 9 句，另更新 2 句 |
| 15 | 全部測試通過 | 通過 | 255 個測試全部通過（OK） |

## 問題

| 嚴重程度 | 檔案:行 | 問題 | 建議 |
|---|---|---|---|
| 中 | `estimator/migrations/0013_vent_duct.py` | 編號和 AI 分支衝突。AI 分支 `feature/deployment-with-docker` 的 `0013_activity_report_actions.py` 也依賴 `0012_ceiling_membrane`，所以兩個分支合併後，migration 會分成兩條。在加入 merge migration 之前，`migrate` 會報 "Conflicting migrations" 並停止。我查過，AI 分支的 0013–0016 只改 `activitylog.action` 和新增 `FeatureSettings`，沒有改 `firesystem.system_type` 或 `systemcomponent.formula`，所以 merge migration 可以是空的（`operations = []`）。不過 `estimator/models.py` 的 `TYPE_CHOICES` 和 help_text、`estimator/translations_en.py`、`estimator/formula.py` 很可能會有文字上的合併衝突。設計第 3 節已經寫明這是合併時的工作。 | 合併 AI 分支時，即時執行 `makemigrations --merge` 並跑全部測試。部署前要確認正式伺服器只有 production 的 migration 鏈。不要改名或改號已 commit 的 0013。 |
| 低 | `estimator/management/commands/seed_data.py`（`_seed_recipes`） | 沿用的舊材料（`PTH-25`、`RW-140-50`、`AG-50x50x3.0`、`FX-M4-SCREW`、M10/M12 吊桿和螺栓）就算在正式資料庫已經停用，seed 仍會用它們建立系統。另外，如果正式資料庫已經有同編號的材料（例如 `SL-PROMASEAL-AC`、`MESH-WIRE`），但單位或涵蓋量不同（例如防火膠按支計），seed 不會覆蓋，公式（按米計）就會算錯。設計第 6 節第 1 點已提到前一半。 | 部署前檢查這幾個編號在正式資料庫的 `active`、單位和涵蓋量。 |
| 低 | `estimator/tests/test_vent_duct.py`（`test_per_sqm_matches_geometry`） | 和設計第 5 節不一致。設計要求把計算書第 3 節的 12 × 12 數字寫成表來比較，現在的測試是和一套重寫的幾何計算比較。如果公式和幾何計算犯了同一個錯，測試會發現不到。我人手核對過 144 格全部一致，所以現在的結果是對的。 | 加入計算書第 3 節的數字表作為固定的回歸資料。 |
| 低 | `estimator/tests/test_import.py:296`、`:377` | 測試先把 Vent Duct 系統停用才能繼續，即是 `PTH-25` 現在變成「使用中」。這反映實際影響：在 Excel 匯入中停用 `PTH-25` 會被拒絕。這屬於預期的副作用（設計第 6 節第 1 點），但測試是為了避開這個情況而改的。 | 交給用戶知悉，不用改。 |
| 低 | `estimator/services.py`（`parse_duct`） | 像 `1220.0` 這類輸入會顯示「請選擇風管闊度和高度。」，而不是「不在選項內」。介面只會送出整數，所以影響很小。 | 可以不處理。 |
| 低 | 分支整體 | 這個 commit 除了功能程式，還包括 `CLAUDE.md`、`.claude/agents/*`、`docs/HOW_TO_USE_CLAUDE_CODE.md` 和 PDF `docs/briefs/vent_duct_calculation.pdf`。合併到 `production` 後，這些檔案都會進入正式版的代碼庫。這份 PDF 引用 FSRG 報告的內容，按 CLAUDE.md「公司資料不傳出外」的精神，請用戶決定是否放入版本庫。 | 用戶決定是否在合併前移除，或分開 commit。 |

其他已核對、沒有發現問題的地方：

- **價錢權限：**沒有新的網址或 view。Excel 匯出、調整後匯出、報價都沿用原本的權限檢查。8 項新材料都沒有建立 `MaterialPrice`（`seed_data.py` 的 `_seed_recipes` 不設價錢；有 `test_new_materials_no_price`）。
- **migration：**0013 只有 choices 和 help_text 兩個 `AlterField`，沒有改已 commit 的 migration。
- **公式變數限制：**非 Vent Duct 系統用了新變數，會被 `formula.check(allow_duct=...)` 拒絕；有 `test_duct_variables_only_for_duct`。
- **公式和計算書：**防火膠、岩棉、鐵絲網、承托角鐵的常數，和計算書第 1–3 節完全吻合。螺絲、吊桿、螺栓、岩棉釘的公式沒有除以涵蓋量，和現有預設的 FIXED 公式做法一致。
- **畫面：**`templates/estimator/calculator.html` 的兩個 `name="stress"` 選單用 `disabled` 互相排斥，不會同時送出。我檢查了選單 JavaScript 的括號和運算次序，是正確的；但沒有用瀏覽器實際操作過。

## 副作用

1. 沿用的材料（`PTH-25`、`PTH-09`、`RW-140-50`、`AG-50x50x3.0`、`FX-M4-SCREW`、`FX-M10/M12-ROD`、`FX-M10/M12-ANCHOR`）變成被 Vent Duct 使用。Excel 匯入「停用」這些材料會被拒絕（設計第 6 節第 1 點；`test_import` 已因此調整）。
2. 新的 CHANNEL 材料 `CH-50x30x1.2`：規格是三段格式，`parse_channel` 讀不到，所以 Partition 和 Membrane 揀材料時會略過它，結果不變（`test_existing_picks_unchanged`）。
3. 臨時調整的替換選單多了新材料。例如 FIXING 類會多出 `MESH-WIRE`，ANGLE 類會多出 `AG-30x30x1.0`。這是現有的做法。
4. 價錢頁和 Excel 範本會多 8 項「待提供」價錢的材料。用戶匯入價錢前，Vent Duct 的合計會標示「未計入」。
5. 公式錯誤訊息和 help_text 改了文字，翻譯 key 也同步更新了。`test_formula` 不用改，全部測試通過。
6. `stress` 在 Vent Duct 代表闊度（mm），不是屈服強度。`history/models.py` 和 `services.DuctInput` 已寫註解說明。activity log 會記錄 `stress=2440`（原始參數，沒有單位），沒有問題。日後如有程式假設 `stress` 一定是 N/mm²，要先判斷系統類型。
7. `FireSystem` 數目由 15 個變成 17 個（`test_views.test_seed_is_idempotent` 已更新）。

## 結論

**修改後合併。**功能、數字（計算書 144 格全部一致）、權限、翻譯、seed 和 migration 都符合簡報和設計，255 個測試全部通過，沒有發現會令計算出錯或洩漏價錢的錯誤。要先處理或確認的事項，按嚴重程度排列：

1. **（中）** 合併 AI 分支時，按計劃即時加 merge migration（`makemigrations --merge`），並處理 `models.py`、`translations_en.py`、`formula.py` 的文字衝突。部署前確認正式伺服器只跑 production 的 migration 鏈。
2. **（低）** 部署前確認正式資料庫中沿用材料的 `active` 狀態，以及 `SL-PROMASEAL-AC`、`MESH-WIRE` 等編號是否已存在，單位和涵蓋量是否不同。
3. **（低）** 用戶決定 `CLAUDE.md`、`.claude/agents/*`、`docs/HOW_TO_USE_CLAUDE_CODE.md` 和計算書 PDF 是否隨功能合併到 `production`。
4. **（低，可選）** 按設計把計算書第 3 節的 12 × 12 數字寫入 `test_vent_duct.py`，作為固定的回歸資料。
