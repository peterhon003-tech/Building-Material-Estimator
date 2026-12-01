"""功能開關：系統管理（FeatureSettings）+ 伺服器總掣（.env）。

一個功能要同時符合兩樣才開啟：
1. 伺服器容許：.env 沒有把它設為 0（例如 FB_QUOTES_ENABLED=0）；
2. 系統管理 → 功能開關 有勾選。
系統管理的修改即時生效（各程序最多 5 秒內更新），不用重新啟動。
"""
from django.conf import settings
from django.core.cache import cache
from django.db import DatabaseError

CACHE_KEY = "fb_feature_settings"
CACHE_SECONDS = 5

# 功能名稱 → (FeatureSettings 欄位, 伺服器設定名稱)
FEATURES = {
    "calc_history": ("calc_history_enabled", "FB_CALC_HISTORY_ENABLED"),
    "quotes": ("quotes_enabled", "FB_QUOTES_ENABLED"),
    "reports": ("reports_enabled", "FB_REPORTS_ENABLED"),
    "ai": ("ai_enabled", None),       # 伺服器層面由 FB_OLLAMA_URL / FB_CHAT_MODEL 決定（見 reports.answer）
}


def _flags():
    flags = cache.get(CACHE_KEY)
    if flags is None:
        from .models import FeatureSettings
        try:
            row = FeatureSettings.objects.filter(pk=1).first()
        except DatabaseError:            # 例如資料表未建立（migrate 之前）：當作全部開啟
            return {}
        flags = {field: getattr(row, field) for field, _ in FEATURES.values()} if row else {}
        cache.set(CACHE_KEY, flags, CACHE_SECONDS)
    return flags


def server_allows(name):
    setting = FEATURES[name][1]
    return True if setting is None else bool(getattr(settings, setting, True))


def admin_allows(name):
    return _flags().get(FEATURES[name][0], True)


def feature_on(name):
    return server_allows(name) and admin_allows(name)


def clear_cache():
    cache.delete(CACHE_KEY)
