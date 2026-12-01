import datetime
import re

from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.http import FileResponse, Http404, JsonResponse
from django.template.loader import render_to_string
from django.views.decorators.http import require_POST
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.conf import settings

from estimator.i18n import tr

from . import answer as ai
from . import chat as chat_logic
from .models import Report, ReportChat, ReportQuestion
from .search import search
from .switch import require_enabled
from .uploads import save_report_file

VIEW_PERM = "reports.view_report"
ADD_PERM = "reports.add_report"
MAX_FILES = 20


def _visible_reports():
    return Report.objects.filter(active=True)


def _search_params(data):
    q = data.get("q", "").strip()[:200]
    brand = data.get("brand", "").strip()[:50]
    report_id = data.get("report", "")
    report_id = int(report_id) if report_id.isdigit() else None
    include_expired = data.get("expired") == "1"
    return q, brand, report_id, include_expired


@login_required
@permission_required(VIEW_PERM, raise_exception=True)
@require_enabled
def report_search(request):
    q, brand, report_id, include_expired = _search_params(request.GET)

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
        "answer_enabled": ai.enabled(),
        "answer_auto": settings.FB_ANSWER_AUTO,
        "chat_model": settings.FB_CHAT_MODEL,
    })


@require_POST
@login_required
@permission_required(VIEW_PERM, raise_exception=True)
@require_enabled
def report_answer(request):
    """AI 回答：由搜尋頁用 JavaScript 呼叫，回傳答案的 HTML 片段。"""
    if not ai.enabled():
        return JsonResponse({"html": "", "error": tr("未設定 AI 回答。")}, status=404)
    q, brand, report_id, include_expired = _search_params(request.POST)
    if not q:
        return JsonResponse({"html": "", "error": tr("請輸入問題。")}, status=400)
    result = search(q, brand=brand, report_id=report_id, include_expired=include_expired)
    answer = ai.answer_question(q, result.hits)
    ReportQuestion.objects.create(
        user=request.user, question=q,
        filters={"brand": brand, "report": report_id, "expired": include_expired},
        answer=answer.text,
        sources=[s.as_json() for s in answer.sources],
        cited=answer.cited, not_found=answer.not_found,
        warnings="\n".join(answer.warnings), error=answer.error,
        model=answer.model, seconds=answer.seconds,
    )
    html = render_to_string("reports/_answer.html", {"answer": answer, "search_warning": result.warning, "q": q},
                            request=request)
    return JsonResponse({"html": html})


@login_required
@permission_required(VIEW_PERM, raise_exception=True)
@require_enabled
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
@require_enabled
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


# ---------- AI 對話 ----------

def _chat_filters(data):
    _, brand, report_id, include_expired = _search_params(data)
    return {"brand": brand, "report": report_id, "expired": include_expired}


def _message_context(message):
    return {"m": message, "html": chat_logic.message_html(message) if message.role == "assistant" else None,
            "warnings": [w for w in message.warnings.splitlines() if w]}


@login_required
@permission_required(VIEW_PERM, raise_exception=True)
@require_enabled
def report_chat(request, pk=None):
    if not ai.enabled():
        raise Http404
    chats = ReportChat.objects.filter(user=request.user)[:30]
    current = get_object_or_404(ReportChat, pk=pk, user=request.user) if pk else None
    messages_ = [_message_context(m) for m in current.messages.all()] if current else []
    reports = _visible_reports().filter(status=Report.READY)
    return render(request, "reports/chat.html", {
        "chats": chats, "current": current, "chat_messages": messages_,
        "prefill": request.GET.get("q", "")[:200],
        "brands": sorted({b for b in reports.values_list("brand", flat=True) if b}),
        "reports": reports.order_by("brand", "report_no", "title"),
        "chat_model": settings.FB_CHAT_MODEL,
    })


@require_POST
@login_required
@permission_required(VIEW_PERM, raise_exception=True)
@require_enabled
def report_chat_send(request):
    """送出一個問題，回傳問題和 AI 回答的 HTML。"""
    if not ai.enabled():
        return JsonResponse({"error": tr("未設定 AI 回答。")}, status=404)
    question = request.POST.get("message", "").strip()[:500]
    if not question:
        return JsonResponse({"error": tr("請輸入問題。")}, status=400)
    chat_id = request.POST.get("chat", "")
    if chat_id.isdigit():
        current = get_object_or_404(ReportChat, pk=int(chat_id), user=request.user)
        created = False
    else:
        current = chat_logic.new_chat(request.user, question)
        created = True
    reply = chat_logic.run_turn(current, question, _chat_filters(request.POST),
                                allow_general=request.POST.get("general") == "1")
    user_msg = current.messages.filter(role="user").order_by("-id").first()
    html = "".join(render_to_string("reports/_chat_message.html", _message_context(m), request=request)
                   for m in (user_msg, reply))
    return JsonResponse({"chat": current.pk, "url": reverse("report_chat", args=[current.pk]),
                         "title": current.title, "created": created, "html": html})


@require_POST
@login_required
@permission_required(VIEW_PERM, raise_exception=True)
@require_enabled
def report_chat_delete(request, pk):
    get_object_or_404(ReportChat, pk=pk, user=request.user).delete()
    return redirect("report_chat_new")
