# 檢查結果：system_type_names

## 測試
用戶表示測試已全部通過；本次檢查按指示沒有執行測試。下面引用的測試名稱都出自 `estimator/tests/test_system_type_names.py`。這個檔案未 commit。

另外兩點：
- `docs/design/system_type_names.md` 不存在。`docs/design/README.md` 寫明「每個功能一份：<名稱>.md，由 architect agent 寫，用戶確認」，所以這次功能本應有設計文件。今次只能按簡報核對。
- 檢查的是工作目錄，不是 commit。分支 `feature/system-type-names` 的 HEAD 和 `production` 都是 `7632f1c`，所以 `git diff production...feature/system-type-names` 是空的。所有改動都未 commit：改了 5 個檔案，另有 2 個新檔案未加入 git。

## 驗收清單
| # | 項目 | 結果 | 根據 |
|---|---|---|---|
| 1 | 名稱全部留空時，現有測試不用修改就通過 | 通過（按用戶報告） | 現有測試檔沒有改動（`git status` 只有 5 個程式檔改了）。名稱留空時，`pick_type_name` 會用回 `TYPE_CHOICES` 的名稱（models.py:187–203），所以 `str(system)` 和改動前一樣。`test_views.py:234 test_type_choices_order` 沒有改。 |
| 2 | 改類型 1 的名稱後，Promat 和 Durasteel 的 1 / 2 / 4 小時都顯示新名稱，其他類型不變 | 通過 | `test_rename_type_applies_to_all_brands_and_hours`（test 檔 32–46 行）。`FireSystem.__str__` 改用 `type_name()`（models.py:139–144）。 |
| 3 | 三種語言的顯示規則（包括簡體轉換、英文留空用中文） | 通過 | `pick_type_name`（models.py:187–203）用現有的 `to_simplified`。測試：`test_traditional_uses_chinese_then_english`、`test_simplified_converts_chinese`、`test_english_uses_english_then_chinese`、`test_pick_type_name_rules`、`test_blank_names_use_default`。 |
| 4 | 計價頁下拉選單顯示新名稱，次序和 `TYPE_CHOICES` 相同，只查一次資料庫 | 通過 | views.py:123 用 `SystemTypeName.choices()`。models.py:240–244 用一次 `values_list` 查詢，再按 `TYPE_CHOICES` 排次序。測試：`test_choices_one_query_and_order`（`assertNumQueries(1)`）、`test_dropdown_shows_new_names_in_type_choices_order`、`test_dropdown_english_interface`。 |
| 5 | 系統管理「系統名稱」頁可列表修改並儲存；刪除被拒絕（403） | 通過 | admin.py:329–357：`list_editable`；已有的行 `system_type` 只可讀（350–353）；`has_delete_permission` 傳回 False（355）。測試：`test_changelist_lists_all_types_with_default_name`、`test_list_editable_save`、`test_change_form_type_number_read_only`、`test_delete_forbidden`（403，也沒有 `delete_selected`）。 |
| 6 | `seed_data` 重覆執行，每個類型仍然只有一行 | 通過 | seed_data.py:215–217 用 `get_or_create`，不覆蓋已有名稱。測試：`test_seed_twice_one_row_per_type`，也包括「缺一行會補回」。 |
| 7 | `makemigrations --check --dry-run` 顯示 "No changes detected" | 未能檢查 | 按指示沒有執行 manage.py，測試裏也沒有這項檢查。只做了靜態核對：0014 寫死的 `TYPE_CHOICES`（0014:6–15）和 models.py:105–108 一致；欄位、`unique`、`max_length`、`blank`、`help_text`、`ordering`、`verbose_name` 都和 model 對應；`verbose_name` 寫成中文原文，和 0013 的寫法相同。需要用戶執行一次確認。 |
| 8 | 新增測試覆蓋 2–6 項 | 通過 | 測試檔分 5 組：`TypeNameDisplayTests`、`CalculatorPageTests`、`AdminTests`、`SeedTests`、`HelpTextTests`，覆蓋第 2–6 項。另外測試了 Excel 檔案名稱（`test_excel_filename_keeps_english_default_name`）和 migration 建立的空行（`test_migration_created_blank_rows`）。 |

簡報第 2 節其他要求：
- Excel 檔案名稱保留英文名稱：views.py:175–176 用 `default_type_name`。通過。
- 新增的介面文字都有英文：translations_en.py:636–641 加了 5 個 key，沒有重複。「中文名稱」(translations_en.py:414) 和「英文名稱」(translations_en.py:125) 本來已有，沒有再加。通過。
- Migration 為現有 8 個類型各建立一行：0014 的 `create_rows` 加上 `RunPython`（0014:18–22、49）；依賴 `0013_vent_duct`（0014:27–28），而 0013 是 production 最新的 migration。通過。

## 問題
| 嚴重程度（高/中/低） | 檔案:行 | 問題 | 建議 |
|---|---|---|---|
| 中 | 整個分支（HEAD = production = 7632f1c） | 所有改動都未 commit。新檔案 `estimator/migrations/0014_system_type_name.py` 和 `estimator/tests/test_system_type_names.py` 未加入 git，遺漏一個就會令 migration 或測試失效。 | 用戶 commit 時要確認這 7 個檔案全部加入。 |
| 中 | docs/design/（缺 `system_type_names.md`） | 沒有設計文件。CLAUDE.md 第 7 節規定先由 architect 寫設計、用戶確認後才開發。今次跳過了這一步，資料結構（新表、名稱規則、管理頁做法）沒有經用戶確認的設計文件。 | 用戶決定是否補寫設計文件，或者確認簡報已足夠。 |
| 中 | estimator/migrations/0014_system_type_name.py:27–28 | 和 AI 分支的 migration 會撞號。`feature/deployment-with-docker` 已有 `0014_activity_report_answer` 到 `0017_merge_vent_duct`。日後把 production 合併入 AI 分支時，estimator 會有兩個最後的 migration，`migrate` 會報 "Conflicting migrations"。production 本身不受影響。 | 合併入 AI 分支時，執行 `makemigrations --merge` 建立 merge migration（例如 0018）。不要修改已 commit 的 migration。 |
| 低 | estimator/models.py:142–144, 234–237 | 每次 `str(system)` 都查一次資料庫（`name_for`）。系統管理「防火系統」列表用 `__str__`（admin.py:293），每行一次查詢；系統下拉選單也一樣。數量不多，現時影響很小。 | 可以接受。如果日後系統數量多了，可以在 request 內暫存 `choices()` 的結果。 |
| 低 | estimator/admin.py:294；models.py:115 | 名稱未全面一致。「防火系統」列表的 `system_type` 篩選、系統編輯頁的「系統」下拉選單仍然用 `TYPE_CHOICES` 的英文名稱，不會跟新名稱改。簡報只要求 `str(system)` 和計價頁下拉選單，所以這點不算不符，但管理員可能會覺得奇怪。 | 由用戶決定是否需要。這屬於設計決定，應先問用戶。 |
| 低 | estimator/admin.py:335 | 「類型編號」欄顯示的是名稱，不是編號。`system_type` 有 choices，Django 列表會顯示 `get_system_type_display()`，即英文名稱，所以「類型編號」和「預設名稱」兩欄內容一樣。 | 可以改為顯示數字編號（例如加一個顯示 `obj.system_type` 的欄），或把欄名改為「類型」。 |
| 低 | 5 個改了的檔案（admin.py、seed_data.py、models.py、translations_en.py、views.py） | 行尾格式問題：這 5 個檔案在工作目錄是 CRLF，git 庫內是 LF。不忽略 CR 時，`git diff production --stat` 顯示約 2300 行改動；用 `--ignore-cr-at-eol` 只有 120 行新增、7 行刪除。詳情見「副作用」。 | 見「副作用」。 |

## 副作用
- **現有計算：**沒有改任何配方、價錢或計算邏輯，只改了名稱顯示。不受影響。
- **計價紀錄和報價：**`history/recorder.py:54` 和 `quotes/services.py:97` 會把 `str(system)` 存成文字（`system_label`）。舊紀錄不會回寫，符合簡報。新紀錄會存入改名後的名稱，而且是建立紀錄時的介面語言。這是預期的行為。
- **Excel 匯出：**檔案名稱不變（views.py:176）。檔案內的標題（export.py:60 的 `str(s)` / `result.label`）會顯示新名稱，符合簡報「所有用 `str(system)` 的地方」。
- **下拉選單：**計價頁的次序不變，有測試覆蓋。
- **安全：**新表沒有價錢欄位。管理頁要登入系統管理，並受 Django model 權限控制；`seed_data` 沒有把新權限加入「計價員」或「價錢管理」群組，所以預設只有 superuser 可以改。沒有讀寫機密檔案，沒有新網址。
- **已有資料：**migration 只建立新表和 8 行空白資料，`RunPython` 的反向是 `noop`。回退 migration 時新表會被刪除，不影響其他表。
- **行尾 CRLF：**
  - 這部電腦的 git 沒有設定 `core.autocrlf`。`.gitattributes` 只有 `*.sh text eol=lf`。
  - `git ls-files --eol estimator` 顯示 29 個檔案在庫內是 LF、在工作目錄是 CRLF，包括沒有改過的 `export.py`、`services.py`、`0013_vent_duct.py`。這表示整個 checkout 很可能是由 Windows git（`core.autocrlf=true`）建立的。只有今次改過的 5 個檔案，在這部電腦的 git 看來是整個檔案改了。兩個新檔案則是 LF。
  - 如果用戶在 Windows 用 `autocrlf=true` 的 git commit，git 會轉回 LF，diff 就會正常。如果在沒有這個設定的環境 commit，就會把整個檔案改成 CRLF，令 blame 和合併很難做。
  - 建議 commit 前在 Windows 執行 `git config --show-origin core.autocrlf` 確認設定，`git add` 後用 `git diff --cached --stat` 確認只有約 120 行改動。也可以考慮在 `.gitattributes` 加 `*.py text eol=lf`（以及 html/js），統一行尾格式。

## 結論
修改後再檢查。程式本身符合簡報，驗收第 1–6 和第 8 項都通過，沒有發現計算或安全問題。不過改動仍未 commit；第 7 項（`makemigrations --check`）未經確認；沒有設計文件；CRLF 問題要在 commit 前確認。這些處理好後就可以合併。
