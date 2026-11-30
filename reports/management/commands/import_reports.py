"""一次過匯入整個資料夾的 PDF（適合第一次放入大量舊報告）。

用法（先把 PDF 複製入容器，例如 /tmp/pdfs）：
    docker compose cp C:\\reports\\. web:/tmp/pdfs
    docker compose exec web python manage.py import_reports /tmp/pdfs --brand Promat
匯入後由 worker 在背景處理。同一個檔案（內容相同）不會重複匯入。
"""
import datetime
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from reports.uploads import save_report_file


class Command(BaseCommand):
    help = "匯入一個資料夾內所有 PDF 測試報告。"

    def add_arguments(self, parser):
        parser.add_argument("folder")
        parser.add_argument("--brand", default="")
        parser.add_argument("--valid-until", default="", help="有效期至，格式 2027-12-31")

    def handle(self, folder, brand="", valid_until="", **options):
        root = Path(folder)
        if not root.is_dir():
            raise CommandError(f"找不到資料夾：{folder}")
        valid = None
        if valid_until:
            try:
                valid = datetime.date.fromisoformat(valid_until)
            except ValueError:
                raise CommandError("--valid-until 格式要是 YYYY-MM-DD")

        added = skipped = failed = 0
        for path in sorted(root.rglob("*")):
            if not path.is_file() or path.suffix.lower() != ".pdf":
                continue
            with path.open("rb") as fh:
                result = save_report_file(fh, path.name, brand=brand, valid_until=valid)
            if result.report and result.created:
                added += 1
                self.stdout.write(f"已加入：{path.name}")
            elif result.report:
                skipped += 1
                self.stdout.write(f"已存在，略過：{path.name}（{result.report}）")
            else:
                failed += 1
                self.stderr.write(f"未能加入：{path.name}：{result.error}")
        self.stdout.write(self.style.SUCCESS(f"完成：加入 {added}，略過 {skipped}，失敗 {failed}。"))
