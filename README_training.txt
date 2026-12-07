微調（QLoRA）訓練資料
=====================

一、這是甚麼
------------
微調要一批「問題 + 原文 + 理想答案」。這裏的兩個指令幫你半自動地準備：

  export_training_data   從報告原文自動擬問題，用網站同一套搜尋和規則擬答案草稿 → 給人手核對
  build_training_data    把核對好的資料轉成 Unsloth 用的 train.jsonl 和 validation.jsonl

模型學的是「怎樣讀 Fireboard 給它的原文、照規則回答」（繁體、簡短、註明出處、找不到就說找不到），
不是記住報告內容。報告更新了也不用重新訓練。

評估題目（evaluation\reports_questions.csv）答案所在的頁數：
  - 不會用來擬訓練題目；
  - 也會從每條訓練資料的「原文」中剔除（搜尋結果剔除後重新編號），模型在訓練中完全看不到；
否則評估分數會失真（等於考試前看了答案）。build_training_data 會再檢查一次，發現就警告。

二、匯出草稿
------------
（建議先停 worker；擬題目用較強的模型，例如 qwen3.5:4b）
    docker compose stop worker

先試 10 條，看看質素：
    docker compose exec web python manage.py export_training_data --count 10 --model qwen3.5:4b --think off --timeout 120

滿意後做一批（約 240 條，每條約 10–20 秒，總共約 1 小時）：
    docker compose exec web python manage.py export_training_data --count 240 --model qwen3.5:4b --think off --timeout 120

    docker compose start worker

選項：
    --count 240        總題數
    --not-found 0.15   「找不到」題目的比例
    --english 0.2      英文問題的比例
    --chat-url URL     用另一部電腦的 Ollama
    --seed 1           同一個數字 = 抽同一批段落；想要另一批就換數字

輸出在容器的 /app/private/training/：
    日期_review.csv      核對用
    日期_context.jsonl   每題交給模型的完整內容（不用打開）

三、核對（最重要）
------------------
複製到 Windows：
    docker compose cp web:/app/private/training C:\fireboard_training

用 Excel 打開 日期_review.csv，逐行：
  - 問題合理、草稿答案正確 → approved 填 Y
  - 答案要改 → 把正確答案寫在 final_answer（保留 [1] [2] 出處編號），approved 填 Y
  - 問題不好（太含糊、原文是亂碼、問題和原文無關）→ approved 留空（不會用）
  - kind = not_found 的題目：確認報告真的沒有這資料，答案應是「報告中找不到相關資料。」
  - source_found = N：搜尋沒有找到擬題用的那段原文，答案很可能不對，要特別小心
理想答案的原則：繁體中文（英文問題用英文）、簡短、數字照抄原文、每項資料後面註明 [編號]、
不加問題沒有問的資料。
另存時選「CSV UTF-8（逗號分隔）」，例如存成 reviewed.csv。目標：至少 200 條 approved。

四、轉成訓練檔
--------------
    docker compose cp C:\fireboard_training\reviewed.csv web:/app/private/training/reviewed.csv
    docker compose exec web python manage.py build_training_data --review /app/private/training/reviewed.csv --context /app/private/training/日期_context.jsonl
    docker compose cp web:/app/private/training C:\fireboard_training

得到 train.jsonl（訓練）和 validation.jsonl（約 10%，訓練時檢查有沒有死記）。
如果畫面顯示「原文包括評估題目的答案頁」，可以加 --drop-leaks 略過那些資料。
每行一條：{"messages": [system 規則, user 原文+問題, assistant 理想答案]}，Unsloth 可以直接讀取。

五、保密
--------
這些檔案包含報告原文，請和報告 PDF 一樣小心保管：不要上載到雲端、不要用雲端 AI 處理。
