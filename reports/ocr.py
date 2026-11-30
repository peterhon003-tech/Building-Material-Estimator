"""OCR（文字辨識）：掃描的 PDF 頁面沒有文字，先轉成圖片（pdftoppm），再用 Tesseract 讀出文字。

Docker image 已安裝 tesseract-ocr（英文 + 繁體中文）和 poppler-utils（見 Dockerfile）。
本機沒有安裝時自動略過（掃描頁面就搜尋不到）。每頁約 1–3 秒，由 worker 在背景執行。
"""
import logging
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from django.conf import settings

log = logging.getLogger(__name__)

CJK = "㐀-䶿一-鿿豈-﫿　-〿＀-￯"


class OCRError(Exception):
    pass


def ocr_available():
    return bool(settings.FB_OCR_ENABLED and shutil.which("tesseract") and shutil.which("pdftoppm"))


def clean_ocr_text(text):
    # Tesseract 在中文字之間加了空格：「消防 及 幕牆」→「消防及幕牆」
    text = re.sub(f"(?<=[{CJK}]) +(?=[{CJK}])", "", text)
    lines = []
    for line in text.splitlines():
        line = line.strip()
        # 圖則上的線條常被讀成雜字：少於 3 個字母／數字的行不要
        if len(re.findall(rf"[A-Za-z0-9{CJK}]", line)) >= 3:
            lines.append(line)
    return "\n".join(lines)


def ocr_page(pdf_path, page_no):
    """讀出 PDF 第 page_no 頁（由 1 開始）的文字。"""
    timeout = settings.FB_OCR_PAGE_TIMEOUT
    env = {**os.environ, "OMP_THREAD_LIMIT": "1"}     # 不要佔用所有 CPU，網站仍然要快
    with tempfile.TemporaryDirectory(prefix="fb-ocr-") as tmp:
        prefix = str(Path(tmp) / "page")
        try:
            subprocess.run(
                ["pdftoppm", "-f", str(page_no), "-l", str(page_no), "-r", str(settings.FB_OCR_DPI),
                 "-gray", "-png", str(pdf_path), prefix],
                check=True, capture_output=True, timeout=timeout, env=env)
            images = sorted(Path(tmp).glob("page*.png"))
            if not images:
                raise OCRError("pdftoppm 沒有產生圖片")
            result = subprocess.run(
                ["tesseract", str(images[0]), "stdout", "-l", settings.FB_OCR_LANG],
                check=True, capture_output=True, timeout=timeout, env=env)
        except subprocess.TimeoutExpired as e:
            raise OCRError(f"第 {page_no} 頁 OCR 超時") from e
        except subprocess.CalledProcessError as e:
            msg = (e.stderr or b"").decode("utf-8", "replace")[:200]
            raise OCRError(f"第 {page_no} 頁 OCR 失敗：{msg}") from e
    return clean_ocr_text(result.stdout.decode("utf-8", "replace"))
