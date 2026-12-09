"""處理一份上載的報告：抽取每頁文字 → 切成小段 → 計算向量 → 存入資料庫。

由 worker（manage.py process_reports --loop）在背景執行，網頁不用等。
"""
import logging
import re

from django.conf import settings
from django.db import DatabaseError, transaction
from django.utils import timezone

from .details import apply_details, extract_details
from .embeddings import EmbeddingError, embed
from .models import Report, ReportChunk
from .ocr import OCRError, ocr_available, ocr_page

log = logging.getLogger(__name__)

CHUNK_CHARS = 700      # 每段大約多少字
CHUNK_OVERLAP = 120    # 相鄰兩段重疊多少字，避免一句話剛好被切開而搜尋不到
MIN_PAGE_CHARS = 20    # 少於這麼多字的頁面當作沒有文字（多數是掃描圖片）


class ReportFileError(Exception):
    """PDF 本身有問題（損壞、加密、沒有文字），重試也沒用。"""


def extract_pages(path):
    """回傳 [(頁碼, 文字), ...]，頁碼由 1 開始。"""
    return read_pdf(path)[0]


def read_pdf(path):
    """回傳 ([(頁碼, 文字), ...], PDF 內置的標題)。"""
    from pypdf import PdfReader
    from pypdf.errors import DependencyError, PdfReadError, PyPdfError

    try:
        reader = PdfReader(path)
        if reader.is_encrypted:
            try:
                ok = reader.decrypt("")
            except Exception:
                ok = 0
            if not ok:
                raise ReportFileError("PDF 有密碼保護，請上載沒有密碼的版本。")
        pages = []
        for i, page in enumerate(reader.pages, start=1):
            try:
                text = page.extract_text() or ""
            except Exception as e:           # 個別頁面壞了，略過該頁
                log.warning("第 %s 頁抽取失敗：%s", i, e)
                text = ""
            pages.append((i, clean_text(text)))
        try:
            meta_title = str((reader.metadata or {}).get("/Title") or "")
        except Exception:
            meta_title = ""
        return pages, meta_title
    except ReportFileError:
        raise
    except DependencyError as e:
        # 例如 AES 加密的 PDF 需要 cryptography 套件（requirements.txt 已加入；重建 image 後再試）
        raise ReportFileError(f"這部伺服器未能讀取這種加密的 PDF：{e}。"
                              "請通知管理員重建系統，或另存一份沒有加密的 PDF 再上載。") from e
    except (PyPdfError, PdfReadError, ValueError, KeyError, TypeError, OSError) as e:
        raise ReportFileError(f"讀取不到 PDF（檔案可能已損壞）：{e}") from e


def clean_text(text):
    text = text.replace("\x00", "")
    text = re.sub(r"[ \t　]+", " ", text)
    lines = [ln.strip() for ln in text.splitlines()]
    text = "\n".join(ln for ln in lines if ln)
    return text.strip()


def chunk_text(text, size=CHUNK_CHARS, overlap=CHUNK_OVERLAP):
    """把一頁文字切成每段約 size 字，相鄰兩段重疊約 overlap 字。

    先按行合併（不會把一行切開）；一行本身太長才硬切。
    """
    text = text.strip()
    if not text:
        return []
    if len(text) <= size:
        return [text]

    pieces = []
    for line in text.split("\n"):
        while len(line) > size:
            pieces.append(line[:size])
            line = line[size - overlap:]
        if line:
            pieces.append(line)

    chunks, current = [], ""
    for piece in pieces:
        candidate = f"{current}\n{piece}" if current else piece
        if len(candidate) <= size:
            current = candidate
            continue
        chunks.append(current)
        # 新一段的開頭帶上一段的結尾（重疊部分）
        tail = current[-overlap:] if overlap else ""
        current = f"{tail}\n{piece}" if tail else piece
        if len(current) > size:
            current = piece
    if current:
        chunks.append(current)
    return chunks


def claim_next_report():
    """取得下一份等候處理的報告，並標記為「處理中」。沒有就回傳 None。

    PostgreSQL 用 SKIP LOCKED：就算日後開多個 worker，也不會兩個同時處理同一份。
    """
    with transaction.atomic():
        qs = Report.objects.filter(status=Report.PENDING).order_by("uploaded_at", "id")
        if transaction.get_connection().features.has_select_for_update_skip_locked:
            qs = qs.select_for_update(skip_locked=True)
        report = qs.first()
        if report is None:
            return None
        report.status = Report.PROCESSING
        report.save(update_fields=["status"])
        return report


def reset_stuck_reports():
    """worker 中途被停止（例如重新啟動電腦），「處理中」的報告改回「等候處理」。"""
    return Report.objects.filter(status=Report.PROCESSING).update(status=Report.PENDING)


VECTOR_NOTE = "向量未計算（暫時連接不到 Ollama），現在只可以用關鍵字搜尋；連接後會自動補上。"


def process_report(report):
    """處理一份報告：抽取文字、切段、存入資料庫（之後已可用關鍵字搜尋），再計算向量。

    PDF 有問題 → 失敗。Ollama 有問題 → 報告仍然「完成」（可用關鍵字搜尋），
    向量留待之後由 embed_missing() 補上，並拋出 EmbeddingError 令 worker 稍後再試。
    其他未預計的錯誤 → 只有這份報告「失敗」，worker 繼續處理其他報告
    （否則 worker 會停止、重新啟動、又處理同一份，不停循環）。
    """
    try:
        _process_report(report)
    except (EmbeddingError, DatabaseError):
        raise                                  # 稍後再試 / 資料庫問題：由 worker 處理
    except Exception as e:
        log.exception("報告 %s 處理時出錯", report.pk)
        _fail(report, f"處理時出錯：{type(e).__name__}: {e}")


def _process_report(report):
    try:
        with report.file.open("rb") as fh:
            pages, meta_title = read_pdf(fh)
    except FileNotFoundError:
        _fail(report, "找不到 PDF 檔案（可能已被刪除），請重新上載。")
        return
    except ReportFileError as e:
        _fail(report, str(e))
        return

    pages, ocr_pages, ocr_errors = run_ocr(report, pages)

    rows = []   # (頁碼, 段號, 文字, 是否 OCR)
    text_pages = 0
    for page_no, text in pages:
        if len(text) < MIN_PAGE_CHARS:
            continue
        text_pages += 1
        for chunk_no, chunk in enumerate(chunk_text(text), start=1):
            rows.append((page_no, chunk_no, chunk, page_no in ocr_pages))

    report.pages = len(pages)
    report.text_pages = text_pages
    report.ocr_pages = len(ocr_pages)
    # 由第 1–2 頁估計報告編號、標題、品牌、測試機構、日期（自己填的欄位不會改）
    apply_details(report, extract_details(pages, meta_title, report.original_name))
    if not rows:
        if ocr_available():
            _fail(report, "抽不到任何文字（OCR 也讀不出文字，可能是圖片太模糊）。" + _join(ocr_errors))
        else:
            _fail(report, "抽不到任何文字（可能是掃描件；這部電腦未安裝 OCR）。")
        return

    with transaction.atomic():
        report.chunks.all().delete()
        ReportChunk.objects.bulk_create(
            [ReportChunk(report=report, page_no=p, chunk_no=c, text=t, ocr=o) for p, c, t, o in rows],
            batch_size=200,
        )
        report.status = Report.READY
        notes = []
        if ocr_pages:
            notes.append(f"{len(ocr_pages)} 頁是掃描件，已用 OCR 讀出文字（可能有錯字，請以 PDF 原文為準）。")
        if text_pages < len(pages):
            notes.append(f"注意：{len(pages) - text_pages} 頁沒有文字（可能是圖片），這些頁面搜尋不到。")
        report.error = "\n".join(notes) + _join(ocr_errors)
        report.embed_model = ""
        report.processed_at = timezone.now()
        # 文字重新處理了，摘要要重新產生（worker 稍後會做）
        report.summary, report.summary_model, report.summarized_at, report.summary_error = "", "", None, ""
        report.summary_attempts = 0
        report.save()
    log.info("報告 %s 文字已存入：%s 頁、%s 段", report.pk, len(pages), len(rows))

    if vectors_enabled():
        embed_report(report)


def _join(errors):
    if not errors:
        return ""
    more = f"（另有 {len(errors) - 3} 個）" if len(errors) > 3 else ""
    return "\nOCR 問題：" + "；".join(errors[:3]) + more


def run_ocr(report, pages):
    """沒有文字的頁面用 OCR 讀出文字。回傳 (新的 pages, 用了 OCR 的頁碼, 錯誤訊息)。"""
    missing = [p for p, text in pages if len(text) < MIN_PAGE_CHARS]
    if not missing or not ocr_available():
        return pages, set(), []
    try:
        path = report.file.path
    except (NotImplementedError, ValueError):
        return pages, set(), []
    texts, done, errors = dict(pages), set(), []
    for page_no in missing:
        try:
            text = ocr_page(path, page_no)
        except OCRError as e:
            errors.append(str(e))
            continue
        if len(text) >= MIN_PAGE_CHARS:
            texts[page_no] = text
            done.add(page_no)
    log.info("報告 %s：%s 頁用了 OCR", report.pk, len(done))
    return [(p, texts[p]) for p, _ in pages], done, errors


def vectors_enabled():
    """FB_OLLAMA_URL 留空 = 不用向量（只用關鍵字搜尋）。"""
    return bool(settings.FB_OLLAMA_URL)


def _embed_chunks(chunks):
    """計算一批文字段的向量並存入。每段前面加上報告標題，令向量帶有「這是哪份報告」的資訊。"""
    vectors = embed(f"{c.report.title}\n{c.text}" for c in chunks)
    for c, v in zip(chunks, vectors):
        c.embedding = v
    ReportChunk.objects.bulk_update(chunks, ["embedding"], batch_size=200)


def _mark_vector_problem(report_ids, error):
    for report in Report.objects.filter(pk__in=report_ids):
        if VECTOR_NOTE not in report.error:
            report.error = f"{report.error}\n{VECTOR_NOTE}".strip()
            report.save(update_fields=["error"])
    log.warning("計算向量失敗：%s", error)


def _mark_vectors_done(report_ids):
    done = (Report.objects.filter(pk__in=report_ids)
            .exclude(chunks__embedding__isnull=True))
    for report in done:
        report.error = report.error.replace(VECTOR_NOTE, "").strip()
        report.embed_model = settings.FB_EMBED_MODEL
        report.save(update_fields=["error", "embed_model"])


def embed_report(report):
    chunks = list(report.chunks.filter(embedding__isnull=True).select_related("report"))
    try:
        for start in range(0, len(chunks), 64):
            _embed_chunks(chunks[start:start + 64])
    except EmbeddingError as e:
        _mark_vector_problem([report.pk], e)
        raise
    _mark_vectors_done([report.pk])
    log.info("報告 %s 向量計算完成", report.pk)


def embed_missing(limit=64):
    """補上未計算向量的文字段（例如當時連接不到 Ollama）。回傳補了多少段；出錯會拋出 EmbeddingError。"""
    chunks = list(ReportChunk.objects.filter(embedding__isnull=True, report__status=Report.READY)
                  .select_related("report").order_by("report_id", "id")[:limit])
    if not chunks:
        return 0
    report_ids = {c.report_id for c in chunks}
    try:
        _embed_chunks(chunks)
    except EmbeddingError as e:
        _mark_vector_problem(report_ids, e)
        raise
    _mark_vectors_done(report_ids)
    return len(chunks)


def _fail(report, message):
    report.status = Report.FAILED
    report.error = message
    report.processed_at = timezone.now()
    report.save()
    report.chunks.all().delete()
    log.warning("報告 %s 處理失敗：%s", report.pk, message)
