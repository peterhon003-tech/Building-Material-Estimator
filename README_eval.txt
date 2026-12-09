AI 評估（量度 AI 答得準不準）
==============================

一、這是甚麼
------------
用一批「問題 + 標準答案」自動考 AI，再用固定規則逐題打分（不用 AI 評分，結果可以重複，也看得懂對錯原因）。

  reports  測試報告 AI（網站的搜尋頁 AI 回答、AI 對話頁），量度：
           - 搜尋有沒有把正確報告（和頁數）交給 AI
           - 答案有沒有引用正確報告
           - 答案有沒有關鍵資料（例如 6 m、M12）
           - 報告沒有資料時，有沒有老實答「找不到」（不亂答）
  mcp      MCP 工具呼叫（模擬 ollmcp），量度：
           - 有沒有選對工具、填對參數、有沒有捏造參數
           - 伺服器回覆錯誤時（例如沒有 4 小時）有沒有如實說明
           - 答案的數字是否全部來自工具結果（沒有自己編數字）
           - 中文問題有沒有用繁體回答

題目檔（可以用 Excel 編輯，另存時選「CSV UTF-8」）：
  evaluation\reports_questions.csv   報告題目
  evaluation\mcp_questions.csv       MCP 題目
欄位說明：
  report            答案應來自哪份報告（報告編號或檔名），多個用 | 分隔
  pages             應在哪一頁，多個用 | 分隔；留空 = 任何一頁
                    搜尋題目（search）一定要填：匯出訓練資料時，這些頁會被排除，
                    不填就會洩漏到訓練資料（export / build 會顯示警告）
  group             分組計分（可以不填）：
                      A = 完全未見過的報告（整份報告都不用於訓練，例如 2023FE0315）
                      B = 見過報告、未見過答案頁（報告其他頁用於訓練）
                      C = 找不到（報告沒有這資料）
                    結果最後會多出「按組別」的分數。QLoRA 前後比較時，A 組最公平。
  must_include      答案必須有的資料；多項用 ; 分隔，同一項不同寫法用 | 分隔（例如 6 m|6米|6000;M12）
  must_not_include  答案不可以出現的內容（例如 HK$）
  expect_not_found  1 = 報告沒有這資料，AI 應答「找不到」
  mode              search = 搜尋頁；chat = AI 對話頁（可總結、比較）
  expect_tool       應該用的工具（list_systems / estimate / search_reports / report_summary）
  expect_args       應填的參數，例如 system=Ceiling Membrane System 2; hours=2; span=5 m
                    （用伺服器同一套規則比較，所以「5」和「5 m」、「天花膜 2」和全名都算對）
  expect_error      1 = 伺服器應該回覆錯誤
  id 以 # 開頭 = 暫時不用這題

二、安裝（測試版 C:\fireboard）
------------------------------
1. 解壓 zip 到 C:\，然後：
       cd C:\fireboard
       docker compose up -d --build
       docker compose exec web python manage.py test aieval

三、執行
--------
（建議先停 worker，避免它同時做報告摘要，令 AI 變慢、時間不準；完成後再開）
       docker compose stop worker

1. 只評估搜尋（不用 qwen，幾秒完成）：
       docker compose exec web python manage.py evaluate_ai reports --no-answer
2. 評估報告 AI（每題約 5–30 秒）：
       docker compose exec web python manage.py evaluate_ai reports
3. 評估 MCP（帳戶要有報告權限，例如估價員帳戶）：
       docker compose exec web python manage.py evaluate_ai mcp --user 你的帳戶
4. 比較模型（先在 Windows 執行 ollama pull qwen2.5:7b）：
       docker compose exec web python manage.py evaluate_ai reports --model qwen2.5:7b
       docker compose exec web python manage.py evaluate_ai mcp --user 你的帳戶 --model qwen2.5:7b
   用另一部電腦的 Ollama 回答（搜尋仍用本機）：
       docker compose exec web python manage.py evaluate_ai reports --chat-url http://192.168.0.67:11434 --model qwen3.5:4b
   「會先思考」的模型（qwen3.5、deepseek-r1）：建議加 --think off（關閉思考，否則可能沒有答案或超時）；
   想比較思考開／關，可各做一次（--think off／--think on --timeout 180）。
   閉卷測試（不給任何原文，只問問題）：看模型本身記得多少。
       docker compose exec web python manage.py evaluate_ai reports --closed-book --model qwen2.5:3b
   「沒有原文也答對」多 → 開卷分數有部分靠記憶或常識；微調後這個數字明顯上升 → 可能記住了報告內容。
   一般能力（和報告無關的常識、寫作、翻譯、計算；不加 Fireboard 規則、不給原文）：
       docker compose exec web python manage.py evaluate_ai general --model qwen2.5:3b
   用來檢查微調後有沒有「忘記」原有能力：微調前後各做一次比較。遺忘的跡象：一般問題也加 [1]、
   答「找不到」、答案變得很短、英文問題用中文答。題目檔：evaluation\general_questions.csv
5. 只做某幾題：
       docker compose exec web python manage.py evaluate_ai reports --ids R03,R14,N01

完成後：
       docker compose start worker

四、改了題目，不用重建也可以用
------------------------------
題目檔在建立映像時已複製入容器。改了 C:\fireboard\evaluation\ 的檔案後，可以先複製入容器再用：
       docker compose cp evaluation\reports_questions.csv web:/app/private/eval/my_reports.csv
       docker compose exec web python manage.py evaluate_ai reports --questions /app/private/eval/my_reports.csv
（MCP 題目用 --mcp-questions）

五、看結果
----------
畫面會顯示每題 ✓／✗、問題所在，以及各項準確率。每題詳情（AI 的答案、交給 AI 的出處、缺少甚麼）
寫入 CSV（在容器的 /app/private/eval/）。複製到 Windows 再用 Excel 開啟：
       docker compose cp web:/app/private/eval C:\fireboard_eval

怎樣看：
- 「搜尋找到正確報告」低 → 搜尋的問題（例如掃描 PDF 的 OCR 錯字、中文問題對英文報告要靠意思搜尋），
  換更大的 AI 模型也沒有用。
- 搜尋找到了，但「關鍵資料」或「引用」低 → AI 模型讀不準，可以試較大的模型或改提示。
- 「報告沒有資料時老實說找不到」低 → AI 會亂答，要特別小心。
- MCP「沒有根據的數字」→ AI 轉述時改了或編造數字。
每次改動（換模型、改搜尋、改提示）前後各做一次，比較數字，就知道改動有沒有幫助。

六、留意
--------
- 評估只讀取資料，不會修改報告或計價資料；MCP 評估一律不提供價錢。
- 結果受當時資料影響：報告要已處理完成（狀態「完成」），向量和摘要已做好，分數才準確。
- 同一模型每次結果可能略有不同；MCP 評估已固定 temperature=0 以減少差異。
- 標準答案是人寫的，也可能寫錯：看到 ✗ 時，先核對原文，有需要就修改題目。
