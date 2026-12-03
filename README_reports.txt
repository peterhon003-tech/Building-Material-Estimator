測試報告庫（第一階段：上載 PDF + 搜尋；第二階段：AI 回答）
==============================================================

一、這版加了甚麼
----------------
1. 「測試報告」頁（上方選單）：
   - 搜尋：可以用關鍵字（報告編號、型號、數字），也可以用自己的說法發問，中英文都可以。
     結果註明「哪份報告、第幾頁」，按「開啟 PDF（第 N 頁）」直接跳到該頁核對原文。
   - 篩選：品牌、指定報告、是否包括已過期報告。
   - 沒有輸入搜尋字眼時，顯示所有報告的列表。
2. 「上載報告」頁（只限報告管理員）：可以一次上載多個 PDF；
   同一個檔案（內容相同）不會重複加入。上載後在背景處理，頁面會自動更新狀態。
   - 自動填資料：留空的欄位，系統會由 PDF 第 1–2 頁估計：報告編號、標題、品牌、
     測試機構、發出日期、有效期（報告寫的覆核日期，例如 Date of Review）。
     你上載時填了的欄位不會被改；在系統管理改過的欄位，之後重新處理也不會被改回。
     估計出來的資料在「最近上載」標示 *，請核對（尤其掃描件，OCR 可能把 0 讀成 O）。
     找不到的欄位留空，不會亂填。圖則類的 PDF（例如只有一頁圖則）通常估計不到編號，要自己填。
   - OCR：掃描的頁面（抓不到文字）自動用 Tesseract 讀出英文及繁體中文，每頁約 1–3 秒。
     搜尋結果標示「OCR 文字」，提醒可能有錯字，請以 PDF 原文為準。
3. 背景處理（新的 worker 容器）：抽取文字（掃描頁用 OCR）→ 估計報告資料 → 切段 → 經 Ollama（bge-m3）計算向量。
   - 文字一存入就可以用關鍵字搜尋；向量計算好之後，「意思搜尋」才會用得到這份報告。
   - 連接不到 Ollama：報告仍然可以用關鍵字搜尋，worker 會稍後自動補上向量。
   - 搜尋時連接不到 Ollama：自動只用關鍵字搜尋，頁面顯示提示。
4. 計價頁：系統的「測試報告編號」包含某份已上載報告的編號時，旁邊顯示「查看報告」連結。
   例如報告編號填 R23D34-1A，系統的測試報告編號是「R23D34-1A System 2」→ 顯示連結。
5. 系統管理 → 測試報告：修改標題／編號／品牌／有效期、隱藏或顯示、重新處理、刪除。
6. 權限：
   - 「估價員」群組自動有「搜尋及開啟報告」的權限。
   - 新群組「報告管理員」：上載、修改、刪除報告。把負責的同事加入這個群組即可
     （系統管理 → 用戶 → 選擇用戶 → 群組）。要進入「系統管理」頁修改報告，該用戶還要勾選「職員狀態」。
7. 安全：
   - PDF 存放在不公開的 Docker volume（private_data），沒有直接網址；
     一定要登入及有權限才可以開啟，隱藏了的報告只有報告管理員可以開啟。
   - 只接受真正的 PDF（檢查檔案開頭），每個最大 50 MB。
   - PDF 內的文字顯示前會先轉義，不會變成網頁程式碼。
8. 使用紀錄：搜尋（有輸入字眼時）、開啟報告、上載，都會記錄在「系統管理 → 使用紀錄」。
9. 備份：backup_fireboard.sh 每次執行時，把新的 PDF 複製到 C:\fireboard_backup\reports；
   cloud_backup_fireboard.sh 把它們加密上載到 Google Drive（reports 資料夾）。
   資料庫的備份已包括報告資料和文字段，PDF 檔案本身則在 reports 資料夾。

第二階段：AI 回答（qwen2.5:3b，經 Ollama 在本機運行）
   - 搜尋結果上方有「請 AI 根據報告回答」按鈕。AI 只會讀最相關的 6 段原文作答，
     每句後面有 [1] [2] 等出處，按一下就開啟該報告的那一頁 PDF。
   - 原文沒有答案時，AI 會回答「報告中找不到相關資料。」。
   - 用中文問就用繁體中文答，用英文問就用英文答。
   - AI 沒有註明出處、或引用了不存在的出處時，會顯示黃色警告。
   - 每次 AI 回答都會記錄在「系統管理 → AI 回答紀錄」（問題、答案、用了哪些原文、用了多少秒），
     方便之後檢查答案質素。使用紀錄也會記錄「AI 回答測試報告問題」。
   - AI 可能出錯（尤其是 3B 這種細模型），所以一定要按出處核對原文。

AI 對話（「測試報告」頁上方的「AI 對話」按鈕）
   - 像聊天一樣，可以追問，例如先問「2 小時天花用甚麼板？」再問「那 4 小時呢？」。
     AI 會先把追問改寫成完整的搜尋句子（每個 AI 回答下面顯示「搜尋：……」），再搜尋報告作答。
   - 總結／比較整份報告：例如「總結 R22F02-1A」「比較 R22F02-1A 和 R22F02-2A」。
     要在問題中寫出報告編號。worker 會在背景為每份報告預先寫好摘要（每份約 1–3 分鐘，附頁數），
     AI 用這些摘要，再加上該報告中最相關的原文作答。摘要可以在「系統管理 → Test reports」查看，
     也可以用「重新產生所選報告的摘要」重寫。
   - 一般知識：勾選「容許 AI 用一般知識補充」（預設勾選）時，報告沒有寫的內容 AI 可以用一般知識補充，
     這些句子會標示橙色的「一般知識」，不是來自報告，可能有錯。不勾選就只用報告內容。
   - 對話會保留，左邊列出你最近的對話；每個帳戶只看到自己的對話。
     管理員可以在「系統管理 → AI 對話」查看所有對話（只可查看），用來檢查答案質素。

   第一次使用前，在 Windows 下載模型（約 1.9 GB）：
       ollama pull qwen2.5:3b
   然後檢查：
       docker compose exec web python manage.py check_ollama
   應該見到「[OK] AI 回答模型 qwen2.5:3b 已下載」。

二、先在測試版（C:\fireboard，Docker Desktop）試用
--------------------------------------------------
1. 把 zip 解壓到 C:\（會覆蓋 C:\fireboard 內同名的檔案）。用 git status 看看改了哪些檔案。
2. 確認 Ollama 在 Windows 運行中，而且有 bge-m3：
       ollama list
3. 重新建立及啟動（要 --build：會安裝 pypdf 和 OCR 軟件，image 大約多 100 MB，第一次要幾分鐘）：
       cd C:\fireboard
       docker compose up -d --build
4. 檢查：
       docker compose ps                      （應該見到 db、web、worker、caddy 都是 running）
       docker compose logs worker --tail 20   （應該見到「報告處理程序已啟動」）
       docker compose exec web python manage.py check_ollama
5. 執行測試：
       docker compose exec web python manage.py test estimator history quotes reports
6. 用瀏覽器登入 → 上方「測試報告」→「上載報告」，上載一兩份 PDF，等狀態變成「完成」，再試搜尋。
   （用 admin 帳戶就可以；其他帳戶要加入「報告管理員」群組才可以上載。）

大量匯入舊報告（例如 C:\reports 內所有 PDF）：
       docker compose cp C:\reports\. web:/tmp/pdfs
       docker compose exec web python manage.py import_reports /tmp/pdfs --brand Promat
       docker compose exec web rm -rf /tmp/pdfs
   匯入後 worker 會逐份處理。可以在「上載報告」頁看到進度。

三、可以調整的設定（寫在 .env，改完執行 docker compose up -d）
--------------------------------------------------------------
   日常開關不用改 .env：在「系統管理 → 功能開關」勾選／取消「測試報告」或「AI 回答及 AI 對話」，即時生效。
   停用「測試報告」：選單「測試報告」、AI 對話、計價頁的「查看報告」都會消失，報告網址顯示 404，
   worker 暫停（不佔用顯示卡）。報告、摘要、對話等數據全部保留，再勾選即恢復。
   FB_REPORTS_ENABLED=1     伺服器總掣：0 = 強制停用測試報告，功能開關頁也開不到
   FB_OLLAMA_URL=           留空 = 不用 Ollama，只用關鍵字搜尋
                            （不寫這一行 = 測試版預設 http://host.docker.internal:11434）
   FB_EMBED_MODEL=bge-m3    向量模型（換模型要先確認向量長度是 1024，然後在系統管理「重新處理」所有報告）
   FB_REPORT_MAX_MB=50      每個 PDF 最大多少 MB
   FB_REPORT_POLL_SECONDS=5 worker 每隔多少秒檢查新上載的報告
   FB_OLLAMA_QUERY_TIMEOUT=15  搜尋時最多等 Ollama 多少秒，超過就只用關鍵字搜尋
   FB_CHAT_MODEL=qwen2.5:3b AI 回答用的模型；留空 = 不用 AI 回答（只有搜尋）
   FB_ANSWER_AUTO=0         1 = 搜尋後自動產生 AI 回答（不用按按鈕）
   FB_ANSWER_SOURCES=6      給 AI 讀最相關的多少段原文（太多會慢，而且細模型容易混亂）
   FB_CHAT_TIMEOUT=40       AI 最多可以用多少秒
   FB_REPORT_SUMMARY=1      0 = 不為報告寫摘要（「總結／比較」就只用部分原文）
   FB_SUMMARY_IDLE_SECONDS=120  過去多少秒內有人搜尋或用 AI，worker 就暫停寫摘要（用家優先）
   FB_SUMMARY_MAX_ATTEMPTS=3    一份報告的摘要失敗多少次就略過（可在系統管理重新產生）
   FB_CHAT_MAX_TOKENS=700   AI 答案最多多長（防止細模型不停重複）
   FB_CHAT_OLLAMA_URL=      AI 回答用另一部電腦的 Ollama，例如 http://192.168.0.67:11434
                            （留空 = 和搜尋用同一個 FB_OLLAMA_URL；那部電腦要開放 11434 埠並加防火牆限制）
   FB_CHAT_THINK=           「會先思考」的模型（qwen3.5、deepseek-r1）：0 = 關閉思考（較快，建議）；
                            1 = 開啟（較慢，可能要加大 FB_CHAT_MAX_TOKENS 和 FB_CHAT_TIMEOUT）；留空 = 模型預設
   FB_OCR_ENABLED=1         0 = 不做 OCR（掃描頁面就搜尋不到）
   FB_OCR_LANG=eng+chi_tra  OCR 語言（英文 + 繁體中文）
   FB_OCR_DPI=200           掃描頁面轉成圖片的解像度；字太細讀不到可以試 300（會較慢）

四、之後放到正式版（WSL，/opt/fireboard）
------------------------------------------
正式版暫時未連接 Windows 的 Ollama（之後另外設定，即之前說的方案 A）。在那之前可以先用
「只用關鍵字搜尋」：
1. 先在 /opt/fireboard/.env 加一行（留空）：
       FB_OLLAMA_URL=
2. 照平時的步驟部署（備份 → rsync → 去掉 CRLF → docker compose up -d --build）。
   注意：這次 docker-compose.yml 有改動（加了 worker 和 private_data），一定要複製過去；
   rsync 前先比較一下：
       diff /mnt/c/fireboard/docker-compose.yml /opt/fireboard/docker-compose.yml
   backup_fireboard.sh 和 cloud_backup_fireboard.sh 也有改動，複製後同樣要去掉 CRLF：
       sudo sed -i 's/\r$//' /opt/fireboard/*.sh
3. 檢查 docker compose ps 有 worker，再上載一份 PDF 試搜尋。
4. 之後設定好 Ollama 連線，把 FB_OLLAMA_URL 改成 Windows 的網址，docker compose up -d，
   worker 會自動為已上載的報告補上向量，意思搜尋就會開始生效。

五、限制
--------
- AI 回答：qwen2.5:3b 是細模型，答案可能不完整、混淆不同報告或抄錯數字。它只會用找到的 6 段原文，
  所以搜尋找不到的資料，AI 也答不到。4GB 顯示卡同時載入 bge-m3 和 qwen2.5:3b 大約用 3.5 GB；
  如果顯示卡記憶體不足，Ollama 會輪流載入，第一次回答會較慢（約 10–40 秒）。
- 掃描件用 OCR 讀出的文字可能有錯字（例如 0 和 O、1 和 l），圖則頁（細字、旋轉的字）錯得較多，
  所以這些頁面有時會搜尋不到。上載頁會顯示「有文字的頁數／總頁數」和 OCR 頁數。
- 自動填資料是按常見報告格式寫的規則（例如 SIRIM、RED 的報告）。新的測試機構格式估計不到時，
  把一兩份樣本給我，在 reports/details.py 加規則即可。
- 搜尋結果只是原文段落，請按「開啟 PDF」核對；報告是否適用仍要自己判斷。
- 停用：在 config/settings.py 的 INSTALLED_APPS 刪除 "reports"，及在 config/urls.py 刪除
  path("reports/", ...) 一行；資料庫的資料會保留。
