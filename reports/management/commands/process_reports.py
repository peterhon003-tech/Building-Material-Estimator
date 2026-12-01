"""背景處理上載的測試報告。

docker-compose.yml 的 worker 服務會自動執行：
    python manage.py process_reports --loop
手動處理一次（例如測試）：
    docker compose exec web python manage.py process_reports
"""
import logging
import time

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import DatabaseError, close_old_connections

from reports.embeddings import EmbeddingError
from reports.processing import (claim_next_report, embed_missing, process_report, reset_stuck_reports,
                                vectors_enabled)
from reports.summary import summarize_next
from reports.switch import enabled as reports_enabled

log = logging.getLogger(__name__)

# 連不到 Ollama 時，等候時間逐次加長，最長 5 分鐘
MAX_BACKOFF = 300


class Command(BaseCommand):
    help = "處理等候中的測試報告（抽取文字、計算向量）。加 --loop 會一直執行。"

    def add_arguments(self, parser):
        parser.add_argument("--loop", action="store_true", help="一直執行，每隔幾秒檢查一次")
        parser.add_argument("--interval", type=int, default=None,
                            help="檢查間隔秒數（預設 FB_REPORT_POLL_SECONDS）")

    def handle(self, *args, loop=False, interval=None, **options):
        interval = interval or settings.FB_REPORT_POLL_SECONDS
        if not loop:
            done = self.run_pending(reconnect=False)
            self.stdout.write(f"已處理 {done} 份報告。")
            if vectors_enabled():
                filled = 0
                while (n := embed_missing()):
                    filled += n
                if filled:
                    self.stdout.write(f"已補上 {filled} 段的向量。")
            try:
                self.fill_summaries(reconnect=False)
            except EmbeddingError as e:
                self.stderr.write(f"暫時未能產生報告摘要：{e}")
            return

        self.stdout.write(f"報告處理程序已啟動，每 {interval} 秒檢查一次。"
                          f"Ollama：{settings.FB_OLLAMA_URL or '（未設定，只用關鍵字搜尋）'}")
        self._reset_stuck(interval)
        backoff = interval
        paused = False
        while True:
            if not reports_enabled():
                # 測試報告功能已停用（FB_REPORTS_ENABLED=0）：暫停處理，不佔用顯示卡
                if not paused:
                    self.stdout.write("測試報告功能已停用（FB_REPORTS_ENABLED=0），暫停處理。")
                    paused = True
                time.sleep(max(interval, 30))
                continue
            paused = False
            try:
                self.run_pending()
                self.fill_vectors()
                self.fill_summaries()
                backoff = interval
                time.sleep(interval)
            except EmbeddingError as e:
                backoff = min(max(backoff * 2, 30), MAX_BACKOFF)
                self.stderr.write(f"Ollama 暫時未能使用，{backoff} 秒後再試：{e}")
                time.sleep(backoff)
            except DatabaseError as e:
                # 例如剛啟動時 web 還未完成 migrate，或資料庫重新啟動
                self.stderr.write(f"資料庫暫時未能使用，{interval * 2} 秒後再試：{e}")
                close_old_connections()
                time.sleep(interval * 2)

    def _reset_stuck(self, interval):
        while True:
            try:
                n = reset_stuck_reports()
                if n:
                    self.stdout.write(f"{n} 份上次未處理完的報告，改回等候處理。")
                return
            except DatabaseError as e:
                self.stderr.write(f"等候資料庫準備好：{e}")
                close_old_connections()
                time.sleep(interval * 2)

    def run_pending(self, reconnect=True):
        """處理所有等候中的報告，回傳處理了多少份。Ollama 出錯會拋出 EmbeddingError。"""
        done = 0
        while True:
            if reconnect:
                close_old_connections()     # 長時間執行：資料庫重新啟動後自動重新連接
            report = claim_next_report()
            if report is None:
                return done
            self.stdout.write(f"處理中：#{report.pk} {report}")
            process_report(report)
            report.refresh_from_db()
            self.stdout.write(f"  → {report.get_status_display()} {report.error}".rstrip())
            done += 1

    def fill_summaries(self, reconnect=True):
        """為未有摘要的報告寫摘要（一次一份；中間先處理新上載的報告和向量）。"""
        while True:
            report = summarize_next()
            if report is None:
                return
            report.refresh_from_db()
            if report.summary:
                self.stdout.write(f"已寫好摘要：#{report.pk} {report}")
            else:
                self.stderr.write(f"未能寫摘要：#{report.pk} {report}：{report.summary_error}")
            self.run_pending(reconnect=reconnect)
            self.fill_vectors(reconnect=reconnect)

    def fill_vectors(self, reconnect=True):
        """補上未計算的向量（每次 64 段，中間會先處理新上載的報告）。"""
        if not vectors_enabled():
            return
        while True:
            n = embed_missing()
            if not n:
                return
            self.stdout.write(f"已補上 {n} 段的向量")
            self.run_pending(reconnect=reconnect)          # 中途有新上載的報告，先處理
