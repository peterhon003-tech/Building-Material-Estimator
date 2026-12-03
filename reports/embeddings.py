"""向量計算：經 HTTP 呼叫 Ollama。

Ollama 在 Windows 運行（用 NVIDIA 顯示卡），Django 在 Docker 容器內：
- 測試版（Docker Desktop）：FB_OLLAMA_URL = http://host.docker.internal:11434
- 正式版（WSL）：另行設定，見 README

只用 Python 內置的 urllib，不用另外安裝套件。模型只在 Ollama 載入一份，
所以 Django 有多少個 worker 都不會多佔記憶體。
"""
import json
import urllib.error
import urllib.request

from django.conf import settings

from .models import EMBED_DIM


class EmbeddingError(Exception):
    """連接不到 Ollama、模型未下載、或回傳的向量不正確。訊息會直接顯示給管理員。"""


OllamaError = EmbeddingError     # AI 回答（answer.py）也用同一種錯誤


def _base_url():
    return settings.FB_OLLAMA_URL.rstrip("/")


def chat_url():
    """AI 回答（生成模型）用的 Ollama：FB_CHAT_OLLAMA_URL；沒有設定就和向量用同一個（FB_OLLAMA_URL）。"""
    return (getattr(settings, "FB_CHAT_OLLAMA_URL", "") or settings.FB_OLLAMA_URL or "").rstrip("/")


def _request(path, payload=None, timeout=None, base=None):
    base = (base or settings.FB_OLLAMA_URL or "").rstrip("/")
    if not base:
        raise EmbeddingError("未設定 Ollama（FB_OLLAMA_URL 是空的），只可以用關鍵字搜尋。")
    url = base + path
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="GET" if data is None else "POST",
                                 headers={"Content-Type": "application/json"})
    wait = timeout or settings.FB_OLLAMA_TIMEOUT
    try:
        with urllib.request.urlopen(req, timeout=wait) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")[:300]
        raise EmbeddingError(f"Ollama 回覆錯誤 {e.code}：{body}") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        if isinstance(e, TimeoutError) or "timed out" in str(e):
            raise EmbeddingError(f"Ollama 回覆太慢（超過 {wait} 秒），可能正在處理其他工作（{url}）") from e
        raise EmbeddingError(f"連接不到 Ollama（{url}）：{e}") from e
    except ValueError as e:
        raise EmbeddingError(f"Ollama 的回覆不是 JSON：{e}") from e


def ollama_request(path, payload=None, timeout=None, base=None):
    """給其他模組（例如 AI 回答）呼叫 Ollama 用。base = 另一個 Ollama 的網址（預設 FB_OLLAMA_URL）。"""
    return _request(path, payload, timeout, base)


def installed_models(base=None):
    """Ollama 已下載的模型名稱，例如 ["bge-m3:latest", "qwen2.5:3b"]。"""
    return [m.get("name", "") for m in _request("/api/tags", timeout=10, base=base).get("models", [])]


def ollama_version():
    """Ollama 的版本，例如 "0.15.2"。用來確認連得上。"""
    return _request("/api/version", timeout=10).get("version", "")


def embed(texts, batch_size=16, timeout=None):
    """把多段文字變成向量（每段 EMBED_DIM 個數字）。一次送 batch_size 段，比逐段送快。"""
    texts = list(texts)
    vectors = []
    for start in range(0, len(texts), batch_size):
        batch = texts[start:start + batch_size]
        data = _request("/api/embed", {"model": settings.FB_EMBED_MODEL, "input": batch}, timeout=timeout)
        got = data.get("embeddings") or []
        if len(got) != len(batch):
            raise EmbeddingError(f"送出 {len(batch)} 段，Ollama 只回傳 {len(got)} 個向量。")
        for v in got:
            if len(v) != EMBED_DIM:
                raise EmbeddingError(
                    f"向量長度是 {len(v)}，資料庫設定為 {EMBED_DIM}。"
                    f"請確認 FB_EMBED_MODEL（現在是 {settings.FB_EMBED_MODEL}）是否正確。")
        vectors.extend(got)
    return vectors


def embed_query(text):
    """把一個問題變成向量（搜尋用）。用較短的等候時間：連不到 Ollama 時，搜尋頁很快改用關鍵字搜尋。"""
    return embed([text], timeout=settings.FB_OLLAMA_QUERY_TIMEOUT)[0]
