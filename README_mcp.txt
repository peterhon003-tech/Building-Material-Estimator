fireboard MCP 伺服器（給自己學習和使用，配合 ollmcp + Ollama）
================================================================

一、這是甚麼
------------
讓 MCP 客戶端（例如 ollmcp）的本地 AI 模型，可以使用計價系統的四個工具：

  list_systems     列出可計價的系統、耐火時間、要提供的資料
  estimate         計算材料用量（系統、耐火時間、跨度／牆高、面積）
  search_reports   搜尋測試報告原文（最相關的 3 段，註明報告和頁數）
  report_summary   取得一份報告的摘要

全部只讀取和計算，不會修改任何資料。用的是網站同一套程式，所以結果和計價頁一樣。

二、運作方式
------------
  ollmcp（你的電腦）⇄ Ollama：qwen2.5:3b（選工具、寫答案）
     ⇅ stdio（經 docker compose exec，不經網絡，不用開埠號）
  web 容器內的 python manage.py mcp_server（MCP 伺服器）
     ⇅ 直接使用 estimator/services.py、reports/search.py
  資料庫 + Ollama：bge-m3（搜尋報告時）

- ollmcp 會自己啟動 MCP 伺服器，不用另外開。
- 參數由伺服器用固定規則對上選項（mcpserver/matching.py），例如：
    「天花膜 2」→ Ceiling Membrane System 2；「兩個鐘」→ 2 小時；「5.2」→ 跨度 5200 mm → 按 5.5 m 計算
  對不上時不會猜，會把可選項目交回給 AI。
- MCP 協定是自己寫的（mcpserver/protocol.py，約 100 行），沒有用 SDK，方便看清楚每個訊息。

三、權限和安全
--------------
- 以 --user 指定的帳戶權限運作（例如沒有報告權限就不能搜尋報告）。
- 價錢：預設不提供。要同時符合以下三樣才提供：
    .env 寫 FB_MCP_ALLOW_PRICES=1；帳戶有價錢權限；啟動時加 --prices。
  （只用本地 AI 時才考慮開啟；雲端 AI 會把工具結果送到服務商。）
- 每次工具呼叫都記錄在「系統管理 → 使用紀錄」，動作是「MCP 工具」。
- 只有可以在這部電腦執行 docker 指令的人才可以使用。
- 測試報告功能停用時（功能開關），報告工具會回覆「已停用」。

四、安裝和使用（測試版 C:\fireboard）
------------------------------------
1. 解壓 zip 到 C:\，然後：
       cd C:\fireboard
       docker compose up -d --build
       docker compose exec web python manage.py test mcpserver

2. 自己先試一次 MCP 伺服器（可以看到原始的 MCP 訊息）：
       docker compose exec -T web python manage.py mcp_server --user 你的帳戶
   畫面顯示「fireboard MCP 伺服器已啟動」後，貼上以下一行再按 Enter：
       {"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"list_systems","arguments":{}}}
   會回覆一行 JSON。按 Ctrl+C 結束。

3. 安裝 ollmcp（Windows 要先有 Python 3.10 或以上）：
       pip install --upgrade ollmcp

4. 建立設定檔 C:\fireboard_mcp\fireboard_mcp.json（路徑中的 \ 要寫成 \\）：
       {
         "mcpServers": {
           "fireboard": {
             "command": "docker",
             "args": ["compose", "-f", "C:\\fireboard\\docker-compose.yml", "exec", "-T",
                      "web", "python", "manage.py", "mcp_server", "--user", "你的帳戶"]
           }
         }
       }
   -T 很重要：令 stdin / stdout 成為純粹的資料管道。

5. 啟動：
       ollmcp --servers-json C:\fireboard_mcp\fireboard_mcp.json --model qwen2.5:3b
   （參數名稱如有不同，請看 ollmcp --help。）

6. 試問：
       有甚麼系統可以計價？
       Ceiling Membrane System 2，2 小時，跨度 5 米，120 平方米要甚麼材料？
       天花膜 4 小時跨度 4.5 米要甚麼料？
       報告中 RHS 跨度有甚麼規定？
       總結 R22F02-1A
   ollmcp 會顯示 AI 選了哪個工具、填了甚麼參數，方便檢查。

五、留意
--------
- qwen2.5:3b 是細模型，有時會選錯工具或填錯參數。伺服器會把錯誤和可選項目交回給它，
  通常它會自己再試；不行的話，把問題寫得更清楚（例如寫出系統全名）。
- ollmcp 的 qwen 和伺服器搜尋報告時用的 bge-m3 共用同一張顯示卡，第一次會較慢。
- 這份說明只適用於測試版。正式版的 docker 在 WSL 內，要另外處理權限，需要時再告訴我。
