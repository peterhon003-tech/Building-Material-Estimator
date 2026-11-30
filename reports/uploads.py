"""儲存一個上載的 PDF（網頁上載和 import_reports 共用）。"""
import hashlib
import re
from dataclasses import dataclass
from pathlib import PurePath

from django.conf import settings
from django.core.files.base import File
from django.db import IntegrityError, transaction

from estimator.i18n import tr

from .details import report_no_from_name, strip_upload_prefix
from .models import Report

PDF_MAGIC = b"%PDF-"


@dataclass
class SaveResult:
    report: Report | None = None
    created: bool = False
    error: str = ""


def guess_title(filename):
    stem = strip_upload_prefix(PurePath(filename).stem)
    title = re.sub(r"[_]+", " ", stem).strip()
    return title[:200] or "Report"


def guess_report_no(filename):
    """由檔案名稱估計報告編號（同時有英文字母和數字、至少 5 個字元的第一組），估計不到就留空。"""
    return report_no_from_name(filename)


def save_report_file(fileobj, filename, *, title="", report_no="", brand="",
                     valid_until=None, user=None):
    """檢查並儲存一個 PDF，建立「等候處理」的報告。內容相同的檔案已存在就不再加入。"""
    max_bytes = settings.FB_REPORT_MAX_MB * 1024 * 1024

    fileobj.seek(0)
    if fileobj.read(len(PDF_MAGIC)) != PDF_MAGIC:
        return SaveResult(error=tr("不是 PDF 檔案。"))

    fileobj.seek(0)
    digest = hashlib.sha256()
    size = 0
    for block in iter(lambda: fileobj.read(1024 * 1024), b""):
        size += len(block)
        if size > max_bytes:
            return SaveResult(error=tr("檔案太大（上限 {mb} MB）。", mb=settings.FB_REPORT_MAX_MB))
        digest.update(block)
    sha = digest.hexdigest()

    existing = Report.objects.filter(sha256=sha).first()
    if existing:
        return SaveResult(report=existing, created=False)

    fileobj.seek(0)
    manual = {"title": title, "report_no": report_no, "brand": brand, "valid_until": valid_until}
    guessed_title, guessed_no = guess_title(filename), guess_report_no(filename)
    report = Report(
        title=(title or guessed_title)[:200],
        report_no=(report_no or guessed_no)[:50],
        brand=brand[:50],
        valid_until=valid_until,
        original_name=PurePath(filename).name[:255],
        sha256=sha,
        uploaded_by=user if (user is not None and user.is_authenticated) else None,
        # 自己填的欄位：之後由 PDF 內容估計資料時不會改
        manual_fields=sorted(k for k, v in manual.items() if v),
        auto_fields=sorted(k for k, v in [("title", not title), ("report_no", not report_no and guessed_no)] if v),
    )
    # 存放時用指紋做檔名：不用原本的檔名，避免特殊字元或路徑問題
    report.file.save(f"{sha[:16]}.pdf", File(fileobj), save=False)
    try:
        with transaction.atomic():
            report.save()
    except IntegrityError:
        # 兩個人同時上載同一個檔案：保留先完成的那份
        report.file.delete(save=False)
        existing = Report.objects.filter(sha256=sha).first()
        if existing:
            return SaveResult(report=existing, created=False)
        raise
    return SaveResult(report=report, created=True)
