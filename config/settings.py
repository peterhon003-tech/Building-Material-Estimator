import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def env_list(name, default=""):
    return [x.strip() for x in os.environ.get(name, default).split(",") if x.strip()]


SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "dev-only-insecure-key-change-me")
DEBUG = os.environ.get("DJANGO_DEBUG", "0") == "1"
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1")
CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS")

# HTTPS：網站在 Caddy 後面（docker-compose.yml 設定 FB_HTTPS=1）
FB_HTTPS = os.environ.get("FB_HTTPS", "0") == "1"
if FB_HTTPS:
    # Caddy 會告訴 Django 原本的連線是 https（網站本身不對外開放，只有 Caddy 連得到）
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    # 登入用的 cookie 只經加密連線傳送
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    # .env 裏寫 http:// 的網址，自動加上 https:// 版本
    CSRF_TRUSTED_ORIGINS += [o.replace("http://", "https://", 1) for o in CSRF_TRUSTED_ORIGINS
                             if o.startswith("http://")]
SESSION_COOKIE_HTTPONLY = True
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "estimator",
    "history",          # 自動計價紀錄（附加功能，可移除，見 README）
    "quotes",           # 報價（附加功能，可移除，見 README）
    "reports",          # 測試報告庫：上載 PDF、搜尋（見 README_reports.txt）
    "mcpserver",        # MCP 伺服器：給 MCP 客戶端（例如 ollmcp）使用（見 README_mcp.txt）
    "aieval",           # AI 評估：python manage.py evaluate_ai（見 README_eval.txt）
]

MIDDLEWARE = [
    "estimator.security_log.HostCheckMiddleware",    # 不容許的網址 → 安全事件紀錄
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "estimator.middleware.UserLanguageMiddleware",   # 按用戶帳戶設定的語言
    "django.contrib.messages.middleware.MessageMiddleware",
    "estimator.activity_log.ActivityLogMiddleware",   # 重要操作 → 使用紀錄
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "history.context_processors.history_nav",   # 計價紀錄選單（可移除）
                "quotes.context_processors.quotes_nav",     # 報價選單和「另存為報價」（可移除）
                "reports.context_processors.reports_nav",   # 測試報告選單（可移除）
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# 有 POSTGRES_DB 就用 PostgreSQL（Docker），否則用 SQLite（本機試用）
if os.environ.get("POSTGRES_DB"):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.environ["POSTGRES_DB"],
            "USER": os.environ.get("POSTGRES_USER", "postgres"),
            "PASSWORD": os.environ.get("POSTGRES_PASSWORD", ""),
            "HOST": os.environ.get("POSTGRES_HOST", "db"),
            "PORT": os.environ.get("POSTGRES_PORT", "5432"),
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }

# 登入：同一帳戶 15 分鐘內錯 5 次 → 鎖定 15 分鐘（estimator/login_guard.py）
AUTHENTICATION_BACKENDS = ["estimator.auth.LockoutModelBackend"]
FB_LOGIN_MAX_FAILURES = 5
FB_LOGIN_LOCK_MINUTES = 15
# CSRF 驗證失敗 → 先寫入安全事件紀錄，再顯示原本的 403 頁面
CSRF_FAILURE_VIEW = "estimator.security_log.csrf_failure"
# 使用紀錄保留多少天
FB_ACTIVITY_KEEP_DAYS = 365

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
]

LANGUAGE_CODE = "zh-hant"
# 介面語言：繁體中文（預設）、簡體中文、英文
LANGUAGES = [
    ("zh-hant", "繁體中文"),
    ("zh-hans", "简体中文"),
    ("en", "English"),
]
# 沒有設定預設語言的帳戶、以及登入頁，使用這個語言
FB_DEFAULT_LANGUAGE = "en"
TIME_ZONE = "Asia/Hong_Kong"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ---------- 功能開關 ----------
# 日常開關：系統管理 → 功能開關（即時生效）。
# 以下是「伺服器總掣」，寫在 .env：1 或不寫 = 容許；0 = 強制停用（功能開關頁也開不到）。
# 改 .env 後執行 docker compose up -d。停用只是隱藏選單和按鈕、網址顯示 404，數據全部保留。

# 自動計價紀錄：FB_CALC_HISTORY_ENABLED；FB_CALC_HISTORY_DAYS=保留日數
FB_CALC_HISTORY_ENABLED = os.environ.get("FB_CALC_HISTORY_ENABLED", "1") == "1"
FB_CALC_HISTORY_DAYS = int(os.environ.get("FB_CALC_HISTORY_DAYS", "180"))

# 報價（quotes app）：FB_QUOTES_ENABLED
FB_QUOTES_ENABLED = os.environ.get("FB_QUOTES_ENABLED", "1") == "1"

# 測試報告庫（reports app）
# 伺服器總掣：FB_REPORTS_ENABLED=0 = 強制停用整個測試報告功能（選單、AI 對話、查看報告連結），數據保留
FB_REPORTS_ENABLED = os.environ.get("FB_REPORTS_ENABLED", "1") == "1"
# 報告 PDF 存放處：不公開，只可經要登入的下載頁面取得（Docker 內是 private_data volume）
FB_PRIVATE_DIR = Path(os.environ.get("FB_PRIVATE_DIR", BASE_DIR / "private"))
# Ollama（在 Windows 用 NVIDIA 顯示卡運行）：計算向量
FB_OLLAMA_URL = os.environ.get("FB_OLLAMA_URL", "http://host.docker.internal:11434")
FB_EMBED_MODEL = os.environ.get("FB_EMBED_MODEL", "bge-m3")
FB_OLLAMA_TIMEOUT = int(os.environ.get("FB_OLLAMA_TIMEOUT", "120"))
# 搜尋時最多等 Ollama 多少秒（第一次要載入模型，約幾秒）；超過就只用關鍵字搜尋
FB_OLLAMA_QUERY_TIMEOUT = int(os.environ.get("FB_OLLAMA_QUERY_TIMEOUT", "25"))
# AI 回答（第二階段）：本地生成模型根據搜尋到的原文寫出答案，每句註明出處
FB_CHAT_MODEL = os.environ.get("FB_CHAT_MODEL", "qwen2.5:3b")    # 留空 = 不用 AI 回答
# AI 回答用另一部電腦的 Ollama（例如 http://192.168.0.67:11434）；留空 = 和向量用同一個（FB_OLLAMA_URL）
FB_CHAT_OLLAMA_URL = os.environ.get("FB_CHAT_OLLAMA_URL", "").strip()
FB_CHAT_TIMEOUT = int(os.environ.get("FB_CHAT_TIMEOUT", "40"))   # 秒；加上搜尋時間要比 gunicorn 的 60 秒短
FB_CHAT_NUM_CTX = int(os.environ.get("FB_CHAT_NUM_CTX", "4096"))  # 模型一次讀多少 token（問題 + 原文 + 答案）
FB_CHAT_MAX_TOKENS = int(os.environ.get("FB_CHAT_MAX_TOKENS", "700"))  # 答案最多多少 token（防止不停重複）
# 「會先思考」的模型（例如 qwen3.5、deepseek-r1）：0 = 關閉思考（較快，建議）；1 = 開啟；留空 = 用模型預設
FB_CHAT_THINK = os.environ.get("FB_CHAT_THINK", "").strip().lower()
FB_ANSWER_SOURCES = int(os.environ.get("FB_ANSWER_SOURCES", "6"))  # 給 AI 讀最相關的多少段原文
FB_ANSWER_AUTO = os.environ.get("FB_ANSWER_AUTO", "0") == "1"      # 1 = 搜尋後自動產生 AI 回答
# 整份報告的摘要（AI 對話「總結／比較」用），worker 在背景產生。0 = 不產生
FB_REPORT_SUMMARY = os.environ.get("FB_REPORT_SUMMARY", "1") == "1"
FB_SUMMARY_BATCH_CHARS = int(os.environ.get("FB_SUMMARY_BATCH_CHARS", "4000"))
# 過去多少秒內有人搜尋或用 AI，worker 就暫停寫摘要，讓顯示卡先處理用家的問題
FB_SUMMARY_IDLE_SECONDS = int(os.environ.get("FB_SUMMARY_IDLE_SECONDS", "120"))
FB_SUMMARY_MAX_ATTEMPTS = int(os.environ.get("FB_SUMMARY_MAX_ATTEMPTS", "3"))   # 失敗多少次就略過
FB_SUMMARY_TIMEOUT = int(os.environ.get("FB_SUMMARY_TIMEOUT", "180"))      # 背景工作，可以等久一點
# MCP 伺服器：是否可以提供價錢（預設不可以；只配合本地 AI 時才考慮開啟）
FB_MCP_ALLOW_PRICES = os.environ.get("FB_MCP_ALLOW_PRICES", "0") == "1"
# OCR（文字辨識）：掃描的頁面用 Tesseract 讀出文字。0 = 不做 OCR
FB_OCR_ENABLED = os.environ.get("FB_OCR_ENABLED", "1") == "1"
FB_OCR_LANG = os.environ.get("FB_OCR_LANG", "eng+chi_tra")     # 英文 + 繁體中文
FB_OCR_DPI = int(os.environ.get("FB_OCR_DPI", "200"))
FB_OCR_PAGE_TIMEOUT = int(os.environ.get("FB_OCR_PAGE_TIMEOUT", "120"))
# 每個 PDF 最大多少 MB
FB_REPORT_MAX_MB = int(os.environ.get("FB_REPORT_MAX_MB", "50"))
# worker 每隔多少秒檢查有沒有新上載的報告
FB_REPORT_POLL_SECONDS = int(os.environ.get("FB_REPORT_POLL_SECONDS", "5"))

# 關閉瀏覽器即登出：登入用的 session cookie 不設到期日，瀏覽器關閉後就會刪除
SESSION_EXPIRE_AT_BROWSER_CLOSE = True

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "calculator"
LOGOUT_REDIRECT_URL = "login"
