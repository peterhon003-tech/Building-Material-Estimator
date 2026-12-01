"""在頂部選單顯示「測試報告」（功能開啟、而且帳戶有權限時）。移除這個 app 後選單自動消失。"""
from django.urls import NoReverseMatch, reverse

from .switch import enabled


def reports_nav(request):
    user = getattr(request, "user", None)
    if not enabled() or not user or not user.is_authenticated or not user.has_perm("reports.view_report"):
        return {}
    try:
        return {"fb_reports_url": reverse("report_search")}
    except NoReverseMatch:
        return {}
