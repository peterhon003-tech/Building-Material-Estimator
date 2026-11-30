from django.urls import path

from . import views

urlpatterns = [
    path("", views.report_search, name="report_search"),
    path("upload/", views.report_upload, name="report_upload"),
    path("answer/", views.report_answer, name="report_answer"),
    path("<int:pk>/pdf/", views.report_pdf, name="report_pdf"),
]
