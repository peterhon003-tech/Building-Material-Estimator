用 VS Code 運行和除錯防火板系統
================================

這個資料夾已包括 VS Code 設定（.vscode\）：
  launch.json      按 F5 可選的運行方式（見下面）
  settings.json    使用資料夾內的 .venv
  extensions.json  建議安裝的擴充功能（Python、Python Debugger、Django）

一、第一次設定（只做一次）
--------------------------
1. 安裝 Python 3.12（python.org，安裝時勾選「Add python.exe to PATH」）
   和 VS Code。
2. VS Code：檔案 → 開啟資料夾 → C:\fireboard
   右下角提示安裝建議的擴充功能時，按「安裝」。
3. 開啟終端機（Ctrl + `），建立虛擬環境並安裝套件：
     py -3.12 -m venv .venv
     .venv\Scripts\activate
     pip install -r requirements.txt
   （PowerShell 不准執行 activate 時，先輸入：
     Set-ExecutionPolicy -Scope CurrentUser RemoteSigned）
4. Ctrl + Shift + P → Python: Select Interpreter → 揀 .venv

二、兩種運行方式
----------------
A. SQLite（最簡單，不用 Docker）
   數據存在 C:\fireboard\db.sqlite3，和測試版、正式版完全分開。
   第一次：
     python manage.py migrate
     python manage.py seed_data
     python manage.py createsuperuser
   之後按 F5 →「Django：運行網站（SQLite）」，瀏覽器開 http://127.0.0.1:8001
   注意：SQLite 沒有 pgvector，向量搜尋不能用（相關測試會顯示 skipped）。

B. Docker 的 PostgreSQL（有 pgvector，和測試版相同的數據庫）
   1. 複製 .env.dev.example 成 .env.dev，
      把 POSTGRES_PASSWORD 改成和 .env 相同（不要把 .env.dev 提交到 git）。
   2. 把 Docker 的數據庫開放給本機（只限 127.0.0.1:5433）：
        docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d db
   3. F5 →「Django：運行網站（Docker PostgreSQL）」
   注意：這會直接改動測試版的數據。

三、F5 可選的項目
-----------------
  Django：運行網站（SQLite / Docker PostgreSQL）  可設中斷點逐行除錯
  Django：執行測試（SQLite，向量測試會略過）
  Django：執行測試（Docker PostgreSQL + pgvector） 全部測試，包括向量搜尋
  報告庫：檢查 Ollama（check_ollama）             VS Code 直接運行，
                                                  Ollama 網址用 127.0.0.1:11434
  PostgreSQL：1–3                                 migrate、seed_data、createsuperuser

四、除錯小貼士
--------------
* 在程式行號左邊按一下，出現紅點 = 中斷點。F5 運行後，程式停在那裏，
  可以看變數的值；F10 下一行，F11 進入函式，F5 繼續。
* 試試在 reports\embeddings.py 的 embed() 設中斷點，然後運行 check_ollama，
  看 Ollama 回傳的向量。
