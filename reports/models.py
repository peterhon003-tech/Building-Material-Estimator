import os

from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.db import models, transaction
from django.utils import timezone
from pgvector.django import VectorField

from estimator.i18n import tl

# 向量長度，由向量模型決定（bge-m3 = 1024）。
# 換用長度不同的模型時，要同時修改這個數字、建立新的 migration，並重新處理所有報告。
EMBED_DIM = 1024


class PrivateStorage(FileSystemStorage):
    """不公開的檔案存放處（settings.FB_PRIVATE_DIR）：檔案沒有網址，只可以經要登入的下載頁面取得。"""

    # 每次都讀取設定（不像 FileSystemStorage 只讀一次），測試可以改用臨時資料夾
    @property
    def base_location(self):
        return str(settings.FB_PRIVATE_DIR)

    @property
    def location(self):
        return os.path.abspath(self.base_location)

    def url(self, name):
        raise ValueError("報告檔案不公開，沒有直接網址；請經下載頁面（要登入）取得。")


_private_storage = PrivateStorage()


def private_storage():
    return _private_storage


class Report(models.Model):
    """一份測試報告（PDF）。上載後由 worker 在背景抽取文字、切段和計算向量。"""

    PENDING, PROCESSING, READY, FAILED = "pending", "processing", "ready", "failed"
    STATUS_CHOICES = [
        (PENDING, tl("等候處理")),
        (PROCESSING, tl("處理中")),
        (READY, tl("完成")),
        (FAILED, tl("失敗")),
    ]

    title = models.CharField(tl("標題"), max_length=200)
    report_no = models.CharField(tl("報告編號"), max_length=50, blank=True, db_index=True,
                                 help_text=tl("例如 R23D34-1A；系統的「測試報告編號」包含這個編號時，"
                                              "計價頁會顯示「查看報告」連結"))
    brand = models.CharField(tl("品牌"), max_length=50, blank=True, db_index=True)
    lab = models.CharField(tl("測試機構"), max_length=100, blank=True)
    issue_date = models.DateField(tl("發出日期"), null=True, blank=True)
    valid_until = models.DateField(tl("有效期至"), null=True, blank=True,
                                   help_text=tl("報告寫的覆核日期／有效期"))
    original_name = models.CharField(tl("原本檔案名稱"), max_length=255, blank=True)
    file = models.FileField(tl("PDF 檔案"), upload_to="reports/%Y/", storage=private_storage)
    # 檔案內容的指紋：同一個 PDF 再上載時，指紋相同就略過
    sha256 = models.CharField(tl("檔案指紋"), max_length=64, unique=True)
    pages = models.PositiveIntegerField(tl("頁數"), default=0)
    text_pages = models.PositiveIntegerField(tl("有文字的頁數"), default=0,
                                             help_text=tl("比頁數少很多，代表部分頁面是圖片，搜尋不到"))
    ocr_pages = models.PositiveIntegerField(tl("OCR 頁數"), default=0,
                                            help_text=tl("掃描頁面用 OCR（文字辨識）讀出的頁數；OCR 文字可能有錯字"))
    # 上載者自己填的欄位（自動估計永遠不會覆蓋）及系統由 PDF 內容自動估計的欄位
    manual_fields = models.JSONField(tl("自己填的欄位"), default=list, blank=True)
    auto_fields = models.JSONField(tl("自動估計的欄位"), default=list, blank=True)
    status = models.CharField(tl("狀態"), max_length=12, choices=STATUS_CHOICES, default=PENDING, db_index=True)
    error = models.TextField(tl("錯誤訊息"), blank=True)
    active = models.BooleanField(tl("顯示"), default=True, help_text=tl("取消勾選 = 搜尋時不會出現（資料保留）"))
    # 計算向量時用的模型；搜尋時要用同一個模型，否則結果無意義
    embed_model = models.CharField(tl("向量模型"), max_length=100, blank=True)
    # 整份報告的摘要（AI 對話「總結／比較」用），由 worker 在背景產生，附頁數 (p.N)
    summary = models.TextField(tl("報告摘要"), blank=True)
    summary_model = models.CharField(tl("摘要模型"), max_length=100, blank=True)
    summarized_at = models.DateTimeField(tl("摘要產生時間"), null=True, blank=True)
    summary_error = models.CharField(tl("摘要問題"), max_length=300, blank=True)
    summary_attempts = models.PositiveSmallIntegerField(tl("摘要失敗次數"), default=0)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                    null=True, blank=True, related_name="+",
                                    verbose_name=tl("上載者"))
    uploaded_at = models.DateTimeField(tl("上載時間"), auto_now_add=True)
    processed_at = models.DateTimeField(tl("處理完成時間"), null=True, blank=True)

    class Meta:
        ordering = ["-uploaded_at"]
        verbose_name = tl("測試報告")
        verbose_name_plural = tl("測試報告")

    def __str__(self):
        return f"{self.report_no} {self.title}".strip()

    @property
    def expired(self):
        return self.valid_until is not None and self.valid_until < timezone.localdate()

    AUTO_FILL_FIELDS = ["title", "report_no", "brand", "lab", "issue_date", "valid_until"]

    def is_auto(self, field):
        return field in (self.auto_fields or [])

    def label(self):
        """搜尋結果和連結顯示的名稱。"""
        if self.report_no and self.report_no not in self.title:
            return f"{self.report_no} · {self.title}"
        return self.title


class ReportChunk(models.Model):
    """報告中的一段文字，連同它的向量。搜尋結果以「哪份報告、第幾頁」註明出處。"""

    report = models.ForeignKey(Report, on_delete=models.CASCADE, related_name="chunks",
                               verbose_name=tl("測試報告"))
    page_no = models.PositiveIntegerField(tl("第幾頁"))
    chunk_no = models.PositiveSmallIntegerField(tl("第幾段"))
    text = models.TextField(tl("原文"))
    ocr = models.BooleanField(tl("OCR 文字"), default=False)
    # 未計算向量時為空，之後可以重新處理
    embedding = VectorField(tl("向量"), dimensions=EMBED_DIM, null=True, blank=True)

    class Meta:
        ordering = ["report", "page_no", "chunk_no"]
        verbose_name = tl("報告文字段")
        verbose_name_plural = tl("報告文字段")
        constraints = [
            models.UniqueConstraint(fields=["report", "page_no", "chunk_no"],
                                    name="reports_chunk_unique"),
        ]

    def __str__(self):
        return f"{self.report} p.{self.page_no} #{self.chunk_no}"


def _delete_report_file(sender, instance, **kwargs):
    """刪除報告記錄時，一併刪除 PDF 檔案。"""
    if instance.file:
        name, storage = instance.file.name, instance.file.storage
        # 等資料庫確實刪除後才刪檔案（萬一刪除失敗、資料回復，檔案仍在）
        transaction.on_commit(lambda: storage.delete(name))


models.signals.post_delete.connect(_delete_report_file, sender=Report,
                                   dispatch_uid="reports_delete_file")


class ReportQuestion(models.Model):
    """AI 回答的紀錄：問題、答案、用了哪些原文。用來檢查答案質素（第三階段評估）。"""

    created_at = models.DateTimeField(tl("時間"), auto_now_add=True, db_index=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                             related_name="+", verbose_name=tl("帳戶"))
    question = models.CharField(tl("問題"), max_length=200)
    filters = models.JSONField(tl("篩選"), default=dict, blank=True)
    answer = models.TextField(tl("答案"), blank=True)
    # [{"n": 1, "report": 3, "report_no": "R22F02-1A", "page": 6, "chunk": 57}, ...]
    sources = models.JSONField(tl("出處"), default=list, blank=True)
    cited = models.JSONField(tl("引用了的出處"), default=list, blank=True)
    not_found = models.BooleanField(tl("找不到"), default=False)
    warnings = models.TextField(tl("警告"), blank=True)
    error = models.TextField(tl("錯誤訊息"), blank=True)
    model = models.CharField(tl("模型"), max_length=100, blank=True)
    seconds = models.FloatField(tl("用了多少秒"), default=0)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = tl("AI 回答紀錄")
        verbose_name_plural = tl("AI 回答紀錄")

    def __str__(self):
        return self.question


class ReportChat(models.Model):
    """AI 對話（可以追問）。每個帳戶只看到自己的對話。"""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+",
                             verbose_name=tl("帳戶"))
    title = models.CharField(tl("標題"), max_length=200)
    created_at = models.DateTimeField(tl("建立時間"), auto_now_add=True)
    updated_at = models.DateTimeField(tl("最後更新"), auto_now=True, db_index=True)

    class Meta:
        ordering = ["-updated_at"]
        verbose_name = tl("AI 對話")
        verbose_name_plural = tl("AI 對話")

    def __str__(self):
        return self.title


class ReportChatMessage(models.Model):
    USER, ASSISTANT = "user", "assistant"
    ROLE_CHOICES = [(USER, tl("提問")), (ASSISTANT, tl("AI 回答"))]
    SEARCH, SUMMARY, NONE = "search", "summary", "none"

    chat = models.ForeignKey(ReportChat, on_delete=models.CASCADE, related_name="messages",
                             verbose_name=tl("AI 對話"))
    role = models.CharField(tl("角色"), max_length=10, choices=ROLE_CHOICES)
    content = models.TextField(tl("內容"))
    created_at = models.DateTimeField(tl("時間"), auto_now_add=True)
    # 以下只用於 AI 回答
    search_query = models.CharField(tl("搜尋字眼"), max_length=300, blank=True)
    mode = models.CharField(tl("方式"), max_length=10, blank=True)
    sources = models.JSONField(tl("出處"), default=list, blank=True)
    cited = models.JSONField(tl("引用了的出處"), default=list, blank=True)
    general = models.BooleanField(tl("用了一般知識"), default=False)
    not_found = models.BooleanField(tl("找不到"), default=False)
    warnings = models.TextField(tl("警告"), blank=True)
    error = models.TextField(tl("錯誤訊息"), blank=True)
    model = models.CharField(tl("模型"), max_length=100, blank=True)
    seconds = models.FloatField(tl("用了多少秒"), default=0)

    class Meta:
        ordering = ["created_at", "id"]
        verbose_name = tl("AI 對話訊息")
        verbose_name_plural = tl("AI 對話訊息")

    def __str__(self):
        return self.content[:60]
