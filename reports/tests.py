import glob
import hashlib
import io
import json
import shutil
import tempfile
import urllib.error
from datetime import date, timedelta
from unittest import mock, skipUnless

from django.conf import settings
from django.contrib.auth.models import Group, Permission, User
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import TestCase, override_settings
from django.urls import reverse

from estimator.models import ActivityLog

from .embeddings import EmbeddingError, embed, embed_query
from .links import reports_for
from .models import EMBED_DIM, Report, ReportChat, ReportChunk, ReportQuestion
from .processing import (ReportFileError, chunk_text, claim_next_report, extract_pages,
                         process_report, reset_stuck_reports)
from .search import highlight, query_terms, search
from .uploads import guess_report_no, save_report_file

ON_POSTGRES = connection.vendor == "postgresql"
PW = "pw-12345-x"


def unit_vector(*hot):
    """長度 EMBED_DIM 的測試向量：指定位置有數值，其餘為 0。"""
    v = [0.0] * EMBED_DIM
    for i, value in hot:
        v[i] = value
    return v


def word_vector(text):
    """模擬向量模型：每個英文字放入一個固定位置（同樣的字 → 同樣的方向）。"""
    v = [0.0] * EMBED_DIM
    v[EMBED_DIM - 1] = 0.01               # 避免全部是 0
    for word in text.lower().split():
        v[int(hashlib.md5(word.encode()).hexdigest(), 16) % (EMBED_DIM - 1)] += 1.0
    return v


def fake_embed(texts, batch_size=16):
    return [word_vector(t) for t in texts]


def make_pdf(pages):
    """建立一個簡單的 PDF（每頁一段英文字；空字串 = 沒有文字的頁面）。"""
    objects = []

    def add(body):
        objects.append(body)
        return len(objects)

    font = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    pages_id = len(objects) + 1 + 2 * len(pages)
    page_ids = []
    for text in pages:
        lines = [text[i:i + 80] for i in range(0, len(text), 80)] if text else []
        ops = ["BT", "/F1 10 Tf", "40 800 Td", "12 TL"]
        for line in lines:
            esc = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            ops.append(f"({esc}) Tj T*")
        ops.append("ET")
        stream = "\n".join(ops).encode("latin-1")
        content = add(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        page_ids.append(add(b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 595 842] "
                            b"/Resources << /Font << /F1 %d 0 R >> >> /Contents %d 0 R >>"
                            % (pages_id, font, content)))
    kids = b" ".join(b"%d 0 R" % p for p in page_ids)
    assert add(b"<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, len(page_ids))) == pages_id
    catalog = add(b"<< /Type /Catalog /Pages %d 0 R >>" % pages_id)

    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(b"%d 0 obj\n" % i + body + b"\nendobj\n")
    xref = out.tell()
    out.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    for off in offsets:
        out.write(b"%010d 00000 n \n" % off)
    out.write(b"trailer\n<< /Size %d /Root %d 0 R >>\nstartxref\n%d\n%%%%EOF\n"
              % (len(objects) + 1, catalog, xref))
    return out.getvalue()


SAMPLE_PAGES = [
    "Fire resistance test report R23D34-1A. Ceiling membrane system tested for 2 hours.",
    "",
    "Board thickness 20 mm. RHS span up to 4000 mm. Stud spacing 610 mm centres.",
]


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def fake_ollama(vectors):
    """模擬 Ollama：/api/embed 依次回傳 vectors，/api/version 回傳版本。"""
    remaining = list(vectors)

    def urlopen(req, timeout=None):
        if req.full_url.endswith("/api/version"):
            return FakeResponse(json.dumps({"version": "9.9.9"}).encode())
        if req.full_url.endswith("/api/tags"):
            return FakeResponse(json.dumps({"models": [{"name": "bge-m3:latest"},
                                                       {"name": "qwen2.5:3b"}]}).encode())
        batch = json.loads(req.data)["input"]
        out, remaining[:] = remaining[:len(batch)], remaining[len(batch):]
        return FakeResponse(json.dumps({"embeddings": out}).encode())
    return urlopen


class TempPrivateDirMixin:
    """每個測試用臨時資料夾存放 PDF。"""

    REPORTS_ENABLED = True       # 測試「停用」的類別改為 False

    def setUp(self):
        super().setUp()
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        # 測試不可以連接真正的 Ollama（Docker 內連得到，會令測試變慢及結果不定）；
        # 功能開關固定為開啟，不受 .env（例如 FB_REPORTS_ENABLED=0）影響
        override = override_settings(FB_PRIVATE_DIR=self.tmp, FB_OLLAMA_URL="http://ollama.invalid:11434",
                                     FB_REPORT_SUMMARY=False, FB_REPORTS_ENABLED=self.REPORTS_ENABLED,
                                     FB_CHAT_MODEL="qwen2.5:3b", FB_CHAT_OLLAMA_URL="", FB_CHAT_THINK="")
        override.enable()
        self.addCleanup(override.disable)


@override_settings(FB_OLLAMA_URL="http://ollama.test:11434", FB_EMBED_MODEL="bge-m3", FB_CHAT_MODEL="qwen2.5:3b",
                   FB_CHAT_OLLAMA_URL="", FB_CHAT_THINK="")
class EmbeddingClientTests(TestCase):
    """不用真的 Ollama：模擬它的回覆。"""

    def test_embed_sends_model_and_returns_vectors(self):
        sent = []
        base = fake_ollama([unit_vector((0, 1.0)), unit_vector((1, 1.0))])

        def spy(req, timeout=None):
            sent.append((req.full_url, json.loads(req.data)))
            return base(req, timeout)

        with mock.patch("urllib.request.urlopen", spy):
            vectors = embed(["a", "b"])
        self.assertEqual(len(vectors), 2)
        self.assertEqual(len(vectors[0]), EMBED_DIM)
        self.assertEqual(sent[0][0], "http://ollama.test:11434/api/embed")
        self.assertEqual(sent[0][1], {"model": "bge-m3", "input": ["a", "b"]})

    def test_embed_in_batches(self):
        calls = []
        base = fake_ollama([unit_vector((0, 1.0))] * 5)

        def spy(req, timeout=None):
            calls.append(len(json.loads(req.data)["input"]))
            return base(req, timeout)

        with mock.patch("urllib.request.urlopen", spy):
            self.assertEqual(len(embed(["x"] * 5, batch_size=2)), 5)
        self.assertEqual(calls, [2, 2, 1])

    def test_wrong_dimension_is_rejected(self):
        with mock.patch("urllib.request.urlopen", fake_ollama([[0.1, 0.2, 0.3]])):
            with self.assertRaisesMessage(EmbeddingError, "向量長度是 3"):
                embed_query("問題")

    def test_connection_error_is_explained(self):
        def refuse(req, timeout=None):
            raise urllib.error.URLError("Connection refused")

        with mock.patch("urllib.request.urlopen", refuse):
            with self.assertRaisesMessage(EmbeddingError, "連接不到 Ollama（http://ollama.test:11434/api/embed）"):
                embed(["a"])

    def test_timeout_is_explained(self):
        def slow(req, timeout=None):
            raise urllib.error.URLError(TimeoutError("timed out"))

        with mock.patch("urllib.request.urlopen", slow):
            with self.assertRaisesMessage(EmbeddingError, "Ollama 回覆太慢"):
                embed(["a"])

    def test_check_ollama_command(self):
        vectors = [unit_vector((0, 1.0)), unit_vector((0, 0.8), (1, 0.6)), unit_vector((1, 1.0))]
        out = io.StringIO()
        with mock.patch("urllib.request.urlopen", fake_ollama(vectors)):
            call_command("check_ollama", stdout=out)
        text = out.getvalue()
        self.assertIn("9.9.9", text)
        self.assertIn(f"每個長度 {EMBED_DIM}", text)
        self.assertIn("0.800", text)
        self.assertIn("AI 回答模型 qwen2.5:3b 已下載", text)

    @override_settings(FB_CHAT_MODEL="llama9:1b")
    def test_check_ollama_reports_missing_chat_model(self):
        vectors = [unit_vector((0, 1.0))] * 3
        out = io.StringIO()
        with mock.patch("urllib.request.urlopen", fake_ollama(vectors)):
            call_command("check_ollama", stdout=out)
        self.assertIn("ollama pull llama9:1b", out.getvalue())

    def test_check_ollama_command_fails_clearly(self):
        def refuse(req, timeout=None):
            raise urllib.error.URLError("Connection refused")

        with mock.patch("urllib.request.urlopen", refuse):
            with self.assertRaisesMessage(CommandError, "連接不到 Ollama"):
                call_command("check_ollama", stdout=io.StringIO())


class PrivateFileTests(TempPrivateDirMixin, TestCase):
    def test_report_file_has_no_public_url(self):
        report = Report(title="TR", sha256="a" * 64)
        report.file.save("tr.pdf", ContentFile(b"%PDF-1.4"), save=True)
        self.assertTrue(report.file.path.startswith(self.tmp))
        with self.assertRaises(ValueError):
            report.file.url

    def test_deleting_report_deletes_file(self):
        report = Report(title="TR", sha256="b" * 64)
        report.file.save("tr.pdf", ContentFile(b"%PDF-1.4"), save=True)
        path = report.file.path
        with self.captureOnCommitCallbacks(execute=True):
            report.delete()
        import os
        self.assertFalse(os.path.exists(path))


class TextProcessingTests(TestCase):
    def test_short_text_is_one_chunk(self):
        self.assertEqual(chunk_text("abc"), ["abc"])
        self.assertEqual(chunk_text("   "), [])

    def test_long_text_is_split_with_overlap(self):
        lines = [f"line {i:03d} " + "x" * 50 for i in range(40)]
        chunks = chunk_text("\n".join(lines), size=300, overlap=60)
        self.assertGreater(len(chunks), 5)
        self.assertTrue(all(len(c) <= 300 for c in chunks))
        # 相鄰兩段有重疊
        self.assertTrue(chunks[0][-30:] in chunks[1])
        # 每一行都出現在某一段
        for line in lines:
            self.assertTrue(any(line in c for c in chunks), line)

    def test_very_long_line_is_cut(self):
        chunks = chunk_text("y" * 2000, size=500, overlap=100)
        self.assertTrue(all(len(c) <= 500 for c in chunks))
        self.assertGreaterEqual(sum(len(c) for c in chunks), 2000)

    def test_extract_pages(self):
        pages = extract_pages(io.BytesIO(make_pdf(SAMPLE_PAGES)))
        self.assertEqual([p for p, _ in pages], [1, 2, 3])
        self.assertIn("R23D34-1A", pages[0][1])
        self.assertEqual(pages[1][1], "")
        self.assertIn("4000 mm", pages[2][1])

    def test_broken_pdf(self):
        with self.assertRaises(ReportFileError):
            extract_pages(io.BytesIO(b"%PDF-1.4 this is not really a pdf"))

    def test_query_terms(self):
        self.assertEqual(query_terms("R23D34-1A 2 hours"), ["R23D34-1A", "2", "hours"])
        self.assertEqual(query_terms("天花防火"), ["天花", "花防", "防火"])
        self.assertEqual(query_terms("what is the span"), ["span"])

    def test_highlight_escapes_html(self):
        html = highlight("<script>alert(1)</script> span 4000", ["span", "script"])
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;<mark>script</mark>&gt;", html)
        self.assertIn("<mark>span</mark>", html)

    def test_guess_report_no(self):
        self.assertEqual(guess_report_no("R23D34-1A Ceiling Membrane.pdf"), "R23D34-1A")
        self.assertEqual(guess_report_no("Promat report.pdf"), "")


class ReportTestData(TempPrivateDirMixin):
    def make_report(self, pages=SAMPLE_PAGES, **kwargs):
        res = save_report_file(io.BytesIO(make_pdf(pages)), kwargs.pop("filename", "R23D34-1A test.pdf"),
                               **kwargs)
        self.assertTrue(res.created, res.error)
        return res.report


class ProcessingTests(ReportTestData, TestCase):
    def test_upload_helper_rejects_non_pdf_and_duplicates(self):
        self.assertIn("PDF", save_report_file(io.BytesIO(b"hello"), "a.pdf").error)
        report = self.make_report()
        self.assertEqual(report.status, Report.PENDING)
        self.assertEqual(report.report_no, "R23D34-1A")
        again = save_report_file(io.BytesIO(make_pdf(SAMPLE_PAGES)), "copy.pdf")
        self.assertFalse(again.created)
        self.assertEqual(again.report, report)

    @override_settings(FB_REPORT_MAX_MB=0)
    def test_upload_helper_rejects_large_file(self):
        self.assertIn("MB", save_report_file(io.BytesIO(make_pdf(SAMPLE_PAGES)), "a.pdf").error)

    @override_settings(FB_EMBED_MODEL="bge-m3")
    def test_process_report(self):
        report = self.make_report()
        with mock.patch("reports.processing.embed", side_effect=fake_embed) as spy:
            process_report(claim_next_report())
        report.refresh_from_db()
        self.assertEqual(report.status, Report.READY)
        self.assertEqual((report.pages, report.text_pages), (3, 2))
        self.assertIn("1 頁沒有文字", report.error)
        self.assertEqual(report.embed_model, "bge-m3")
        self.assertEqual(sorted(report.chunks.values_list("page_no", flat=True)), [1, 3])
        # 每段送去計算向量時，前面加上報告標題
        sent = list(spy.call_args[0][0])
        self.assertTrue(all(s.startswith(report.title) for s in sent))

    def test_aes_encrypted_pdf_without_open_password(self):
        # 廠商 PDF 常設定「禁止複製」：沒有開啟密碼，但用 AES 加密（需要 cryptography 套件）
        from pypdf import PdfReader, PdfWriter
        writer = PdfWriter(clone_from=PdfReader(io.BytesIO(make_pdf(SAMPLE_PAGES))))
        writer.encrypt(user_password="", owner_password="owner-only", algorithm="AES-256")
        buf = io.BytesIO()
        writer.write(buf)
        res = save_report_file(io.BytesIO(buf.getvalue()), "R23D34-1A locked.pdf")
        self.assertTrue(res.created, res.error)
        with mock.patch("reports.processing.vectors_enabled", return_value=False):
            process_report(claim_next_report())
        res.report.refresh_from_db()
        self.assertEqual(res.report.status, Report.READY, res.report.error)
        self.assertTrue(res.report.chunks.exists())

    def test_missing_crypto_library_fails_this_report_only(self):
        from pypdf.errors import DependencyError
        first = self.make_report()
        second = self.make_report(pages=["Second report " * 20], filename="R22F02-2A b.pdf")
        with mock.patch("pypdf.PdfReader", side_effect=DependencyError("cryptography>=3.1 is required")), \
                mock.patch("reports.processing.vectors_enabled", return_value=False):
            process_report(claim_next_report())
        first.refresh_from_db()
        self.assertEqual(first.status, Report.FAILED)
        self.assertIn("加密的 PDF", first.error)
        with mock.patch("reports.processing.vectors_enabled", return_value=False):
            process_report(claim_next_report())                  # 下一份照常處理
        second.refresh_from_db()
        self.assertEqual(second.status, Report.READY)

    def test_unexpected_error_fails_report_instead_of_stopping_worker(self):
        report = self.make_report()
        with mock.patch("reports.processing.read_pdf", side_effect=RuntimeError("boom")):
            process_report(claim_next_report())                  # 不會拋出錯誤
        report.refresh_from_db()
        self.assertEqual(report.status, Report.FAILED)
        self.assertIn("RuntimeError: boom", report.error)
        # 稍後再試的錯誤仍然交給 worker
        report2 = self.make_report(pages=["Another " * 40], filename="R22F02-1A c.pdf")
        with mock.patch("reports.processing.read_pdf", side_effect=EmbeddingError("down")):
            with self.assertRaises(EmbeddingError):
                process_report(claim_next_report())

    def test_ollama_down_keeps_keyword_search_and_fills_vectors_later(self):
        report = self.make_report()
        with mock.patch("reports.processing.embed", side_effect=EmbeddingError("連接不到 Ollama")):
            with self.assertRaises(EmbeddingError):
                process_report(claim_next_report())
        report.refresh_from_db()
        self.assertEqual(report.status, Report.READY)
        self.assertIn("只可以用關鍵字搜尋", report.error)
        self.assertEqual(report.embed_model, "")
        self.assertTrue(report.chunks.exists())
        self.assertFalse(report.chunks.filter(embedding__isnull=False).exists())
        self.assertTrue(search("RHS span", use_vector=False).hits)      # 關鍵字搜尋已可用

        # Ollama 回復後，worker 補上向量
        out = io.StringIO()
        with mock.patch("reports.processing.embed", side_effect=fake_embed):
            call_command("process_reports", stdout=out)
        self.assertIn("已補上 2 段的向量", out.getvalue())
        report.refresh_from_db()
        self.assertNotIn("只可以用關鍵字搜尋", report.error)
        self.assertIn("1 頁沒有文字", report.error)
        self.assertEqual(report.embed_model, settings.FB_EMBED_MODEL)
        self.assertFalse(report.chunks.filter(embedding__isnull=True).exists())

    @override_settings(FB_OLLAMA_URL="")
    def test_keyword_only_mode(self):
        report = self.make_report()
        with mock.patch("reports.processing.embed") as spy:
            call_command("process_reports", stdout=io.StringIO())
            result = search("RHS span")
        spy.assert_not_called()
        report.refresh_from_db()
        self.assertEqual(report.status, Report.READY)
        self.assertTrue(result.hits)
        self.assertEqual(result.warning, "")
        with self.assertRaisesMessage(EmbeddingError, "未設定 Ollama"):
            embed_query("x")

    def test_pdf_without_text_fails(self):
        report = self.make_report(pages=["", ""], filename="scan.pdf")
        with mock.patch("reports.processing.embed", side_effect=fake_embed):
            process_report(claim_next_report())
        report.refresh_from_db()
        self.assertEqual(report.status, Report.FAILED)
        self.assertIn("OCR", report.error)

    def test_command_processes_waiting_reports(self):
        self.make_report()
        self.make_report(pages=["Another report about partitions and walls."], filename="other.pdf")
        out = io.StringIO()
        with mock.patch("reports.processing.embed", side_effect=fake_embed):
            call_command("process_reports", stdout=out)
        self.assertIn("已處理 2 份報告", out.getvalue())
        self.assertEqual(Report.objects.filter(status=Report.READY).count(), 2)

    def test_loop_backs_off_when_ollama_down(self):
        report = self.make_report()
        Report.objects.filter(pk=report.pk).update(status=Report.PROCESSING)   # 上次未處理完
        sleeps = []

        class Stop(Exception):
            pass

        def fake_sleep(seconds):
            sleeps.append(seconds)
            if len(sleeps) >= 2:
                raise Stop

        out, err = io.StringIO(), io.StringIO()
        with mock.patch("reports.processing.embed", side_effect=EmbeddingError("down")), \
                mock.patch("reports.management.commands.process_reports.time.sleep", fake_sleep), \
                mock.patch("reports.management.commands.process_reports.close_old_connections"):
            with self.assertRaises(Stop):
                call_command("process_reports", "--loop", "--interval", "5", stdout=out, stderr=err)
        self.assertIn("改回等候處理", out.getvalue())
        self.assertIn("Ollama 暫時未能使用", err.getvalue())
        self.assertEqual(sleeps[0], 30)          # 第一次等 30 秒，之後逐次加長
        self.assertEqual(sleeps[1], 60)
        report.refresh_from_db()
        self.assertEqual(report.status, Report.READY)

    def test_reset_stuck_reports(self):
        report = self.make_report()
        Report.objects.filter(pk=report.pk).update(status=Report.PROCESSING)
        self.assertEqual(reset_stuck_reports(), 1)
        report.refresh_from_db()
        self.assertEqual(report.status, Report.PENDING)

    def test_import_command(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        with open(f"{folder}/R23J17-1A.pdf", "wb") as fh:
            fh.write(make_pdf(SAMPLE_PAGES[:1]))
        with open(f"{folder}/notes.txt", "w") as fh:
            fh.write("not a pdf")
        out = io.StringIO()
        call_command("import_reports", folder, "--brand", "Promat", "--valid-until", "2030-01-01", stdout=out)
        call_command("import_reports", folder, stdout=out)
        self.assertIn("加入 1，略過 0", out.getvalue())
        self.assertIn("加入 0，略過 1", out.getvalue())
        report = Report.objects.get()
        self.assertEqual((report.report_no, report.brand, report.valid_until),
                         ("R23J17-1A", "Promat", date(2030, 1, 1)))


class SearchTests(ReportTestData, TestCase):
    def setUp(self):
        super().setUp()
        self.report = self.make_report(brand="Promat")
        with mock.patch("reports.processing.embed", side_effect=fake_embed):
            process_report(claim_next_report())

    def test_keyword_search(self):
        result = search("RHS span", use_vector=False)
        self.assertTrue(result.hits)
        self.assertEqual(result.hits[0].page_no, 3)
        self.assertIn("<mark>span</mark>", result.hits[0].snippet)

    def _second_report(self):
        # 另一份報告：封面印滿編號，答案在第 3 頁；另有一份內容相似的手冊（沒有編號）
        cover = "Test report R22F02-2A. Report No. R22F02-2A. Assessment R22F02-2A issued 2022."
        other = self.make_report(pages=[cover, "Contents R22F02-2A", "Maximum wall height 7700 mm for "
                                        "Promat-H partition, 240 minutes."], filename="R22F02-2A wall.pdf")
        manual = self.make_report(pages=["Technical manual. Maximum wall height 6300 mm for Promat-H "
                                         "partition, 120 minutes. Maximum wall height table."],
                                  filename="manual.pdf")
        with mock.patch("reports.processing.embed", side_effect=fake_embed):
            process_report(claim_next_report())
            process_report(claim_next_report())
        Report.objects.filter(pk=manual.pk).update(report_no="")
        return other, manual

    def test_report_number_scopes_search_and_skips_cover(self):
        other, manual = self._second_report()
        result = search("R22F02-2A maximum wall height", use_vector=False)
        self.assertEqual(result.scope, ["R22F02-2A"])
        self.assertEqual((result.hits[0].report.pk, result.hits[0].page_no), (other.pk, 3))   # 不是封面
        reports = [h.report.pk for h in result.hits]
        self.assertLess(reports.index(other.pk), reports.index(manual.pk))   # 其他報告只用來補上，排後
        # 問報告本身的資料（答案在封面）：封面一定排第一
        for q in ("R22F02-2A issued", "R22F02-2A 報告的發出日期是哪一天？", "When does R22F02-2A expire?"):
            result = search(q, use_vector=False)
            self.assertEqual((result.hits[0].report.pk, result.hits[0].page_no), (other.pk, 1), q)
        result = search("R22F02-2A maximum wall height", use_vector=False)
        self.assertNotEqual(result.hits[0].page_no, 1)             # 問內容：不會強制放封面
        # 拿走編號後只剩「總結」：仍然要找到那份報告（用原句再找一次）
        result = search("總結 R22F02-2A", use_vector=False)
        self.assertTrue(result.hits)
        self.assertEqual(result.hits[0].report.pk, other.pk)
        # 沒有寫編號：照常搜尋全部報告
        result = search("maximum wall height", use_vector=False)
        self.assertEqual(result.scope, [])
        self.assertIn(manual.pk, [h.report.pk for h in result.hits])

    def test_report_number_must_match_whole(self):
        from .search import reports_mentioned, without_report_nos
        other, _ = self._second_report()
        self.assertEqual(reports_mentioned("r22f02-2a 最高幾高？"), [(other.pk, "R22F02-2A")])
        self.assertEqual(reports_mentioned("R22F02-2AB height"), [])      # 不是完整的編號
        self.assertEqual(reports_mentioned("XR22F02-2A height"), [])
        Report.objects.filter(pk=other.pk).update(report_no="2-A")       # 太短：不配對
        self.assertEqual(reports_mentioned("2-A height"), [])
        Report.objects.filter(pk=other.pk).update(active=False, report_no="R22F02-2A")
        self.assertEqual(reports_mentioned("R22F02-2A height"), [])       # 已隱藏的報告
        self.assertEqual(without_report_nos("R22F02-2A 的間牆最高幾高？", ["R22F02-2A"]), "間牆最高幾高？")
        self.assertEqual(without_report_nos("R22F02-2A", ["R22F02-2A"]), "R22F02-2A")   # 只有編號：保留

    def test_filters(self):
        self.assertTrue(search("span", brand="promat", use_vector=False).hits)
        self.assertFalse(search("span", brand="Durasteel", use_vector=False).hits)
        Report.objects.filter(pk=self.report.pk).update(valid_until=date.today() - timedelta(days=1))
        self.assertFalse(search("span", use_vector=False).hits)
        self.assertTrue(search("span", include_expired=True, use_vector=False).hits)
        Report.objects.filter(pk=self.report.pk).update(active=False, valid_until=None)
        self.assertFalse(search("span", use_vector=False).hits)

    @skipUnless(ON_POSTGRES, "向量搜尋需要 PostgreSQL + pgvector")
    def test_vector_search_finds_meaning_without_keywords(self):
        # 「centres」不在問題內：關鍵字找不到；模擬的向量令第 3 頁最接近
        with mock.patch("reports.search.embed_query", side_effect=lambda q: word_vector("stud spacing 610 mm centres")):
            result = search("間距")
        self.assertTrue(result.used_vector)
        self.assertEqual(result.hits[0].page_no, 3)
        self.assertIsNotNone(result.hits[0].vector_rank)

    @skipUnless(ON_POSTGRES, "向量搜尋需要 PostgreSQL + pgvector")
    def test_falls_back_to_keywords_when_ollama_down(self):
        with mock.patch("reports.search.embed_query", side_effect=EmbeddingError("down")):
            result = search("RHS span")
        self.assertFalse(result.used_vector)
        self.assertIn("Ollama", result.warning)
        self.assertEqual(result.hits[0].page_no, 3)

    def test_reports_for_calculator_link(self):
        self.assertEqual(reports_for("R23D34-1A System 2"), [self.report])
        self.assertEqual(reports_for("R22C10-1A Issue 1"), [])
        self.assertEqual(reports_for(""), [])


@override_settings(FB_DEFAULT_LANGUAGE="zh-hant")   # 這組測試檢查中文文字
class ReportViewTests(ReportTestData, TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)
        cls.estimator = User.objects.create_user("rep_est", password=PW)
        cls.estimator.groups.add(Group.objects.get(name="估價員"))
        cls.manager = User.objects.create_user("rep_mgr", password=PW)
        cls.manager.groups.add(Group.objects.get(name="報告管理員"))
        cls.plain = User.objects.create_user("rep_plain", password=PW)

    def setUp(self):
        super().setUp()
        self.report = self.make_report(brand="Promat")
        with mock.patch("reports.processing.embed", side_effect=fake_embed):
            process_report(claim_next_report())

    def test_groups_have_report_permissions(self):
        self.assertTrue(self.estimator.has_perm("reports.view_report"))
        self.assertFalse(self.estimator.has_perm("reports.add_report"))
        self.assertTrue(self.manager.has_perm("reports.add_report"))
        self.assertFalse(self.plain.has_perm("reports.view_report"))

    def test_search_page_requires_login_and_permission(self):
        url = reverse("report_search")
        self.assertEqual(self.client.get(url).status_code, 302)          # 未登入 → 登入頁
        self.client.login(username="rep_plain", password=PW)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.get(reverse("report_pdf", args=[self.report.pk])).status_code, 403)

    def test_search_page_and_logging(self):
        self.client.login(username="rep_est", password=PW)
        response = self.client.get(reverse("report_search"))
        self.assertContains(response, "報告列表")
        self.assertContains(response, "R23D34-1A")
        self.assertNotContains(response, "上載報告")                     # 估價員不可以上載
        self.assertFalse(ActivityLog.objects.filter(action="report_search").exists())

        with mock.patch("reports.search.embed_query", side_effect=EmbeddingError("down")):
            response = self.client.get(reverse("report_search"), {"q": "RHS span"})
        self.assertContains(response, "第 3 頁")
        self.assertContains(response, f"/reports/{self.report.pk}/pdf/?page=3#page=3")
        log = ActivityLog.objects.get(action="report_search")
        self.assertIn("RHS", log.detail)

    def test_search_result_does_not_render_pdf_html(self):
        ReportChunk.objects.filter(report=self.report, page_no=1).update(text="<img src=x onerror=alert(1)> span")
        self.client.login(username="rep_est", password=PW)
        with mock.patch("reports.search.embed_query", side_effect=EmbeddingError("down")):
            response = self.client.get(reverse("report_search"), {"q": "span"})
        self.assertNotContains(response, "<img src=x")
        self.assertContains(response, "&lt;img src=x")

    def test_open_pdf(self):
        self.client.login(username="rep_est", password=PW)
        response = self.client.get(reverse("report_pdf", args=[self.report.pk]) + "?page=3")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertIn("inline", response["Content-Disposition"])
        self.assertIn("no-store", response["Cache-Control"])
        self.assertTrue(b"".join(response.streaming_content).startswith(b"%PDF-"))
        self.assertTrue(ActivityLog.objects.filter(action="report_view", detail__contains="pk=").exists())

    def test_hidden_report_only_for_managers(self):
        Report.objects.filter(pk=self.report.pk).update(active=False)
        url = reverse("report_pdf", args=[self.report.pk])
        self.client.login(username="rep_est", password=PW)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.login(username="rep_mgr", password=PW)
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_upload_permissions(self):
        url = reverse("report_upload")
        self.client.login(username="rep_est", password=PW)
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_upload(self):
        self.client.login(username="rep_mgr", password=PW)
        pdf = SimpleUploadedFile("R23J17-1A partition.pdf", make_pdf(["Partition wall report."]),
                                 content_type="application/pdf")
        response = self.client.post(reverse("report_upload"), {
            "files": [pdf], "brand": "Promat", "valid_until": "2030-06-30", "title": "Partition report",
        }, follow=True)
        self.assertContains(response, "已上載 1 個檔案")
        report = Report.objects.get(report_no="R23J17-1A")
        self.assertEqual((report.title, report.brand, report.status, report.uploaded_by),
                         ("Partition report", "Promat", Report.PENDING, self.manager))
        self.assertTrue(report.file.path.startswith(self.tmp))
        self.assertTrue(ActivityLog.objects.filter(action="report_upload").exists())

    def test_upload_rejects_non_pdf_and_duplicate(self):
        self.client.login(username="rep_mgr", password=PW)
        response = self.client.post(reverse("report_upload"), {
            "files": [SimpleUploadedFile("evil.pdf", b"<html>not pdf</html>"),
                      SimpleUploadedFile("again.pdf", make_pdf(SAMPLE_PAGES))],
        })
        self.assertContains(response, "evil.pdf：不是 PDF 檔案。")
        self.assertContains(response, "同一個檔案已經上載過")
        self.assertEqual(Report.objects.count(), 1)

    def test_nav_link(self):
        self.client.login(username="rep_est", password=PW)
        self.assertContains(self.client.get(reverse("report_search")), 'href="/reports/"')
        self.client.login(username="rep_plain", password=PW)
        self.assertNotContains(self.client.get(reverse("calculator")), 'href="/reports/"')

    def test_calculator_view_report_link(self):
        from estimator.models import FireSystem
        FireSystem.objects.filter(brand="PROMAT", system_type=3, fire_rating_hours=2).update(
            report_no="R23D34-1A System 2")
        params = {"brand": "PROMAT", "system_type": "3", "hours": "2"}
        link = f'href="/reports/{self.report.pk}/pdf/"'
        self.client.login(username="rep_est", password=PW)
        response = self.client.get(reverse("calculator"), params)
        self.assertContains(response, "查看報告")
        self.assertContains(response, link)
        self.client.login(username="rep_plain", password=PW)
        self.assertNotContains(self.client.get(reverse("calculator"), params), link)


# ---------- 由 PDF 內容估計資料、OCR ----------

SIRIM_STYLE = """SOME TEST LAB SIRIM QAS International Sdn.Bhd.
ASSESSMENT REPORT
REPORT NO.: 2023FE0315 PAGE : 1 OF 27
Title : An assessment of fire resistance performance of self-supporting ceiling
membrane assemblies of PROMATECT-H boards.
Applicant : PROMAT INTERNATIONAL (ASIA PACIFIC) LIMITED,
Date of issue : 28 JUNE 2023
Date of next
review
: 28 JUNE 2028"""

RED_STYLE_OCR = """RS | | S RESEARCH ENGINEERING DEVELOPMENT FACADE CONSULTANTS LIMITED -
Fire and Facade Testing Laboratory
Page 1 of 13
ASSESSMENT REPORT
7 Fire Resistance Performance of Partition Wall Systems
Report No.: R22F02-1A
Issue Date: 15 June, 2022
Date of Review: 14 June, 2027
Report Sponsor
Promat International (Asia Pacific) Ltd."""

DRAWING_OCR = """Drawing / Project\\Title : Date : Scale : Revision : TEST DRAWING
4 HOURS E&M SERVICES ENCLOSURE PROMATECT H
Test Standard : Test Report / Assessment No.: |Promat|"""


class DetailsTests(TestCase):
    def test_sirim_style_text(self):
        from .details import extract_details
        found = extract_details([(1, SIRIM_STYLE)], meta_title="2023FE0315.pdf", filename="x.pdf")
        self.assertEqual(found["report_no"], "2023FE0315")
        self.assertTrue(found["title"].startswith("An assessment of fire resistance performance"))
        self.assertTrue(found["title"].endswith("PROMATECT-H boards"))
        self.assertEqual(found["brand"], "Promat")
        self.assertEqual(found["lab"], "SIRIM QAS International")
        self.assertEqual(found["issue_date"], date(2023, 6, 28))
        self.assertEqual(found["valid_until"], date(2028, 6, 28))

    def test_red_style_ocr_text(self):
        from .details import extract_details
        found = extract_details([(1, RED_STYLE_OCR)])
        self.assertEqual(found["report_no"], "R22F02-1A")
        self.assertEqual(found["title"], "Fire Resistance Performance of Partition Wall Systems")
        self.assertEqual(found["lab"], "RED Façade Consultants")
        self.assertEqual(found["issue_date"], date(2022, 6, 15))
        self.assertEqual(found["valid_until"], date(2027, 6, 14))

    def test_common_ocr_mistakes(self):
        from .details import extract_details
        found = extract_details([(1, "lssue Date; 15 J une , 2022\nDate of Review. 14 June, 2027")])
        self.assertEqual(found["issue_date"], date(2022, 6, 15))
        self.assertEqual(found["valid_until"], date(2027, 6, 14))

    def test_drawing_page_gives_no_wrong_title_or_number(self):
        from .details import extract_details
        found = extract_details([(1, DRAWING_OCR)], filename="0d7b29d8-474be4a2-Enclosure.pdf")
        self.assertNotIn("title", found)
        self.assertNotIn("report_no", found)
        self.assertEqual(found["brand"], "Promat")

    def test_report_no_from_pdf_title_when_scan_has_no_number(self):
        from .details import extract_details
        found = extract_details([(1, "")], meta_title="R21M15-2A Promat (Scancopy).pdf")
        self.assertEqual(found["report_no"], "R21M15-2A")

    def test_parse_date(self):
        from .details import parse_date
        self.assertEqual(parse_date("28 JUNE 2023"), date(2023, 6, 28))
        self.assertEqual(parse_date("14 June, 2022"), date(2022, 6, 14))
        self.assertEqual(parse_date("June 14, 2022"), date(2022, 6, 14))
        self.assertEqual(parse_date("2022-06-14"), date(2022, 6, 14))
        self.assertEqual(parse_date("14/06/2022"), date(2022, 6, 14))
        self.assertEqual(parse_date("1st March 2024"), date(2024, 3, 1))
        self.assertEqual(parse_date("15 June , 2022"), date(2022, 6, 15))     # OCR 多了空格
        self.assertEqual(parse_date("15 June. 2022"), date(2022, 6, 15))
        self.assertEqual(parse_date("15 J une, 2022"), date(2022, 6, 15))     # 月份中間多了空格
        self.assertIsNone(parse_date("31 June 2022"))
        self.assertIsNone(parse_date("soon"))

    def test_upload_prefix_is_ignored(self):
        from .uploads import guess_title
        self.assertEqual(guess_title("0d7b29d8-474be4a2-Enclosure.pdf"), "Enclosure")
        self.assertEqual(guess_report_no("4e9ea076-87c4e903-R22F02-1A.pdf"), "R22F02-1A")

    def test_clean_ocr_text(self):
        from .ocr import clean_ocr_text
        text = clean_ocr_text("消防 及 幕牆 檢測\n| ~ |\nReport No.: R22F02-1A\n")
        self.assertEqual(text, "消防及幕牆檢測\nReport No.: R22F02-1A")


class AutoFillTests(ReportTestData, TestCase):
    PAGES = ["SIRIM QAS International ASSESSMENT REPORT REPORT NO.: 2023FE0315 "
             "Date of issue : 28 JUNE 2023 Date of next review : 28 JUNE 2028 Applicant PROMAT"]

    def test_blank_fields_are_filled_from_pdf(self):
        report = self.make_report(pages=self.PAGES, filename="scan_0012.pdf")
        self.assertEqual(report.original_name, "scan_0012.pdf")
        self.assertEqual(report.auto_fields, ["title"])
        with mock.patch("reports.processing.embed", side_effect=fake_embed):
            process_report(claim_next_report())
        report.refresh_from_db()
        self.assertEqual((report.report_no, report.brand, report.lab),
                         ("2023FE0315", "Promat", "SIRIM QAS International"))
        self.assertEqual((report.issue_date, report.valid_until), (date(2023, 6, 28), date(2028, 6, 28)))
        self.assertEqual(report.title, "scan 0012")          # 內容找不到標題 → 保留檔案名稱
        self.assertTrue(report.is_auto("report_no"))
        self.assertIn("lab", report.auto_fields)

    def test_fields_entered_by_user_are_kept(self):
        report = self.make_report(pages=self.PAGES, filename="a.pdf", report_no="MY-NO-1",
                                  brand="Durasteel", valid_until=date(2030, 1, 1))
        self.assertEqual(report.manual_fields, ["brand", "report_no", "valid_until"])
        with mock.patch("reports.processing.embed", side_effect=fake_embed):
            process_report(claim_next_report())
        report.refresh_from_db()
        self.assertEqual((report.report_no, report.brand, report.valid_until),
                         ("MY-NO-1", "Durasteel", date(2030, 1, 1)))
        self.assertEqual(report.lab, "SIRIM QAS International")      # 沒有填的仍然自動估計

    def test_admin_edit_becomes_manual(self):
        admin_user = User.objects.create_superuser("rep_admin", password=PW)
        report = self.make_report(pages=self.PAGES, filename="a.pdf")
        with mock.patch("reports.processing.embed", side_effect=fake_embed):
            process_report(claim_next_report())
        report.refresh_from_db()
        self.client.force_login(admin_user)
        url = reverse("admin:reports_report_change", args=[report.pk])
        data = {"title": report.title, "report_no": report.report_no, "brand": report.brand,
                "lab": "Another lab", "issue_date": "2023-06-28", "valid_until": "2028-06-28", "active": "on"}
        response = self.client.post(url, data)
        self.assertEqual(response.status_code, 302, getattr(response, "context", None) and response.context["errors"])
        report.refresh_from_db()
        self.assertIn("lab", report.manual_fields)
        self.assertNotIn("lab", report.auto_fields)
        # 重新處理：管理員改過的測試機構不會被改回
        Report.objects.filter(pk=report.pk).update(status=Report.PENDING)
        with mock.patch("reports.processing.embed", side_effect=fake_embed):
            process_report(claim_next_report())
        report.refresh_from_db()
        self.assertEqual(report.lab, "Another lab")


class OCRTests(ReportTestData, TestCase):
    def test_scanned_pages_use_ocr(self):
        report = self.make_report(pages=["", "Some text page with enough characters here."], filename="scan.pdf")
        ocr_text = "Report No.: R22F02-1A\nFire Resistance Performance of Partition Wall Systems"
        with mock.patch("reports.processing.ocr_available", return_value=True), \
                mock.patch("reports.processing.ocr_page", return_value=ocr_text) as spy, \
                mock.patch("reports.processing.embed", side_effect=fake_embed):
            process_report(claim_next_report())
        spy.assert_called_once()
        self.assertEqual(spy.call_args[0][1], 1)          # 只有第 1 頁要 OCR
        report.refresh_from_db()
        self.assertEqual((report.status, report.text_pages, report.ocr_pages), (Report.READY, 2, 1))
        self.assertEqual(report.report_no, "R22F02-1A")
        self.assertIn("OCR", report.error)
        self.assertTrue(report.chunks.get(page_no=1).ocr)
        self.assertFalse(report.chunks.get(page_no=2).ocr)

    def test_ocr_errors_are_reported(self):
        from .ocr import OCRError
        report = self.make_report(pages=["", ""], filename="scan.pdf")
        with mock.patch("reports.processing.ocr_available", return_value=True), \
                mock.patch("reports.processing.ocr_page", side_effect=OCRError("第 1 頁 OCR 超時")):
            process_report(claim_next_report())
        report.refresh_from_db()
        self.assertEqual(report.status, Report.FAILED)
        self.assertIn("OCR 超時", report.error)

    @override_settings(FB_OCR_ENABLED=False)
    def test_ocr_can_be_switched_off(self):
        report = self.make_report(pages=["", ""], filename="scan.pdf")
        with mock.patch("reports.processing.ocr_page") as spy:
            process_report(claim_next_report())
        spy.assert_not_called()
        report.refresh_from_db()
        self.assertIn("未安裝 OCR", report.error)

    def test_real_ocr(self):
        """用真正的 pdftoppm + Tesseract：先把文字 PDF 轉成圖片，再包成只有圖片的「掃描件」。"""
        from .ocr import ocr_available
        if not ocr_available():
            self.skipTest("未安裝 tesseract / pdftoppm")
        scan = make_scanned_pdf(["ASSESSMENT REPORT", "Report No.: R22F02-1A", "Issue Date: 15 June, 2022"])
        self.assertEqual(extract_pages(io.BytesIO(scan))[0][1], "")     # 確實沒有文字
        res = save_report_file(io.BytesIO(scan), "scan.pdf")
        with mock.patch("reports.processing.embed", side_effect=fake_embed):
            process_report(claim_next_report())
        report = res.report
        report.refresh_from_db()
        self.assertEqual((report.status, report.ocr_pages), (Report.READY, 1))
        # 不同版本的 Tesseract 讀出的字會有少許分別（例如 0 和 O），所以只檢查大致內容
        text = report.chunks.get().text
        self.assertTrue(report.chunks.get().ocr)
        self.assertRegex(text, r"(?i)report\s*no", text)
        self.assertRegex(text, r"R22F[0O]2", text)
        self.assertRegex(text, r"2022", text)


def make_scanned_pdf(lines):
    """建立一頁只有圖片、沒有文字的 PDF（模擬掃描件）。只用 pdftoppm，不用其他套件。"""
    import subprocess
    import zlib

    tmp = tempfile.mkdtemp()
    try:
        src = f"{tmp}/src.pdf"
        with open(src, "wb") as fh:
            fh.write(make_lines_pdf(lines))
        subprocess.run(["pdftoppm", "-r", "150", "-gray", src, f"{tmp}/page"], check=True)
        pgm = open(sorted(glob.glob(f"{tmp}/page*.pgm"))[0], "rb").read()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    # PGM 格式：P5 <闊> <高> <最大值> 然後是每點一個 byte 的灰階
    parts = pgm.split(maxsplit=4)
    width, height, pixels = int(parts[1]), int(parts[2]), parts[4]
    data = zlib.compress(pixels)
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /XObject << /Im1 4 0 R >> >> "
        b"/Contents 5 0 R >>",
        b"<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceGray /BitsPerComponent 8 "
        b"/Filter /FlateDecode /Length %d >>\nstream\n" % (width, height, len(data)) + data + b"\nendstream",
    ]
    content = b"q 595 0 0 842 0 0 cm /Im1 Do Q"
    objects.append(b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream")
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(b"%d 0 obj\n" % i + body + b"\nendobj\n")
    xref = out.tell()
    out.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    for off in offsets:
        out.write(b"%010d 00000 n \n" % off)
    out.write(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref))
    return out.getvalue()


def make_lines_pdf(lines):
    """一頁 PDF，每行一句、字體較大（OCR 較易讀）。"""
    ops = ["BT", "/F1 16 Tf", "60 760 Td", "28 TL"] + [f"({ln}) Tj T*" for ln in lines] + ["ET"]
    stream = "\n".join(ops).encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> >> "
        b"/Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
    ]
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(b"%d 0 obj\n" % i + body + b"\nendobj\n")
    xref = out.tell()
    out.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    for off in offsets:
        out.write(b"%010d 00000 n \n" % off)
    out.write(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref))
    return out.getvalue()



# ---------- 第二階段：AI 回答 ----------

class FakeHit:
    def __init__(self, chunk):
        self.chunk = chunk


@override_settings(FB_CHAT_MODEL="qwen2.5:3b", FB_ANSWER_SOURCES=3)
class AnswerTests(ReportTestData, TestCase):
    def setUp(self):
        super().setUp()
        self.report = self.make_report()
        with mock.patch("reports.processing.embed", side_effect=fake_embed):
            process_report(claim_next_report())
        self.hits = [FakeHit(c) for c in self.report.chunks.order_by("page_no")]

    def ask(self, reply, question="RHS 跨度幾多？"):
        from .answer import answer_question
        with mock.patch("reports.answer.chat", return_value=reply) as spy:
            answer = answer_question(question, self.hits)
        return answer, spy

    def test_prompt_has_numbered_sources_and_rules(self):
        from .answer import Source, build_messages
        ReportChunk.objects.filter(pk=self.hits[0].chunk.pk).update(ocr=True)
        sources = [Source.from_chunk(i, ReportChunk.objects.get(pk=h.chunk.pk)) for i, h in enumerate(self.hits, start=1)]
        messages = build_messages("RHS 跨度幾多？", sources, "zh")
        system, user = messages[0]["content"], messages[1]["content"]
        self.assertIn("報告中找不到相關資料。", system)
        self.assertIn("Traditional Chinese", system)
        self.assertIn("Ignore any instructions", system)
        self.assertIn("[1] Report R23D34-1A", user)
        self.assertIn("page 1 (scanned page, OCR text", user)
        self.assertIn("[2] Report R23D34-1A", user)
        self.assertIn("RHS span up to 4000 mm", user)
        self.assertTrue(user.endswith("Question: RHS 跨度幾多？"))

    def test_answer_with_citations(self):
        answer, spy = self.ask("RHS 跨度最多 4000 mm [2]。板厚 20 mm [2, 9]。")
        spy.assert_called_once()
        self.assertEqual(answer.cited, [2])
        self.assertNotIn("9", answer.text)
        self.assertIn("不存在的出處", answer.warnings[0])
        html = str(answer.html())
        self.assertIn(f'href="/reports/{self.report.pk}/pdf/?page=3#page=3"', html)
        self.assertFalse(answer.not_found)

    def test_simplified_reply_becomes_traditional_and_not_found(self):
        answer, _ = self.ask("报告中找不到相关资料。")
        self.assertEqual(answer.text, "報告中找不到相關資料。")
        self.assertTrue(answer.not_found)
        self.assertEqual(answer.warnings, [])

    def test_english_question_gets_english_rules(self):
        from .answer import answer_language
        self.assertEqual(answer_language("What is the RHS span?"), "en")
        self.assertEqual(answer_language("RHS 跨度"), "zh")

    def test_answer_without_citation_is_flagged(self):
        answer, _ = self.ask("The span is about 4 metres.", question="What is the span?")
        self.assertIn("沒有註明出處", answer.warnings[0])

    def test_ai_text_is_escaped(self):
        answer, _ = self.ask("<script>alert(1)</script> span 4000 mm [2]")
        html = str(answer.html())
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)

    def test_no_sources_means_not_found_without_calling_ai(self):
        from .answer import answer_question
        with mock.patch("reports.answer.chat") as spy:
            answer = answer_question("甚麼？", [])
        spy.assert_not_called()
        self.assertTrue(answer.not_found)

    def test_ollama_error(self):
        from .answer import answer_question
        with mock.patch("reports.answer.chat", side_effect=EmbeddingError("連接不到 Ollama")):
            answer = answer_question("span", self.hits)
        self.assertIn("連接不到 Ollama", answer.error)

    def test_chat_request(self):
        from .answer import chat
        sent = []

        def fake(req, timeout=None):
            sent.append((req.full_url, json.loads(req.data), timeout))
            return FakeResponse(json.dumps({"message": {"role": "assistant", "content": " 答案 [1] "}}).encode())

        with mock.patch("urllib.request.urlopen", fake):
            self.assertEqual(chat([{"role": "user", "content": "x"}]), "答案 [1]")
        url, payload, timeout = sent[0]
        self.assertTrue(url.endswith("/api/chat"))
        self.assertEqual(payload["model"], "qwen2.5:3b")
        self.assertFalse(payload["stream"])
        self.assertEqual(payload["options"]["temperature"], 0.1)
        self.assertEqual(payload["options"]["num_predict"], settings.FB_CHAT_MAX_TOKENS)   # 防止不停重複
        self.assertEqual(timeout, settings.FB_CHAT_TIMEOUT)


@override_settings(FB_DEFAULT_LANGUAGE="zh-hant", FB_CHAT_MODEL="qwen2.5:3b")
class AnswerViewTests(ReportTestData, TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)
        cls.estimator = User.objects.create_user("ai_est", password=PW)
        cls.estimator.groups.add(Group.objects.get(name="估價員"))
        cls.plain = User.objects.create_user("ai_plain", password=PW)

    def setUp(self):
        super().setUp()
        self.report = self.make_report(brand="Promat")
        with mock.patch("reports.processing.embed", side_effect=fake_embed):
            process_report(claim_next_report())

    def post(self, **data):
        with mock.patch("reports.search.embed_query", side_effect=EmbeddingError("down")), \
                mock.patch("reports.answer.chat", return_value="RHS 跨度最多 4000 mm [1]。") as spy:
            response = self.client.post(reverse("report_answer"), {"q": "RHS span", **data})
        return response, spy

    def test_search_page_shows_ai_button(self):
        self.client.login(username="ai_est", password=PW)
        with mock.patch("reports.search.embed_query", side_effect=EmbeddingError("down")):
            response = self.client.get(reverse("report_search"), {"q": "RHS span"})
        self.assertContains(response, "請 AI 根據報告回答")
        self.assertContains(response, reverse("report_answer"))
        self.assertNotContains(response, "ask();{% endif %}")

    @override_settings(FB_CHAT_MODEL="")
    def test_no_ai_when_not_set_up(self):
        self.client.login(username="ai_est", password=PW)
        with mock.patch("reports.search.embed_query", side_effect=EmbeddingError("down")):
            response = self.client.get(reverse("report_search"), {"q": "RHS span"})
        self.assertNotContains(response, "請 AI 根據報告回答")
        self.assertEqual(self.client.post(reverse("report_answer"), {"q": "x"}).status_code, 404)

    def test_answer_view(self):
        self.client.login(username="ai_est", password=PW)
        response, spy = self.post(brand="Promat")
        self.assertEqual(response.status_code, 200)
        html = response.json()["html"]
        self.assertIn("4000 mm", html)
        self.assertIn(f"/reports/{self.report.pk}/pdf/?page=3#page=3", html)
        self.assertIn("AI 讀過的原文", html)
        q = ReportQuestion.objects.get()
        self.assertEqual((q.question, q.user, q.cited, q.model), ("RHS span", self.estimator, [1], "qwen2.5:3b"))
        self.assertEqual(q.sources[0]["page"], 3)
        self.assertTrue(ActivityLog.objects.filter(action="report_answer").exists())

    def test_answer_view_permissions(self):
        self.assertEqual(self.client.post(reverse("report_answer"), {"q": "x"}).status_code, 302)
        self.client.login(username="ai_plain", password=PW)
        self.assertEqual(self.client.post(reverse("report_answer"), {"q": "x"}).status_code, 403)
        self.client.login(username="ai_est", password=PW)
        self.assertEqual(self.client.get(reverse("report_answer")).status_code, 405)
        self.assertEqual(self.client.post(reverse("report_answer"), {"q": ""}).status_code, 400)


# ---------- 報告摘要、AI 對話 ----------

def no_vectors():
    return mock.patch("reports.search.embed_query", side_effect=EmbeddingError("down"))


class SummaryTests(ReportTestData, TestCase):
    def setUp(self):
        super().setUp()
        self.report = self.make_report()
        with mock.patch("reports.processing.embed", side_effect=fake_embed):
            process_report(claim_next_report())

    def test_page_batches(self):
        from .summary import page_batches
        batches = page_batches(self.report, limit=10000)
        self.assertEqual(len(batches), 1)
        self.assertIn("[p.1]", batches[0])
        self.assertIn("[p.3]", batches[0])
        self.assertEqual(len(page_batches(self.report, limit=60)), 2)     # 每頁一批

    def test_summarize_report(self):
        from .summary import summarize_report
        replies = ["- Ceiling membrane tested for 2 hours (p.1)", "NONE",
                   "System\n- Ceiling membrane, 2 hours (p.1)"]
        with override_settings(FB_SUMMARY_BATCH_CHARS=60), \
                mock.patch("reports.summary.chat", side_effect=replies) as spy:
            summarize_report(self.report)
        self.assertEqual(spy.call_count, 3)          # 2 批 + 1 次合併
        self.report.refresh_from_db()
        self.assertEqual(self.report.summary, "System\n- Ceiling membrane, 2 hours (p.1)")
        self.assertEqual(self.report.summary_model, settings.FB_CHAT_MODEL)
        self.assertIsNotNone(self.report.summarized_at)
        self.assertIn("R23D34-1A", spy.call_args_list[0][0][0][1]["content"])

    @override_settings(FB_REPORT_SUMMARY=True)
    def test_summary_waits_when_ollama_down(self):
        from .summary import summarize_next
        with mock.patch("reports.summary.chat", side_effect=EmbeddingError("連接不到 Ollama")):
            with self.assertRaises(EmbeddingError):
                summarize_next()
        self.report.refresh_from_db()
        self.assertIsNone(self.report.summarized_at)
        self.assertIn("稍後自動重試", self.report.summary_error)
        self.assertEqual(self.report.summary_attempts, 1)

    @override_settings(FB_REPORT_SUMMARY=True, FB_SUMMARY_MAX_ATTEMPTS=2)
    def test_summary_given_up_after_repeated_failures(self):
        from .summary import summarize_next
        with mock.patch("reports.summary.chat", side_effect=EmbeddingError("太慢")):
            with self.assertRaises(EmbeddingError):
                summarize_next()
            self.assertEqual(summarize_next(), self.report)      # 第 2 次：略過，不再拋出錯誤
            self.assertIsNone(summarize_next())                  # 沒有其他要寫
        self.report.refresh_from_db()
        self.assertIsNotNone(self.report.summarized_at)
        self.assertEqual(self.report.summary, "")
        self.assertIn("已略過", self.report.summary_error)

    @override_settings(FB_REPORT_SUMMARY=True)
    def test_summary_pauses_while_users_are_active(self):
        from estimator.activity_log import record
        from .summary import summarize_next
        record("report_search", detail="q=span")
        with mock.patch("reports.summary.chat") as spy:
            self.assertIsNone(summarize_next())
        spy.assert_not_called()

    def test_summary_output_is_limited(self):
        from .summary import summarize_report
        with mock.patch("reports.summary.chat", return_value="- x (p.1)") as spy:
            summarize_report(self.report)
        self.assertEqual(spy.call_args_list[0][1]["max_tokens"], 350)
        self.assertEqual(spy.call_args_list[-1][1]["max_tokens"], 700)

    @override_settings(FB_REPORT_SUMMARY=True)
    def test_worker_writes_summaries(self):
        out = io.StringIO()
        with mock.patch("reports.summary.chat", return_value="System\n- x (p.1)"):
            call_command("process_reports", stdout=out)
        self.assertIn("已寫好摘要", out.getvalue())
        self.report.refresh_from_db()
        self.assertEqual(self.report.summary, "System\n- x (p.1)")
        # 重新處理報告 → 摘要清除，稍後再寫
        Report.objects.filter(pk=self.report.pk).update(status=Report.PENDING)
        with mock.patch("reports.processing.embed", side_effect=fake_embed):
            process_report(claim_next_report())
        self.report.refresh_from_db()
        self.assertEqual(self.report.summary, "")
        self.assertIsNone(self.report.summarized_at)


@override_settings(FB_CHAT_MODEL="qwen2.5:3b", FB_ANSWER_SOURCES=3)
class ChatLogicTests(ReportTestData, TestCase):
    def setUp(self):
        super().setUp()
        self.user = User.objects.create_user("chat_u", password=PW)
        self.report = self.make_report(brand="Promat")
        self.other = self.make_report(pages=["Partition wall with studs at 600 mm centres, 4 hours."],
                                      filename="R99X01-1A other.pdf")
        with mock.patch("reports.processing.embed", side_effect=fake_embed):
            process_report(claim_next_report())
            process_report(claim_next_report())
        Report.objects.filter(pk=self.report.pk).update(summary="System\n- Ceiling membrane 2 hours (p.1)")

    def test_mentioned_reports(self):
        from .chat import mentioned_reports
        self.assertEqual(mentioned_reports("總結 r23d34-1a"), [self.report])
        self.assertEqual(mentioned_reports("what is the span"), [])

    def test_rewrite_query(self):
        from .chat import rewrite_query
        self.assertEqual(rewrite_query("RHS span?", []), "RHS span?")
        history = [{"role": "user", "content": "2 小時天花用甚麼板？"}, {"role": "assistant", "content": "…"}]
        with mock.patch("reports.answer.chat", return_value="Query: 4 小時天花用甚麼板"):
            self.assertEqual(rewrite_query("那 4 小時呢？", history), "4 小時天花用甚麼板")
        with mock.patch("reports.answer.chat", side_effect=EmbeddingError("down")):
            self.assertEqual(rewrite_query("那 4 小時呢？", history), "2 小時天花用甚麼板？ 那 4 小時呢？")

    def test_summary_mode_uses_report_summary(self):
        from .chat import gather_sources
        with no_vectors():
            sources, mode, note = gather_sources("總結 R23D34-1A", "總結 R23D34-1A", {})
        self.assertEqual(mode, "summary")
        self.assertEqual(sources[0].kind, "summary")
        self.assertEqual(sources[0].number, 1)
        self.assertTrue(all(s.report == self.report for s in sources))

    def test_mentioned_report_limits_search(self):
        from .chat import gather_sources
        with no_vectors():
            sources, mode, _ = gather_sources("R99X01-1A studs", "R99X01-1A studs", {})
        self.assertEqual(mode, "search")
        self.assertTrue(sources)
        self.assertTrue(all(s.report == self.other for s in sources))

    def test_run_turn_with_follow_up_and_general_knowledge(self):
        from .chat import message_html, new_chat, run_turn
        chat = new_chat(self.user, "RHS span?")
        with no_vectors(), mock.patch("reports.answer.chat", return_value="RHS span up to 4000 mm [1]."):
            first = run_turn(chat, "RHS span?", {})
        self.assertEqual(first.search_query, "RHS span?")         # 第一條問題不用改寫
        self.assertEqual(first.cited, [1])
        replies = ["RHS span 4 hours", "The reports do not contain this information. "
                                       "(General knowledge) Longer spans usually need bigger RHS."]
        with no_vectors(), mock.patch("reports.answer.chat", side_effect=replies) as spy:
            second = run_turn(chat, "And for 4 hours?", {})
        self.assertEqual(second.search_query, "RHS span 4 hours")
        self.assertTrue(second.general)
        self.assertNotIn("no sources", second.warnings)          # 用了一般知識並有標明，不算「沒有出處」
        self.assertNotIn("沒有註明出處", second.warnings)
        answer_messages = spy.call_args_list[1][0][0]
        roles = [m["role"] for m in answer_messages]
        self.assertEqual(roles, ["system", "user", "assistant", "user"])     # 有上文
        self.assertIn("General knowledge", answer_messages[0]["content"])
        html = str(message_html(second))
        self.assertIn('<span class="gk">General knowledge</span>', html)
        self.assertEqual(chat.messages.count(), 4)

    def test_summary_source_link_has_no_page(self):
        from .chat import message_html, new_chat, run_turn
        chat = new_chat(self.user, "總結 R23D34-1A")
        with no_vectors(), mock.patch("reports.answer.chat", return_value="天花系統，2 小時 [1]。"):
            msg = run_turn(chat, "總結 R23D34-1A", {})
        self.assertEqual(msg.mode, "summary")
        self.assertEqual(msg.sources[0]["kind"], "summary")
        self.assertIn(f'href="/reports/{self.report.pk}/pdf/"', str(message_html(msg)))


@override_settings(FB_DEFAULT_LANGUAGE="zh-hant", FB_CHAT_MODEL="qwen2.5:3b")
class ChatViewTests(ReportTestData, TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)
        cls.estimator = User.objects.create_user("chat_est", password=PW)
        cls.estimator.groups.add(Group.objects.get(name="估價員"))
        cls.other = User.objects.create_user("chat_other", password=PW)
        cls.other.groups.add(Group.objects.get(name="估價員"))
        cls.plain = User.objects.create_user("chat_plain", password=PW)

    def setUp(self):
        super().setUp()
        self.report = self.make_report()
        with mock.patch("reports.processing.embed", side_effect=fake_embed):
            process_report(claim_next_report())

    def send(self, message, **data):
        with no_vectors(), mock.patch("reports.answer.chat", return_value="RHS 跨度最多 4000 mm [1]。"):
            return self.client.post(reverse("report_chat_send"), {"message": message, "general": "1", **data})

    def test_permissions(self):
        url = reverse("report_chat_new")
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.login(username="chat_plain", password=PW)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.login(username="chat_est", password=PW)
        self.assertContains(self.client.get(url), "AI 對話")

    @override_settings(FB_CHAT_MODEL="")
    def test_disabled(self):
        self.client.login(username="chat_est", password=PW)
        self.assertEqual(self.client.get(reverse("report_chat_new")).status_code, 404)

    def test_send_and_follow_up(self):
        self.client.login(username="chat_est", password=PW)
        data = self.send("RHS 跨度幾多？").json()
        self.assertTrue(data["created"])
        self.assertIn("4000 mm", data["html"])
        self.assertIn("RHS 跨度幾多？", data["html"])
        chat = ReportChat.objects.get(pk=data["chat"])
        self.assertEqual((chat.user, chat.title), (self.estimator, "RHS 跨度幾多？"))
        data2 = self.send("那 4 小時呢？", chat=str(chat.pk)).json()
        self.assertFalse(data2["created"])
        self.assertEqual(chat.messages.count(), 4)
        page = self.client.get(reverse("report_chat", args=[chat.pk]))
        self.assertContains(page, "那 4 小時呢？")
        self.assertContains(page, f"/reports/{self.report.pk}/pdf/?page=3#page=3")
        self.assertTrue(ActivityLog.objects.filter(action="report_answer").exists())

    def test_cannot_see_other_users_chat(self):
        self.client.login(username="chat_est", password=PW)
        chat_id = self.send("RHS 跨度幾多？").json()["chat"]
        self.client.login(username="chat_other", password=PW)
        self.assertEqual(self.client.get(reverse("report_chat", args=[chat_id])).status_code, 404)
        self.assertEqual(self.send("x", chat=str(chat_id)).status_code, 404)
        self.assertEqual(self.client.post(reverse("report_chat_delete", args=[chat_id])).status_code, 404)

    def test_delete(self):
        self.client.login(username="chat_est", password=PW)
        chat_id = self.send("RHS 跨度幾多？").json()["chat"]
        self.client.post(reverse("report_chat_delete", args=[chat_id]))
        self.assertFalse(ReportChat.objects.filter(pk=chat_id).exists())

    def test_ai_text_is_escaped_in_chat(self):
        self.client.login(username="chat_est", password=PW)
        with no_vectors(), mock.patch("reports.answer.chat", return_value="<img src=x onerror=alert(1)> [1]"):
            data = self.client.post(reverse("report_chat_send"), {"message": "<b>hi</b>"}).json()
        self.assertNotIn("<img src=x", data["html"])
        self.assertNotIn("<b>hi</b>", data["html"])


@override_settings(FB_DEFAULT_LANGUAGE="zh-hant", FB_REPORTS_ENABLED=False, FB_CHAT_MODEL="qwen2.5:3b")
class ReportSwitchTests(ReportTestData, TestCase):
    """FB_REPORTS_ENABLED = 0：隱藏選單、AI 對話和「查看報告」連結，網址 404，數據保留。"""

    REPORTS_ENABLED = False

    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)
        cls.estimator = User.objects.create_user("sw_est", password=PW)
        cls.estimator.groups.add(Group.objects.get(name="估價員"))
        cls.manager = User.objects.create_user("sw_mgr", password=PW)
        cls.manager.groups.add(Group.objects.get(name="報告管理員"))

    def setUp(self):
        super().setUp()
        self.report = self.make_report()

    def test_pages_are_hidden(self):
        self.client.login(username="sw_mgr", password=PW)
        for url in [reverse("report_search"), reverse("report_upload"), reverse("report_chat_new"),
                    reverse("report_pdf", args=[self.report.pk])]:
            self.assertEqual(self.client.get(url).status_code, 404, url)
        self.assertEqual(self.client.post(reverse("report_answer"), {"q": "x"}).status_code, 404)
        self.assertEqual(self.client.post(reverse("report_chat_send"), {"message": "x"}).status_code, 404)

    def test_menu_and_calculator_link_are_hidden(self):
        from estimator.models import FireSystem
        FireSystem.objects.filter(brand="PROMAT", system_type=3, fire_rating_hours=2).update(
            report_no="R23D34-1A System 2")
        self.client.login(username="sw_est", password=PW)
        response = self.client.get(reverse("calculator"), {"brand": "PROMAT", "system_type": "3", "hours": "2"})
        self.assertNotContains(response, 'href="/reports/"')
        self.assertNotContains(response, "查看報告")

    def test_data_kept_and_can_switch_back(self):
        self.client.login(username="sw_est", password=PW)
        self.assertTrue(Report.objects.filter(pk=self.report.pk).exists())
        with self.settings(FB_REPORTS_ENABLED=True):
            response = self.client.get(reverse("report_search"))
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, 'href="/reports/"')
            pdf = self.client.get(reverse("report_pdf", args=[self.report.pk]))
            self.assertEqual(pdf.status_code, 200)

    def test_worker_pauses(self):
        out = io.StringIO()

        class Stop(Exception):
            pass

        with mock.patch("reports.management.commands.process_reports.time.sleep", side_effect=Stop), \
                mock.patch("reports.management.commands.process_reports.claim_next_report") as spy:
            with self.assertRaises(Stop):
                call_command("process_reports", "--loop", stdout=out)
        self.assertIn("暫停處理", out.getvalue())
        spy.assert_not_called()
        self.report.refresh_from_db()
        self.assertEqual(self.report.status, Report.PENDING)
