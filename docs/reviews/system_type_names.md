# 檢查結果：system_type_names

## 範圍
- 分支是 `feature/system-type-names`。HEAD 和 `production` 同為 `7632f1c`，所以 `git diff production...HEAD` 是空的，全部改動**未 commit**。
- 這次檢查的是**工作目錄**：
  - 5 個已改檔案：`estimator/admin.py`、`estimator/management/commands/seed_data.py`、`estimator/models.py`、`estimator/translations_en.py`、`estimator/views.py`。比較時忽略了 CRLF 行尾差異。
  - 2 個未追蹤檔案，已全文閱讀：`estimator/migrations/0014_system_type_name.py`、`estimator/tests/test_system_type_names.py`。
- 沒有 `docs/design/system_type_names.md`（簡報第 4 行的流程也沒有列設計一步），所以只按簡報核對。
- 按用戶指示，沒有執行測試、docker 或 manage.py。以下結論來自閱讀程式。
- 沒有打開 `docs/reviews/`。

## 測試
**用戶回報測試通過**，沒有提供通過數目。檢查員沒有執行，不能自行證實。

## 驗收清單
| # | 項目 | 結果 | 根據 |
|---|---|---|---|
| 1 | 名稱留空時，現有測試不用修改就通過 | 通過（測試結果按用戶回報） | `git status` 顯示沒有修改任何現有測試檔。兩個名稱都空時直接傳回預設名稱（`estimator/models.py:197-198`），沒有該行時也一樣（`models.py:236-237`）。 |
| 2 | 改類型 1，Promat 和 Durasteel 的 1 / 2 / 4 小時都改名；其他類型不變 | 通過 | `__str__` 只按 `system_type` 取名，與品牌和時間無關（`models.py:139-144`）。測試 `test_system_type_names.py:32-46` 逐一檢查 6 個組合，並檢查類型 3 不變。 |
| 3 | 三種語言的顯示規則 | 通過 | `pick_type_name`（`models.py:187-203`）符合簡報第 2 節第 2 點，簡體用現有的 `to_simplified`。測試在 `test_system_type_names.py:49-74`。 |
| 4 | 下拉選單用新名稱，次序不變 | 通過 | `estimator/views.py:123` 用 `SystemTypeName.choices()`，它按 `TYPE_CHOICES` 排列，只查一次（`models.py:240-244`）。測試在 `test_system_type_names.py:76-82`、`99-112`。頁面 JS 用編號判斷，只用 `data-label` 顯示文字（`templates/estimator/calculator.html:290-296`），改名不影響選單運作。 |
| 5 | 「系統名稱」頁可列表修改並儲存；刪除 403 | 通過 | `estimator/admin.py:337`（`list_editable`）、`admin.py:355-356`（不可刪除）、`admin.py:350-353`（已有的行，類型編號唯讀）。測試在 `test_system_type_names.py:152-185`。 |
| 6 | 重覆執行 `seed_data`，每個類型只有一行 | 通過 | `seed_data.py:216-217` 用 `get_or_create`，欄位也有 `unique=True`（`models.py:213`）。測試在 `test_system_type_names.py:207-217`，同時證明不覆蓋已改的名稱。 |
| 7 | `makemigrations --check --dry-run` 沒有改動 | 未能檢查 | 要執行 manage.py 才能確定，用戶的回報也沒有提及這一項。靜態比對 `0014_system_type_name.py:32-48` 和 `models.py:213-222`，欄位、choices、說明文字、ordering 和主鍵類型都一致，預計會通過。 |
| 8 | 新測試覆蓋 2–6 | 通過 | 每項都有對應測試。其中一個斷言較弱，見問題 2。 |

### 簡報第 2、3 節
| 要求 | 結果 | 根據 |
|---|---|---|
| Excel 檔案名保留英文預設名稱 | 符合 | `views.py:175-176`；測試 `test_system_type_names.py:121-130`。一般匯出和調整後匯出共用同一函數（`views.py:169`、`217`）。 |
| Migration 為 8 個類型各建一行 | 符合 | `0014_system_type_name.py:18-22`、`49`；測試 `test_system_type_names.py:219-223`。 |
| 新文字有英文，沒有重複 key | 符合 | `translations_en.py:636-641`；以語法分析檢查整個對照表，沒有重複 key。 |
| 顯示「預設名稱」作參考 | 符合，但欄位重複 | 見問題 1。 |
| 不改類型編號、次序、配方、價錢 | 符合 | `TYPE_CHOICES`（`models.py:105-108`）沒有改動；diff 沒有涉及配方或價錢。 |
| 不回寫舊紀錄和報價 | 符合 | 兩者存的是文字欄 `system_label`（`history/models.py:16`、`quotes/models.py:84`），這次沒有程式更新它們。 |

## 問題
沒有發現高或中嚴重程度的問題。

| 嚴重程度（高/中/低） | 檔案:行 | 問題 | 建議 |
|---|---|---|---|
| 低 | `estimator/admin.py:335`、`estimator/models.py:213` | **「類型編號」欄不顯示編號。**這個欄位有 choices，Django 列表會顯示選項文字。所以「類型編號」和「預設名稱」兩欄都是 "Enclosure for Ceiling"，頁面看不到 1、3、4 等編號。修改頁的唯讀欄也一樣。 | 列表改用一個傳回 `obj.system_type` 數字的顯示方法，或者刪去其中一欄。 |
| 低 | `estimator/tests/test_system_type_names.py:149` | **斷言不能證明「預設名稱」欄存在。**因為問題 1，刪去 `default_name` 欄後，頁面仍有 "Enclosure for Ceiling"，測試照樣通過。 | 檢查 `default_name` 在 `list_display` 內，或檢查該欄的儲存格。 |
| 低 | `estimator/admin.py:294`、`estimator/models.py:115` | **系統管理「系統」頁會新舊名稱並存。**類型 1 改名後，列表顯示「天花防火箱」，但右邊篩選器和修改頁的「系統」選單仍是 "Enclosure for Ceiling"。簡報沒有明文要求改這兩處。 | 請用戶決定是否接受。要改的話，可用 `SystemTypeName.choices()` 做篩選器和表單選項。 |
| 低 | `estimator/models.py:139-144`、`estimator/views.py:399-400` | **每次 `str(system)` 都查一次資料庫。**價錢 Excel 匯入預覽（`views.py:449`）會對每個啟用系統的每個項目執行一次。按 seeds 計算，全部系統已建立時約有 217 個項目，即多約 217 次查詢。「系統」列表也會每行多一次，約 22 次。結果正確，只是較慢。 | `_materials_lookup` 按 `system_id` 暫存名稱，每個系統只取一次。 |
| 低 | `estimator/models.py:214-217` | **可以把兩個類型改成同一名稱。**例如類型 5 和 6 都叫「天花膜系統」，計價頁會有兩個相同選項，用戶分不出，可能選錯系統。 | 儲存時檢查重複（包括和其他類型的預設名稱比較），或者只顯示警告。 |

## 副作用
- **計算和價錢：**沒有影響。改動不涉及計算或價錢權限，沒有新增前台網址。
- **權限：**「系統名稱」頁沿用 Django 系統管理的登入和權限。`seed_data` 沒有把新權限給「計價」或「價錢管理員」群組（`seed_data.py:24-26`），所以預設只有超級用戶可以改名。
- **匯出：**Excel 檔案名不變，但檔案內的標題會用新名稱（`estimator/export.py:60`），符合「所有用 `str(system)` 的地方」。
- **計價紀錄：**舊紀錄保留舊名稱。改名後 10 分鐘內用相同條件再計，會新增一筆而不是更新舊的一筆，因為去重條件包括 `system_label`（`history/recorder.py:55-57`）。按系統排序時，新舊名稱會分開。
- **報價：**由計價紀錄轉為報價時沿用紀錄的舊名稱（`quotes/services.py:132`），由計價頁加入則用當時的新名稱（`quotes/views.py:148`）。目前沒有測試鎖定「改名後舊紀錄不變」，簡報也沒有要求。
- **日後合併到 `feature/deployment-with-docker`（不影響合併到 `production`）：**
  - **要新增 merge migration。**該分支已有 `0014_activity_report_answer` 至 `0017_merge_vent_duct`。`0014_system_type_name` 只依賴 `0013_vent_duct`，合併後會有兩個末端。不處理的話，`migrate` 會報錯，而 `entrypoint.sh` 有 `set -e`，網站不能啟動。新的 merge migration 可用編號 0018。
  - **AI 工具仍用舊名稱。**該分支的 `mcpserver/matching.py:59`、`185`、`201`、`209`、`233` 和 `mcpserver/tools.py:52` 用 `get_system_type_display()`。改名後，系統清單顯示舊名稱，計價結果卻顯示新名稱；用戶輸入「天花防火箱」會得到「找不到系統」。合併時要一併修改。

## 結論
可以合併（合併到 `production`）：第 1–6 和第 8 項符合要求，只有低嚴重程度的問題；合併前請用戶先執行 `makemigrations --check --dry-run`，確認第 7 項。
