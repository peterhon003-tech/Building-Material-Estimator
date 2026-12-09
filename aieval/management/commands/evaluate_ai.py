"""AI 評估：用題目檔（問題 + 標準答案）量度 AI 答得準不準。

    python manage.py evaluate_ai reports                     # 測試報告 AI（搜尋頁／對話頁）
    python manage.py evaluate_ai mcp --user 帳戶              # MCP 工具呼叫（模擬 ollmcp）
    python manage.py evaluate_ai general                     # 一般能力（微調前後比較，檢查有沒有遺忘）
    python manage.py evaluate_ai all --user 帳戶              # 全部都做

常用選項：
    --model qwen2.5:7b        用另一個模型（比較模型）；預設 = .env 的 FB_CHAT_MODEL
    --questions 檔案          報告題目檔；「-」= 從 stdin 讀取（docker compose exec -T ... < 檔案）
    --mcp-questions 檔案      MCP 題目檔
    --ids R01,R05             只做這幾題
    --chat-url http://IP:11434  AI 回答用另一部電腦的 Ollama（搜尋仍用 FB_OLLAMA_URL）
    --think off               會先思考的模型（qwen3.5、deepseek-r1）關閉思考；on = 開啟
    --no-answer               只評估搜尋（不用生成模型，很快）
    --out 資料夾              結果 CSV 放在哪裏（預設 private/eval/）

結果：畫面顯示每題對錯和各項準確率；每題詳情（AI 的答案、出處、問題所在）寫入 CSV。
注意：評估期間 worker 可能同時在做報告摘要，令 AI 變慢；可以先 docker compose stop worker。
"""
import csv
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.utils import translation

from estimator.i18n import ZH_HANT

from aieval import questions, scoring


class Command(BaseCommand):
    help = "AI 評估：用題目檔量度測試報告 AI 和 MCP 工具呼叫的準確度。"

    def add_arguments(self, parser):
        parser.add_argument("suite", choices=["reports", "mcp", "general", "all"])
        parser.add_argument("--questions", help="報告題目檔（CSV）；「-」= stdin")
        parser.add_argument("--mcp-questions", help="MCP 題目檔（CSV）；「-」= stdin")
        parser.add_argument("--general-questions", help="一般能力題目檔（CSV）")
        parser.add_argument("--ids", default="", help="只做這幾題，例如 R01,R05")
        parser.add_argument("--model", default="", help="生成模型，例如 qwen2.5:7b（預設 FB_CHAT_MODEL）")
        parser.add_argument("--user", default="", help="MCP：以哪個帳戶的權限使用工具")
        parser.add_argument("--timeout", type=int, default=0, help="每次呼叫 AI 最多等多少秒（預設 FB_CHAT_TIMEOUT）")
        parser.add_argument("--chat-url", default="",
                            help="AI 回答用哪個 Ollama，例如 http://192.168.0.67:11434（預設 FB_CHAT_OLLAMA_URL／FB_OLLAMA_URL）")
        parser.add_argument("--think", choices=["on", "off", "default"], default="",
                            help="會先思考的模型（qwen3.5 等）：off = 關閉思考；預設用 .env 的 FB_CHAT_THINK")
        parser.add_argument("--no-answer", action="store_true", help="報告：只評估搜尋，不產生 AI 回答")
        parser.add_argument("--closed-book", action="store_true",
                            help="報告：閉卷測試，不給原文，看模型本身記得多少（判斷評估分數有多少靠記憶）")
        parser.add_argument("--no-system-prompt", action="store_true",
                            help="MCP：不把伺服器的使用說明（instructions）交給模型")
        parser.add_argument("--out", default="", help="結果 CSV 的資料夾（預設 FB_PRIVATE_DIR/eval）")

    def handle(self, *args, suite, **opt):
        translation.activate(ZH_HANT)
        if suite == "all" and "-" in (opt["questions"], opt["mcp_questions"]):
            raise CommandError("all 不可以從 stdin 讀兩個題目檔，請分開執行 reports 和 mcp。")
        # --model、--timeout 只在這次評估生效（reports.answer 讀 settings），完成後還原
        saved = (settings.FB_CHAT_MODEL, settings.FB_CHAT_TIMEOUT, settings.FB_CHAT_THINK,
                 settings.FB_CHAT_OLLAMA_URL)
        if opt["chat_url"]:
            settings.FB_CHAT_OLLAMA_URL = opt["chat_url"].strip()
        if opt["think"]:
            settings.FB_CHAT_THINK = {"on": "1", "off": "0", "default": ""}[opt["think"]]
        if opt["model"]:
            settings.FB_CHAT_MODEL = opt["model"]
        if opt["timeout"]:
            settings.FB_CHAT_TIMEOUT = opt["timeout"]
        try:
            self.run(suite, opt)
        finally:
            (settings.FB_CHAT_MODEL, settings.FB_CHAT_TIMEOUT, settings.FB_CHAT_THINK,
             settings.FB_CHAT_OLLAMA_URL) = saved

    def run(self, suite, opt):
        model = settings.FB_CHAT_MODEL
        ids = {x.strip() for x in opt["ids"].split(",") if x.strip()} or None
        needs_model = suite in ("mcp", "all") or not opt["no_answer"]
        if needs_model:
            self.check_model(model)
        out_dir = Path(opt["out"] or Path(settings.FB_PRIVATE_DIR) / "eval")
        stamp = datetime.now().strftime("%Y%m%d_%H%M")
        safe_model = model.replace(":", "-").replace("/", "-")
        safe_model += {"0": "-nothink", "1": "-think"}.get(str(settings.FB_CHAT_THINK or "").strip(), "")

        if suite in ("reports", "all") and opt["closed_book"]:
            from aieval import reports_eval
            rows = self.load("reports", opt["questions"], ids)
            results = []
            for row in rows:
                r = reports_eval.evaluate_closed_book(row)
                results.append(r)
                knew = r.facts_total and r.facts_found == r.facts_total and not r.expect_not_found
                note = "答對（沒有原文）" if knew else ("；".join(r.problems()) if r.error else "")
                mark = self.style.WARNING("!") if knew else "·"
                self.stdout.write(f"  {mark} {r.id:<6} {r.seconds:>5.1f}s  {note}")
            path = self.write_csv(out_dir / f"{stamp}_closedbook_{safe_model}.csv", reports_eval.CSV_HEADER,
                                  [reports_eval.csv_row(r) for r in results])
            lines, knew_ids = reports_eval.closed_book_summary(results)
            self.report("閉卷測試（不給原文）", self.model_label(model), lines, results, path,
                        groups=reports_eval.group_summary(results, closed=True))
            if knew_ids:
                self.stdout.write(f"  沒有原文也答對的題目：{', '.join(knew_ids)}"
                                  "（這些題目的開卷分數可能部分靠記憶或常識）")
            suite = "mcp" if suite == "all" else ""

        if suite in ("reports", "all"):
            rows = self.load("reports", opt["questions"], ids)
            from aieval import reports_eval
            results = []
            for row in rows:
                r = reports_eval.evaluate(row, answer=not opt["no_answer"])
                results.append(r)
                self.progress(r.id, r.passed, r.seconds, r.problems())
            tag = "search" if opt["no_answer"] else safe_model
            path = self.write_csv(out_dir / f"{stamp}_reports_{tag}.csv", reports_eval.CSV_HEADER,
                                  [reports_eval.csv_row(r) for r in results])
            self.report("測試報告 AI", self.model_label(model) if not opt["no_answer"] else "（只評估搜尋）",
                        reports_eval.summary(results), results, path, groups=reports_eval.group_summary(results))

        if suite in ("general", "all"):
            from aieval import general_eval
            rows = self.load("general", opt["general_questions"], ids if suite == "general" else None)
            results = []
            for row in rows:
                r = general_eval.evaluate(row)
                results.append(r)
                self.progress(r.id, r.passed, r.seconds, r.problems())
            path = self.write_csv(out_dir / f"{stamp}_general_{safe_model}.csv", general_eval.CSV_HEADER,
                                  [general_eval.csv_row(r) for r in results])
            self.report("一般能力（檢查有沒有遺忘）", self.model_label(model), general_eval.summary(results),
                        results, path)

        if suite in ("mcp", "all"):
            from aieval import mcp_eval
            from mcpserver.tools import Context
            if not opt["user"]:
                raise CommandError("MCP 評估要用 --user 指定帳戶（工具按這個帳戶的權限運作）。")
            account = get_user_model().objects.filter(username=opt["user"], is_active=True).first()
            if account is None:
                raise CommandError(f"找不到啟用中的帳戶：{opt['user']}")
            ctx = Context(user=account, allow_prices=False)       # 評估時一律不提供價錢
            rows = self.load("mcp", opt["mcp_questions"], ids)
            results = []
            for row in rows:
                r = mcp_eval.evaluate(row, ctx, model, settings.FB_CHAT_TIMEOUT,
                                      system_prompt=not opt["no_system_prompt"])
                results.append(r)
                self.progress(r.id, r.passed, r.seconds, r.problems())
            path = self.write_csv(out_dir / f"{stamp}_mcp_{safe_model}.csv", mcp_eval.CSV_HEADER,
                                  [mcp_eval.csv_row(r) for r in results])
            self.report("MCP 工具呼叫", self.model_label(model), mcp_eval.summary(results), results, path)

    # ---------- 輔助 ----------

    def check_model(self, model):
        from reports.embeddings import OllamaError, chat_url, installed_models
        url = chat_url()
        if not url or not model:
            raise CommandError("未設定 Ollama（FB_OLLAMA_URL / --chat-url）或生成模型（FB_CHAT_MODEL / --model）。")
        try:
            names = installed_models(base=url)
        except OllamaError as e:
            raise CommandError(f"連接不到 Ollama：{e}")
        if model not in names and f"{model}:latest" not in names:
            raise CommandError(f"Ollama（{url}）未有模型 {model}。請先在那部電腦執行：ollama pull {model}"
                               f"\n已下載的模型：{', '.join(names) or '（沒有）'}")

    def model_label(self, model):
        from reports.embeddings import chat_url
        think = {"0": "，思考：關", "1": "，思考：開"}.get(str(settings.FB_CHAT_THINK or "").strip(), "")
        return f"{model}{think}，Ollama：{chat_url()}"

    def load(self, suite, path, ids):
        try:
            rows = questions.load(suite, path, ids)
        except (questions.QuestionError, OSError) as e:
            raise CommandError(str(e))
        if not rows:
            raise CommandError("題目檔沒有題目（或 --ids 沒有對上任何題目）。")
        return rows

    def progress(self, qid, passed, seconds, problems):
        mark = self.style.SUCCESS("✓") if passed else self.style.ERROR("✗")
        line = f"  {mark} {qid:<6} {seconds:>5.1f}s"
        if problems:
            line += "  " + "；".join(problems)
        self.stdout.write(line)

    def write_csv(self, path, header, rows):
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", newline="", encoding="utf-8-sig") as f:      # utf-8-sig：Excel 直接開啟中文正常
            writer = csv.writer(f)
            writer.writerow(header)
            writer.writerows(rows)
        return path

    def report(self, title, model, lines, results, path, groups=None):
        seconds = [r.seconds for r in results if not r.error]
        self.stdout.write("")
        self.stdout.write(self.style.MIGRATE_HEADING(f"{title}（模型：{model}，{len(results)} 題）"))
        for label, n, total in lines:
            self.stdout.write(f"  {label:<20} {scoring.percent(n, total)}")
        if groups:
            self.stdout.write("  按組別：")
            for name, glines in groups:
                parts = "　".join(f"{label} {scoring.percent(n, total)}" for label, n, total in glines)
                self.stdout.write(f"    {name:<16} {parts}")
        if seconds:
            self.stdout.write(f"  {'平均每題時間':<20} {sum(seconds) / len(seconds):.1f} 秒")
        self.stdout.write(f"  詳細結果：{path}")
        self.stdout.write("")
