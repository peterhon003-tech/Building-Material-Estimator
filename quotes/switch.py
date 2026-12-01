"""報價功能的開關：系統管理 → 功能開關「報價」；伺服器總掣 .env 的 FB_QUOTES_ENABLED（0 = 強制停用）。

設為 0：隱藏選單和「另存為報價 / 轉為報價」按鈕，報價網址顯示 404；數據保留，改回 1 即恢復。
後台「系統管理 → 報價」仍然可以查看。
"""
from functools import wraps

from django.http import Http404


def enabled():
    from estimator.features import feature_on
    return feature_on("quotes")


def require_enabled(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not enabled():
            raise Http404()
        return view(request, *args, **kwargs)
    return wrapper
