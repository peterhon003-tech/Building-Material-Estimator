"""其他頁面（例如計價頁）用：找出和某個「測試報告編號」相關的報告。"""
from .models import Report


def reports_for(report_text):
    """系統的「測試報告編號」（例如 "R23D34-1A System 2"）包含哪些報告的編號。"""
    text = (report_text or "").lower()
    if not text:
        return []
    rows = Report.objects.filter(active=True).exclude(report_no="").only("id", "title", "report_no")
    return [r for r in rows if r.report_no.lower() in text]
