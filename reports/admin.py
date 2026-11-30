"""系統管理 → 測試報告：修改報告資料、隱藏／顯示、重新處理、刪除。

新增報告請用網站的「上載報告」頁（會檢查檔案和計算指紋）。
"""
from django.contrib import admin, messages
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.html import format_html

from estimator.i18n import tl, tr

from .models import Report, ReportQuestion


@admin.register(Report)
class ReportAdmin(admin.ModelAdmin):
    list_display = ["report_no", "title", "brand", "lab", "issue_date", "valid_until", "pages_display",
                    "status", "active", "uploaded_at", "uploaded_by", "open_pdf"]
    list_display_links = ["report_no", "title"]
    list_editable = ["active"]
    list_filter = ["status", "active", "brand", "lab"]
    search_fields = ["title", "report_no", "brand", "lab", "original_name"]
    fields = ["title", "report_no", "brand", "lab", "issue_date", "valid_until", "active", "open_pdf",
              "auto_display", "original_name", "status", "error", "pages", "text_pages", "ocr_pages",
              "embed_model", "sha256", "uploaded_by", "uploaded_at", "processed_at"]
    readonly_fields = ["open_pdf", "auto_display", "original_name", "status", "error", "pages", "text_pages",
                       "ocr_pages", "embed_model", "sha256", "uploaded_by", "uploaded_at", "processed_at"]
    actions = ["reprocess", "show_reports", "hide_reports"]

    @admin.display(description=tl("頁數（有文字／全部）"))
    def pages_display(self, obj):
        return f"{obj.text_pages}/{obj.pages}" if obj.pages else "—"

    @admin.display(description=tl("PDF"))
    def open_pdf(self, obj):
        if not obj or not obj.pk:
            return "—"
        return format_html('<a href="{}" target="_blank" rel="noopener">{}</a>',
                           reverse("report_pdf", args=[obj.pk]), tr("開啟 PDF"))

    @admin.display(description=tl("自動估計的欄位"))
    def auto_display(self, obj):
        if not obj or not obj.auto_fields:
            return "—"
        names = [str(Report._meta.get_field(f).verbose_name) for f in obj.auto_fields]
        return tr("{fields}（由 PDF 內容或檔案名稱估計，請核對；修改後就不會再自動更改）",
                  fields="、".join(names))

    def add_view(self, request, form_url="", extra_context=None):
        # 新增一律經上載頁（要檢查是否 PDF、計算指紋）
        return redirect("report_upload")

    def save_model(self, request, obj, form, change):
        # 管理員改過的欄位當作「自己填」：之後重新處理也不會被自動估計覆蓋
        edited = [f for f in form.changed_data if f in Report.AUTO_FILL_FIELDS]
        if edited:
            obj.manual_fields = sorted(set(obj.manual_fields or []) | set(edited))
            obj.auto_fields = sorted(set(obj.auto_fields or []) - set(edited))
        super().save_model(request, obj, form, change)
        # 標題用於計算向量；修改了標題就重新處理
        if change and "title" in form.changed_data and obj.status != Report.PENDING:
            Report.objects.filter(pk=obj.pk).update(status=Report.PENDING)
            messages.info(request, tr("標題已修改，報告會重新處理。"))

    @admin.action(description=tl("重新處理所選報告（例如換了向量模型）"))
    def reprocess(self, request, queryset):
        n = queryset.exclude(status=Report.PROCESSING).update(status=Report.PENDING, error="")
        self.message_user(request, tr("{n} 份報告會在背景重新處理。", n=n))

    @admin.action(description=tl("顯示所選報告"))
    def show_reports(self, request, queryset):
        n = queryset.update(active=True)
        self.message_user(request, tr("已顯示 {n} 份報告。", n=n))

    @admin.action(description=tl("隱藏所選報告（搜尋時不出現，資料保留）"))
    def hide_reports(self, request, queryset):
        n = queryset.update(active=False)
        self.message_user(request, tr("已隱藏 {n} 份報告。", n=n))


@admin.register(ReportQuestion)
class ReportQuestionAdmin(admin.ModelAdmin):
    """AI 回答紀錄：只可查看（用來檢查答案質素）。"""
    list_display = ["created_at", "user", "question", "short_answer", "not_found", "has_warning", "seconds", "model"]
    list_filter = ["not_found", "model"]
    search_fields = ["question", "answer"]
    date_hierarchy = "created_at"

    @admin.display(description=tl("答案"))
    def short_answer(self, obj):
        return (obj.error and f"[{tr('錯誤')}] {obj.error}" or obj.answer)[:120]

    @admin.display(description=tl("警告"), boolean=True)
    def has_warning(self, obj):
        return bool(obj.warnings or obj.error)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
