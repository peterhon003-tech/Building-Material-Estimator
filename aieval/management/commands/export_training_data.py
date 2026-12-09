"""匯出微調（QLoRA）訓練資料的草稿，給人手核對。

    python manage.py export_training_data --count 240
    python manage.py export_training_data --count 10 --model qwen3.5:4b --think off      # 先試 10 條

做法：
1. 隨機抽報告原文段落（評估題目用過的頁數會排除）；
2. 請本地模型為每段擬一條問題（約 20% 英文）；
3. 用網站同一套搜尋和規則，請本地模型擬答案草稿（搜尋結果會剔除評估題目的答案頁）；
4. 另加「報告沒有的資料」題目（理想答案 = 報告中找不到相關資料。）。

輸出（private/training/）：
    日期_review.csv     用 Excel 核對：approved 填 Y 才會用；答案要改就寫在 final_answer
    日期_context.jsonl  每題交給模型的完整內容（規則 + 原文 + 問題），build_training_data 會用
這些檔案包含報告原文，請和報告 PDF 一樣小心保管，不要上載到雲端。
"""
import csv
import random
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import translation

from estimator.i18n import ZH_HANT
from reports.embeddings import OllamaError

from aieval import training


class Command(BaseCommand):
    help = "匯出微調訓練資料的草稿（給人手核對）。"

    def add_arguments(self, parser):
        parser.add_argument("--count", type=int, default=240, help="總題數（預設 240）")
        parser.add_argument("--not-found", type=float, default=0.15, help="「找不到」題目的比例（預設 0.15）")
        parser.add_argument("--english", type=float, default=0.2, help="英文問題的比例（預設 0.2）")
        parser.add_argument("--model", default="", help="擬題目和答案用的模型（預設 FB_CHAT_MODEL）；建議用較強的模型")
        parser.add_argument("--chat-url", default="", help="用另一部電腦的 Ollama")
        parser.add_argument("--think", choices=["on", "off", "default"], default="", help="思考模型：off = 關閉思考")
        parser.add_argument("--timeout", type=int, default=0, help="每次呼叫 AI 最多等多少秒")
        parser.add_argument("--seed", type=int, default=1, help="隨機種子（同一個數字 = 同一批段落）")
        parser.add_argument("--per-chunk", type=int, default=2, help="每段原文最多擬幾條問題（預設 2）")
        parser.add_argument("--out", default="", help="輸出資料夾（預設 FB_PRIVATE_DIR/training）")

    def handle(self, *args, **opt):
        translation.activate(ZH_HANT)
        if opt["count"] < 1:
            raise CommandError("--count 要大於 0")
        with training.chat_settings(opt["model"], opt["chat_url"], opt["think"], opt["timeout"]):
            self.run(opt)

    def run(self, opt):
        from reports.embeddings import chat_url, installed_models
        model = settings.FB_CHAT_MODEL
        try:
            names = installed_models(base=chat_url())
        except OllamaError as e:
            raise CommandError(f"連接不到 Ollama：{e}")
        if model not in names and f"{model}:latest" not in names:
            raise CommandError(f"Ollama 未有模型 {model}。請先執行：ollama pull {model}")

        n_nf = round(opt["count"] * opt["not_found"])
        n_answer = opt["count"] - n_nf
        chunks = training.candidate_chunks(opt["seed"])
        if not chunks:
            raise CommandError("沒有可用的報告原文（報告要已處理完成及勾選「顯示」）。")
        pages, eval_norms = training.eval_pages()
        self.warn_missing_pages()
        self.stdout.write(f"模型：{model}　可用段落：{len(chunks)}　目標：{n_answer} 條答題 + {n_nf} 條「找不到」")

        out_dir = Path(opt["out"] or Path(settings.FB_PRIVATE_DIR) / "training")
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M")
        review_path = out_dir / f"{stamp}_review.csv"
        context_path = out_dir / f"{stamp}_context.jsonl"
        rnd = random.Random(opt["seed"])
        seen = []                                       # 已擬好的問題（避免重複）

        done = failed = 0
        with open(review_path, "w", newline="", encoding="utf-8-sig") as rf, \
                open(context_path, "w", encoding="utf-8") as cf:
            writer = csv.writer(rf)
            writer.writerow(training.REVIEW_HEADER)

            def save(item):
                writer.writerow(training.review_row(item))
                cf.write(training.context_line(item) + "\n")
                rf.flush()
                cf.flush()                              # 中途停止也保留已完成的部分

            # 段落不夠時，同一段可以再擬不同的問題（最多 --per-chunk 條；太相似的會丟棄）
            for chunk in chunks * max(opt["per_chunk"], 1):
                if done >= n_answer:
                    break
                lang = "en" if rnd.random() < opt["english"] else "zh"
                try:
                    item = training.answer_item(done + 1, chunk, lang, rnd.random() < 0.5, eval_norms, pages, seen)
                except OllamaError as e:
                    failed += 1
                    self.stdout.write(self.style.WARNING(f"  略過 {chunk}：{e}"))
                    if failed >= 5 and done == 0:
                        raise CommandError("連續出錯，請檢查 Ollama 和模型設定。")
                    continue
                if item is None:
                    continue
                done += 1
                save(item)
                mark = "" if item.source_found else "（搜尋沒有找到原段落）"
                self.stdout.write(f"  {item.id} [{item.lang}] {item.question[:60]}{mark}")
            answered = done
            if answered < n_answer:
                self.stdout.write(self.style.WARNING(
                    f"注意：只擬到 {answered} 條答題資料（目標 {n_answer}）：有技術數據、又不是評估題目答案頁的原文段落"
                    f"只有 {len(chunks)} 段。要更多訓練資料，請上載更多測試報告。"))
            for item in training.not_found_items(done + 1, n_nf, opt["seed"], eval_norms, pages):
                save(item)
                done += 1
                self.stdout.write(f"  {item.id} [找不到] {item.question}")

        self.stdout.write(self.style.SUCCESS(f"完成：{done} 條。"))
        self.stdout.write(f"  核對檔：{review_path}")
        self.stdout.write(f"  原文檔：{context_path}")
        self.stdout.write("下一步：複製核對檔到 Windows，用 Excel 核對（approved 填 Y），再用 build_training_data。")

    def warn_missing_pages(self):
        ids = training.rows_without_pages()
        if ids:
            self.stdout.write(self.style.WARNING(
                f"注意：評估題目 {', '.join(ids)} 寫了報告但沒有寫頁數，答案頁不會被排除，可能洩漏到訓練資料。"
                "請在 evaluation/reports_questions.csv 的 pages 欄填上答案所在的頁數。"))
