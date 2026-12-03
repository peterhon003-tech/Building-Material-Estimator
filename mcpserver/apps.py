from django.apps import AppConfig

from estimator.i18n import tl


class McpServerConfig(AppConfig):
    """MCP 伺服器：讓 MCP 客戶端（例如 ollmcp + Ollama）使用計價和報告搜尋。只供讀取和計算。"""
    default_auto_field = "django.db.models.BigAutoField"
    name = "mcpserver"
    verbose_name = tl("MCP 伺服器")
