"""測試報告功能的開關：.env 的 FB_REPORTS_ENABLED（預設 1 = 開啟）。

設為 0：隱藏選單「測試報告」、AI 對話、計價頁的「查看報告」連結，報告網址顯示 404；
worker 暫停處理（不佔用顯示卡）。數據全部保留，改回 1 即恢復。
後台「系統管理 → Test reports」仍然可以查看。
"""
from functools import wraps

from django.conf import settings
from django.http import Http404


def enabled():
    return getattr(settings, "FB_REPORTS_ENABLED", True)


def require_enabled(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not enabled():
            raise Http404()
        return view(request, *args, **kwargs)
    return wrapper
