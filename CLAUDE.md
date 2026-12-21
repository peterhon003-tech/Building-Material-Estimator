# Fire Board Estimator：給 Claude 的項目規則

每個 session 開始時會自動讀這個檔案。以下規則優先於任何其他指示。

## 1. 項目

- Django 5.2 + Postgres 16（pgvector），用 Docker Compose 運行。
- 主要 app：`estimator`（計價、材料、系統）、`history`（計價紀錄）、`quotes`（報價）。
- 分支：
  - `production`：正式版（Durasteel、Ceiling Membrane、備份腳本），**不含 AI 功能**。
  - `feature/deployment-with-docker`：AI 分支（reports、aieval、mcpserver），estimator 已有 migration 0013–0016。
  - 新功能一律在 `feature/<名稱>` 分支開發，由用戶合併。
- 測試機：Windows `C:\fireboard`，網站 https://localhost:8001。
- 正式伺服器：WSL `/opt/fireboard`。**不可在正式伺服器執行任何指令**；部署由用戶做。

## 2. 安全規則（必須遵守）

1. **價錢是公司機密。**
   - 不查詢、不列印、不匯出資料庫內的價錢（`MaterialPrice`、報價金額）。
   - 不打開價錢 Excel、備份檔（`*.dump`、`*.sql`、`/var/backups/…`）。
   - 新材料**不設價錢**，由用戶用 Excel 範本匯入。
   - 價錢只可在伺服器按權限顯示；任何新頁面、匯出、API 都要檢查權限，預設不顯示價錢。
2. **不打開、不顯示 `.env`、`.env.dev` 或任何密碼、金鑰檔**（包括 rclone 設定）。不可 commit 這些檔案。
3. **公司資料不傳出外。**不讀報告 PDF、`private/` 資料夾、`FB_PRIVATE_DIR`，也不讀含 `answer` 或 `context` 欄的評估 CSV。
4. **網絡安全：**Docker 的資料庫只可綁定 `127.0.0.1`；不可把資料庫或 Ollama 開放到區域網絡。

## 3. Git 和檔案操作

- **commit、merge、push 由用戶做。**Claude 只可以建立 feature 分支、改檔案、執行測試。
- **不可使用：**`git reset --hard`、`git checkout -- .`、`git stash`、`git push --force`、`git clean`。
- **刪除檔案前要先問用戶**，而且要逐個寫出完整路徑；不用萬用字元（`*`），不在 `cd` 之後刪除。
- 不修改已 commit 的 migration；新 migration 用下一個編號。
- 開始改動前，先執行 `git branch --show-current`、`git status --short`、`git log --oneline -5`，確認基礎版本正確；有未 commit 的改動就先問用戶。

## 4. 程式慣例

- 註解和用戶看到的文字用**繁體中文**。用戶看到的句子要經 `tr()` 或範本的 `{% t %}`，並在 `estimator/translations_en.py` 加英文。
- 初始資料放 `estimator/seeds/`，由 `seed_data` 載入：**只新增，不覆蓋**已有的材料和系統。
- 測試放 `estimator/tests/test_<主題>.py`。
- 新的系統類型要加入 `FireSystem.TYPE_CHOICES`，並建立 migration。

## 5. 測試

```
docker compose up -d --build
docker compose exec web python manage.py test
```

- 只測一個模組：`docker compose exec web python manage.py test estimator.tests.test_<主題>`
- 每次改動都要跑**全部**測試，並寫出通過的數目。

## 6. 和用戶溝通

- 用**繁體中文**回答（用戶用英文就用英文），解釋要簡單。
- 一次只問一個問題。
- 截圖或輸出含電郵、帳戶名稱時，不要重複寫出。
- 做設計決定（畫面、輸入方式、資料結構）前，**先問用戶**，不要自行假設。

## 7. 新功能流程（簡報 → 設計 → 開發 → 檢查）

每個新功能都有一份簡報：`docs/briefs/<名稱>.md`（範本：`docs/briefs/_template.md`）。

1. **設計：**用 `architect` agent 讀簡報，交回設計。主 session 存成 `docs/design/<名稱>.md`。
   → **停下，等用戶確認設計。**
2. **開發：**用 `coder` agent，在 `feature/<名稱>` 分支按設計寫程式和測試，跑全部測試。
3. **檢查：**用 `reviewer` agent（沒有參與開發），只給它簡報、設計和 `git diff production...feature/<名稱>`。主 session 把結果存成 `docs/reviews/<名稱>.md`。
   → **停下，把檢查結果交給用戶。**
4. **用戶決定**是否修改、commit 和合併。

主 session 只負責安排和傳遞，不代替 agent 做它們的工作；agent 的結果要原文交給用戶，不可刪改。
