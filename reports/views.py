import datetime
import re

from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.conf import settings

from estimator.i18n import tr

from .models import Report
from .search import search
from .uploads import save_report_file

VIEW_PERM = "reports.view_report"
ADD_PERM = "reports.add_report"
MAX_FILES = 20


def _visible_reports():
    return Report.objects.filter(active=True)


@login_required
@permission_required(VIEW_PERM, raise_exception=True)
def report_search(request):
    q = request.GET.get("q", "").strip()[:200]
    brand = request.GET.get("brand", "").strip()[:50]
    report_id = request.GET.get("report", "")
    report_id = int(report_id) if report_id.isdigit() else None
    include_expired = request.GET.get("expired") == "1"

    result = search(q, brand=brand, report_id=report_id, include_expired=include_expired) if q else None
    reports = _visible_reports().filter(status=Report.READY)
    brands = sorted({b for b in reports.values_list("brand", flat=True) if b})
    return render(request, "reports/search.html", {
        "q": q, "brand": brand, "report_id": report_id, "include_expired": include_expired,
        "result": result,
        "brands": brands,
        "reports": reports.order_by("brand", "report_no", "title"),
        "pending_count": _visible_reports().filter(status__in=[Report.PENDING, Report.PROCESSING]).count(),
        "can_upload": request.user.has_perm(ADD_PERM),
    })


@login_required
@permission_required(VIEW_PERM, raise_exception=True)
def report_pdf(request, pk):
    """在瀏覽器開啟 PDF（網址加 #page=N 可以直接跳到該頁）。要登入及有權限；隱藏了的報告只有管理員可以開啟。"""
    report = get_object_or_404(Report, pk=pk)
    if not report.active and not request.user.has_perm("reports.change_report"):
        raise Http404
    try:
        fh = report.file.open("rb")
    except FileNotFoundError:
        raise Http404
    name = re.sub(r'[\\/:*?"<>|\r\n]+', "_", report.report_no or report.title or f"report-{report.pk}")
    response = FileResponse(fh, content_type="application/pdf", as_attachment=False,
                            filename=f"{name[:100]}.pdf")
    # 報告不公開：不可以被瀏覽器或代理伺服器保存
    response["Cache-Control"] = "private, no-store"
    return response


def _parse_date(value):
    value = (value or "").strip()
    if not value:
        return None, ""
    try:
        return datetime.date.fromisoformat(value), ""
    except ValueError:
        return None, tr("有效期日期格式不正確（例如 2027-12-31）。")


@login_required
@permission_required(ADD_PERM, raise_exception=True)
def report_upload(request):
    errors = []
    if request.method == "POST":
        files = request.FILES.getlist("files")
        brand = request.POST.get("brand", "").strip()
        title = request.POST.get("title", "").strip()
        report_no = request.POST.get("report_no", "").strip()
        valid_until, date_error = _parse_date(request.POST.get("valid_until"))
        if date_error:
            errors.append(date_error)
        if not files:
            errors.append(tr("請選擇 PDF 檔案。"))
        elif len(files) > MAX_FILES:
            errors.append(tr("每次最多上載 {n} 個檔案。", n=MAX_FILES))
        if not errors:
            single = len(files) == 1
            added = skipped = 0
            for f in files:
                res = save_report_file(f, f.name, title=title if single else "",
                                       report_no=report_no if single else "", brand=brand,
                                       valid_until=valid_until, user=request.user)
                if res.report and res.created:
                    added += 1
                elif res.report:
                    skipped += 1
                    errors.append(tr("{name}：同一個檔案已經上載過（{report}），略過。",
                                     name=f.name, report=str(res.report)))
                else:
                    errors.append(f"{f.name}：{res.error}")
            if added:
                messages.success(request, tr("已上載 {n} 個檔案，系統正在背景處理，完成後就可以搜尋。", n=added))
            if not errors:
                return redirect("report_upload")

    recent = Report.objects.select_related("uploaded_by").order_by("-uploaded_at")[:30]
    busy = any(r.status in (Report.PENDING, Report.PROCESSING) for r in recent)
    return render(request, "reports/upload.html", {
        "errors": errors,
        "recent": recent,
        "busy": busy,
        "max_mb": settings.FB_REPORT_MAX_MB,
        "max_files": MAX_FILES,
        "form": request.POST if request.method == "POST" else {},
        "can_manage": request.user.has_perm("reports.change_report") and request.user.is_staff,
    })
