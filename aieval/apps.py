from django.apps import AppConfig

from estimator.i18n import tl


class AiEvalConfig(AppConfig):
    """AI 評估：用一批「問題 + 標準答案」量度報告 AI 和 MCP 工具呼叫答得準不準。"""
    default_auto_field = "django.db.models.BigAutoField"
    name = "aieval"
    verbose_name = tl("AI 評估")
