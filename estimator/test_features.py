"""功能開關（系統管理 → 功能開關）＋ 伺服器總掣（.env）的測試。"""
from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from .features import admin_allows, clear_cache, feature_on, server_allows
from .models import ActivityLog, FeatureSettings

PW = "pw-12345-x"


@override_settings(FB_DEFAULT_LANGUAGE="zh-hant", FB_QUOTES_ENABLED=True, FB_CALC_HISTORY_ENABLED=True,
                   FB_REPORTS_ENABLED=True, FB_OLLAMA_URL="http://ollama.invalid:11434", FB_CHAT_MODEL="qwen2.5:3b",
                   FB_CHAT_OLLAMA_URL="", FB_CHAT_THINK="")
class FeatureSwitchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)
        cls.admin = User.objects.create_superuser("feat_admin", password=PW)
        cls.estimator = User.objects.create_user("feat_est", password=PW)
        cls.estimator.groups.add(Group.objects.get(name="估價員"))

    def setUp(self):
        clear_cache()
        self.addCleanup(clear_cache)        # 測試完畢資料會還原，快取也要清除

    def set_flags(self, **flags):
        obj, _ = FeatureSettings.objects.get_or_create(pk=1)
        for k, v in flags.items():
            setattr(obj, k, v)
        obj.save()

    def test_default_all_on(self):
        for name in ["calc_history", "quotes", "reports", "ai"]:
            self.assertTrue(feature_on(name), name)

    def test_admin_switch_hides_menu_immediately(self):
        self.client.login(username="feat_est", password=PW)
        page = self.client.get(reverse("calculator"))
        self.assertContains(page, 'href="/quotes/"')
        self.assertContains(page, 'href="/reports/"')
        self.set_flags(quotes_enabled=False, reports_enabled=False, calc_history_enabled=False)
        page = self.client.get(reverse("calculator"))
        self.assertNotContains(page, 'href="/quotes/"')
        self.assertNotContains(page, 'href="/reports/"')
        self.assertEqual(self.client.get(reverse("quote_list")).status_code, 404)
        self.assertEqual(self.client.get(reverse("report_search")).status_code, 404)
        self.set_flags(quotes_enabled=True)
        self.assertEqual(self.client.get(reverse("quote_list")).status_code, 200)

    def test_ai_switch(self):
        from reports.answer import enabled
        self.assertTrue(enabled())
        self.set_flags(ai_enabled=False)
        self.assertFalse(enabled())
        self.client.login(username="feat_est", password=PW)
        self.assertEqual(self.client.get(reverse("report_chat_new")).status_code, 404)
        self.assertEqual(self.client.get(reverse("report_search")).status_code, 200)    # 搜尋仍然可用

    def test_server_override_wins(self):
        self.set_flags(quotes_enabled=True)
        with self.settings(FB_QUOTES_ENABLED=False):
            self.assertFalse(server_allows("quotes"))
            self.assertTrue(admin_allows("quotes"))
            self.assertFalse(feature_on("quotes"))

    def test_admin_page(self):
        self.client.login(username="feat_admin", password=PW)
        response = self.client.get(reverse("admin:estimator_featuresettings_changelist"))
        self.assertRedirects(response, reverse("admin:estimator_featuresettings_change", args=[1]))
        url = reverse("admin:estimator_featuresettings_change", args=[1])
        page = self.client.get(url)
        self.assertContains(page, "伺服器容許全部功能")
        response = self.client.post(url, {"calc_history_enabled": "on", "reports_enabled": "on", "ai_enabled": "on"})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(feature_on("quotes"))               # 即時生效
        self.assertTrue(ActivityLog.objects.filter(action="admin_change").exists())    # 有紀錄

    def test_admin_page_shows_server_blocks(self):
        self.client.login(username="feat_admin", password=PW)
        url = reverse("admin:estimator_featuresettings_change", args=[FeatureSettings.objects.get_or_create(pk=1)[0].pk])
        with self.settings(FB_QUOTES_ENABLED=False, FB_CHAT_MODEL=""):
            page = self.client.get(url)
            self.assertContains(page, "FB_QUOTES_ENABLED=0")
            self.assertContains(page, "伺服器未設定 AI")
            self.assertNotContains(page, 'name="quotes_enabled"')     # 不能勾選
            self.assertNotContains(page, 'name="ai_enabled"')
            self.assertContains(page, 'name="reports_enabled"')
            self.assertContains(page, "✗ 停用（伺服器）")
            # 儲存時被封鎖的欄位不受影響
            self.client.post(url, {"calc_history_enabled": "on", "reports_enabled": "on"})
        self.assertTrue(admin_allows("quotes"))

    def test_only_one_row(self):
        FeatureSettings(quotes_enabled=False).save()
        FeatureSettings(quotes_enabled=True).save()
        self.assertEqual(FeatureSettings.objects.count(), 1)
        self.client.login(username="feat_admin", password=PW)
        self.assertEqual(self.client.get(reverse("admin:estimator_featuresettings_add")).status_code, 403)
