from django.urls import path

from . import views

urlpatterns = [
    path("", views.report_search, name="report_search"),
    path("upload/", views.report_upload, name="report_upload"),
    path("answer/", views.report_answer, name="report_answer"),
    path("chat/", views.report_chat, name="report_chat_new"),
    path("chat/<int:pk>/", views.report_chat, name="report_chat"),
    path("chat/send/", views.report_chat_send, name="report_chat_send"),
    path("chat/<int:pk>/delete/", views.report_chat_delete, name="report_chat_delete"),
    path("<int:pk>/pdf/", views.report_pdf, name="report_pdf"),
]
