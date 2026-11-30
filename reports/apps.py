from django.apps import AppConfig

from estimator.i18n import tl


class ReportsConfig(AppConfig):
    """測試報告庫（RAG）：把測試報告逐段存入資料庫，用向量搜尋找出相關頁面。

    - 向量由 Ollama 計算（settings.FB_OLLAMA_URL、FB_EMBED_MODEL，預設 bge-m3）
    - 向量存於 PostgreSQL 的 pgvector 擴充功能
    - PDF 存於不公開的資料夾（settings.FB_PRIVATE_DIR），沒有任何網址可以直接打開
    """
    default_auto_field = "django.db.models.BigAutoField"
    name = "reports"
    verbose_name = tl("測試報告庫")
