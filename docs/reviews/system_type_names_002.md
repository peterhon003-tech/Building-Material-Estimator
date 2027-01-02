# 檢查結果：system_type_names

## 範圍
- 分支：`feature/system-type-names`（`git branch --show-current` 已確認）。HEAD 等於 `production`，改動**全部未 commit**。所以這次檢查的是工作目錄和 `production` 的差異：
  - 改了的檔案（`git diff production`）：`estimator/admin.py`、`estimator/management/commands/seed_data.py`、`estimator/models.py`、`estimator/translations_en.py`、`estimator/views.py`
  - 新檔案（未追蹤，已全文閱讀）：`estimator/migrations/0014_system_type_name.py`、`estimator/tests/test_system_type_names.py`
- 對照：`docs/briefs/system_type_names.md` 第 2、3、4 節。這個功能沒有設計文件。
- **檢查員沒有執行測試、docker 或 manage.py。**測試結果按用戶報告（全部通過）。
- 說明：我用 grep 搜尋整個項目時，結果裏意外夾了幾行 `docs/reviews/system_type_names_001.md` 的內容。我沒有打開那個檔案，以下每項都是自己再核對程式碼得出的。
- 沒有讀 `.env`、價錢資料、備份或 `private/`。

## 測試
- 沒有執行（按指示）。用戶報告全部通過。
- 現有測試檔沒有改動：`git diff production --stat` 只列出 5 個程式檔。

## 驗收清單
| # | 項目 | 結果 | 根據 |
|---|---|---|---|
| 1 | 名稱全部留空時，所有現有測試不用修改就通過 | 通過（按用戶報告的測試結果） | 沒有改動任何現有測試檔。名稱留空時，`pick_type_name` 回傳 `TYPE_CHOICES` 的預設名稱（models.py:187–203），所以 `FireSystem.__str__`（models.py:139–140）輸出和以前一樣。`test_views.py:235–236` 沒有改。 |
| 2 | 改類型 1 → Promat 和 Durasteel 的 1/2/4 小時都顯示新名稱；其他類型不變 | 通過 | `__str__` 經 `type_name()` → `SystemTypeName.name_for`（models.py:140–144、234–237）。測試 `test_rename_type_applies_to_all_brands_and_hours`（test_system_type_names.py:32–46）逐個檢查 2 品牌 × 3 時數，並確認類型 3 不變。 |
| 3 | 三種語言的顯示規則（包括簡體轉換、英文留空用中文） | 通過 | `pick_type_name`（models.py:187–203）：兩個都空 → 預設名稱；英文介面 → `name_en or name_zh`；中文介面 → `name_zh or name_en`，簡體再經 `to_simplified`。測試：`test_traditional_uses_chinese_then_english`、`test_simplified_converts_chinese`、`test_english_uses_english_then_chinese`、`test_pick_type_name_rules`（第 49–74 行）。 |
| 4 | 計價頁下拉選單顯示新名稱，次序和 `TYPE_CHOICES` 相同 | 通過 | views.py:123 改用 `SystemTypeName.choices()`。models.py:240–244 只查一次資料庫，再按 `TYPE_CHOICES` 排次序。測試：`test_choices_one_query_and_order`（用 `assertNumQueries(1)`）、`test_dropdown_shows_new_names_in_type_choices_order`、`test_dropdown_english_interface`（第 76–119 行）。範本 `templates/estimator/calculator.html:19` 有自動跳脫，JS 用 `textContent`，名稱不會造成 XSS。 |
| 5 | 系統管理「系統名稱」頁可列表修改並儲存；刪除被拒絕（403） | 通過 | admin.py:329–357：`list_editable`、`has_delete_permission` 回傳 False；已建立的行 `system_type` 唯讀（350–353）。測試：`test_list_editable_save`、`test_delete_forbidden`（POST 刪除得到 403，也沒有「刪除所選」動作）、`test_change_form_type_number_read_only`、`test_changelist_lists_all_types_with_default_name`（第 144–185 行）。 |
| 6 | `seed_data` 重覆執行，每個類型仍然只有一行 | 通過 | seed_data.py:215–217 只用 `get_or_create(system_type=value)`，不覆蓋名稱。測試 `test_seed_twice_one_row_per_type`（第 207–217 行）：執行 3 次，模擬缺行，並確認已改的名稱保留。 |
| 7 | `makemigrations --check --dry-run` 顯示 "No changes detected" | 未能確認 | 按指示沒有執行 manage.py，測試裏也沒有這項檢查。靜態核對結果一致：0014 寫死的 `TYPE_CHOICES`（0014:6–15）和 models.py:105–108 相同；欄位、`unique`、`max_length=100`、`blank`、`help_text`、`verbose_name`、`ordering` 都和 models.py:213–222 對應；寫法和 0012、0013 一樣（直接寫中文）。**請用戶執行一次確認。** |
| 8 | 新增測試覆蓋 2–6 | 通過 | `estimator/tests/test_system_type_names.py`：2 → 第 25–46 行；3 → 第 49–74 行；4 → 第 76–119 行；5 → 第 144–185 行；6 → 第 207–223 行。另外也測了 Excel 檔案名稱（第 121–130 行）和 help_text 翻譯（第 191–201 行）。 |

### 第 3 節（不做 / 不可改）
- `TYPE_CHOICES` 編號和次序沒有改（diff 沒有動 models.py:105–108）。系統配方和價錢沒有改。
- 舊的計價紀錄和報價沒有回寫：`history/recorder.py:54`、`quotes/services.py:97` 只在建立時存 `str(system)` 的文字。這次改動沒有加任何回寫程式。
- 沒有做「只改某一個系統的名稱」。

## 問題
| 嚴重程度 | 檔案:行 | 問題 | 建議 |
|---|---|---|---|
| 中 | `estimator/migrations/0014_system_type_name.py`（未追蹤）、`estimator/tests/test_system_type_names.py`（未追蹤） | 這兩個新檔案還沒有被 git 追蹤。如果 commit 時只加了已修改的檔案（例如用 `git commit -a`），migration 就不會進入 `production`。情況：部署後 `estimator_systemtypename` 表不存在，`FireSystem.__str__` → `name_for` 會出 ProgrammingError，計價頁（views.py:123）、系統管理的系統列表、計價紀錄和報價的儲存全部會出 500 錯誤。 | commit 時確認兩個新檔案都已 `git add`。部署後要執行 `migrate`。 |
| 中 | `estimator/migrations/0014_system_type_name.py:27–29` | 在 production 上編號正確（接 `0013_vent_duct`）。但 AI 分支 `feature/deployment-with-docker` 已有 `0014_activity_report_answer` … `0017_merge_vent_duct`。情況：把 production 合併到 AI 分支後，estimator 會有兩個葉節點（`0014_system_type_name` 和 `0017_merge_vent_duct`），`migrate` 會報 "Conflicting migrations detected"，AI 分支的伺服器不能啟動，直到加了 merge migration。 | 合併到 AI 分支時，在 AI 分支加一個 `0018_merge_system_type_name`（依賴上述兩者），做法和之前的 `0017_merge_vent_duct` 一樣。不用改 production 的 0014。 |
| 低 | `estimator/admin.py:335`；`estimator/models.py:213` | 「類型編號」欄顯示的不是數字。`system_type` 有 choices，Django 列表會顯示 `get_system_type_display()`，也就是英文預設名稱，所以「類型編號」欄和「預設名稱」欄內容一樣。管理員看不到編號。 | 改為顯示 `obj.system_type` 數字的欄，或把欄名改為「類型」。改法屬於畫面決定，先問用戶。 |
| 低 | `estimator/models.py:140–144、234–237` | 每次 `str(system)` 都查一次資料庫。系統管理「系統」列表（admin.py:293 的 `__str__`）每行多一次查詢；任何 FireSystem 下拉選單也一樣（N+1）。現時系統數量少，影響很小。 | 現時可以接受。如果日後數量變多，可以在 request 內暫存 `choices()` 的結果。 |
| 低 | `estimator/admin.py:294`；`estimator/models.py:115` | 名稱未全面一致。「系統」列表的 `system_type` 篩選器，和系統編輯頁的「系統」下拉選單，仍然顯示 `TYPE_CHOICES` 的預設英文名稱，不跟新名稱改。簡報只要求 `str(system)` 和計價頁下拉選單，所以不算不符，但管理員可能會覺得奇怪。 | 由用戶決定是否要統一（屬於設計決定）。 |
| 低 | `estimator/translations_en.py:637`；`estimator/models.py:221–222` | 單數和複數的 `verbose_name` 都用「系統名稱」→ "System names"。英文介面會出現 "Add System names"、"Change System names" 這類句子。 | 可以考慮單數用另一個 key（例如「系統名稱設定」→ "System name"），或接受現狀。 |

## 較小的建議
- `history/recorder.py:55–56`：計價紀錄合併重複的 key 包括 `system_label`。改名後 10 分鐘內用同一條件再計，會新增一筆紀錄，而不是更新舊的那筆。影響很小，知道就可以。
- 新紀錄和報價存的名稱，是建立當時介面語言的名稱（以前 `str(system)` 的時數部分已經跟語言改變，所以這不是新行為）。Excel 內的標題（`estimator/export.py:60`）會顯示新名稱，檔案名稱仍用英文預設名稱（views.py:175–176，測試第 121–130 行），符合簡報第 2.5 點。
- 新增頁可以「新增」行。8 個類型都已有行，所以新增會被 `unique` 擋住，沒有害處。如果想更清楚，可考慮停用新增（`has_add_permission` 回傳 False），因為 `seed_data` 會自動補上新類型。
- 驗收第 7 項建議加一個測試，用 `call_command("makemigrations", "--check", "--dry-run")`，以後不用靠人手檢查。

## 副作用
- **現有計算、配方、價錢：**沒有改動。
- **安全：**新頁面只在 Django admin，要登入並是 staff，還要有模型權限。`seed_data` 沒有把 `systemtypename` 權限加入「估價員」或「價錢管理員」群組，所以預設只有 superuser 可改。這頁不涉及價錢，沒有新的公開網址，也沒有讀寫機密檔案。
- **翻譯：**新的介面文字都經 `tl()`，英文在 translations_en.py:636–641，沒有重複的 key。「中文名稱」（第 414 行）和「英文名稱」（第 125 行）用已有的 key。
- **註解：**全部用繁體中文。
- **seed_data：**只新增（`get_or_create`），不覆蓋。
- **已有資料：**migration 為 8 個類型各建立一行，名稱留空，所以畫面和現時一樣。還原 migration 時 RunPython 是 noop，然後刪除整個表，沒有問題。
- **下拉選單：**次序不變。已停用的類型仍然隱藏（views.py:119–123）。

## 結論
**可以合併**：簡報第 4 節第 1–6、8 項都通過，也沒有違反第 3 節。合併前要做三件事：
1. 執行 `makemigrations --check --dry-run`，確認第 7 項。
2. commit 時加入兩個未追蹤的新檔案。
3. 日後把這個分支合併到 AI 分支時，加一個 merge migration。

相關檔案：
- C:\fireboard\docs\briefs\system_type_names.md
- C:\fireboard\estimator\models.py
- C:\fireboard\estimator\admin.py
- C:\fireboard\estimator\views.py
- C:\fireboard\estimator\management\commands\seed_data.py
- C:\fireboard\estimator\translations_en.py
- C:\fireboard\estimator\migrations\0014_system_type_name.py
- C:\fireboard\estimator\tests\test_system_type_names.py
