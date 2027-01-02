"""系統名稱：系統類型名稱可在系統管理修改（docs/briefs/system_type_names.md）。"""

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import translation

from .. import services
from ..models import FireSystem, SystemTypeName, pick_type_name


def _rename(system_type, zh="", en=""):
    SystemTypeName.objects.filter(system_type=system_type).update(name_zh=zh, name_en=en)


class TypeNameDisplayTests(TestCase):
    """驗收 2、3：改名後所有品牌和耐火時間一齊改；三種語言的顯示規則。"""

    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)

    # --- 驗收 2 ---
    def test_blank_names_use_default(self):
        system = services.find_system("PROMAT", 1, 2)
        for lang in ("zh-hant", "zh-hans", "en"):
            with translation.override(lang):
                self.assertIn("Enclosure for Ceiling", str(system))
                self.assertEqual(system.type_name(), "Enclosure for Ceiling")

    def test_rename_type_applies_to_all_brands_and_hours(self):
        _rename(1, zh="天花防火箱", en="Ceiling box")
        with translation.override("zh-hant"):
            for brand in ("PROMAT", "DURASTEEL"):
                for hours in (1, 2, 4):
                    system = services.find_system(brand, 1, hours)
                    self.assertIsNotNone(system, (brand, hours))
                    self.assertIn(" · 天花防火箱 · ", str(system))
                    self.assertNotIn("Enclosure for Ceiling", str(system))
            # 其他類型不變
            gas = services.find_system("PROMAT", 3, 2)
            self.assertIn("Enclosure for Gas Pipe", str(gas))
            self.assertEqual(SystemTypeName.name_for(3), "Enclosure for Gas Pipe")
        with translation.override("en"):
            self.assertIn(" · Ceiling box · ", str(services.find_system("DURASTEEL", 1, 4)))

    # --- 驗收 3 ---
    def test_traditional_uses_chinese_then_english(self):
        _rename(1, zh="天花防火箱", en="Ceiling box")
        self.assertEqual(SystemTypeName.name_for(1, "zh-hant"), "天花防火箱")
        _rename(1, zh="", en="Ceiling box")
        self.assertEqual(SystemTypeName.name_for(1, "zh-hant"), "Ceiling box")

    def test_simplified_converts_chinese(self):
        _rename(8, zh="風管系統", en="Duct system")
        self.assertEqual(SystemTypeName.name_for(8, "zh-hans"), "风管系统")
        with translation.override("zh-hans"):
            self.assertIn(" · 风管系统 · ", str(services.find_system("PROMAT", 8, 2)))
        _rename(8, zh="", en="Duct system")
        self.assertEqual(SystemTypeName.name_for(8, "zh-hans"), "Duct system")

    def test_english_uses_english_then_chinese(self):
        _rename(1, zh="天花防火箱", en="Ceiling box")
        self.assertEqual(SystemTypeName.name_for(1, "en"), "Ceiling box")
        _rename(1, zh="天花防火箱", en="")
        self.assertEqual(SystemTypeName.name_for(1, "en"), "天花防火箱")

    def test_pick_type_name_rules(self):
        self.assertEqual(pick_type_name("Default", "", "", "zh-hant"), "Default")
        self.assertEqual(pick_type_name("Default", "  ", "", "en"), "Default")     # 只有空格 = 留空
        self.assertEqual(pick_type_name("Default", "中文", "", "en"), "中文")
        self.assertEqual(pick_type_name("Default", "", "English", "zh-hant"), "English")
        self.assertEqual(pick_type_name("Default", "風管", "Duct", "zh-hans"), "风管")

    def test_choices_one_query_and_order(self):
        _rename(4, zh="輕隔牆", en="Light partition")
        with self.assertNumQueries(1):
            choices = SystemTypeName.choices("zh-hant")
        self.assertEqual([v for v, _ in choices], [v for v, _ in FireSystem.TYPE_CHOICES])
        self.assertEqual(dict(choices)[4], "輕隔牆")
        self.assertEqual(dict(choices)[2], "Partition Promat-H")

    def test_missing_row_falls_back_to_default(self):
        SystemTypeName.objects.filter(system_type=5).delete()
        self.assertEqual(SystemTypeName.name_for(5, "zh-hant"), "Ceiling Membrane System 1")
        self.assertEqual(dict(SystemTypeName.choices("en"))[5], "Ceiling Membrane System 1")


@override_settings(FB_DEFAULT_LANGUAGE="zh-hant")
class CalculatorPageTests(TestCase):
    """驗收 4：計價頁下拉選單用新名稱，次序跟 TYPE_CHOICES；Excel 檔案名稱保留英文預設名稱。"""

    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)
        cls.user = User.objects.create_user("stn_user", password="pw-12345-x")

    def test_dropdown_shows_new_names_in_type_choices_order(self):
        _rename(1, zh="天花防火箱", en="Ceiling box")
        _rename(8, zh="風管", en="")
        self.client.force_login(self.user)
        resp = self.client.get(reverse("calculator"))
        self.assertEqual(resp.status_code, 200)
        types = resp.context["types"]
        shown = set(FireSystem.objects.filter(active=True).values_list("system_type", flat=True))
        self.assertEqual([v for v, _ in types], [v for v, _ in FireSystem.TYPE_CHOICES if v in shown])
        self.assertEqual(dict(types)[1], "天花防火箱")
        self.assertEqual(dict(types)[8], "風管")
        self.assertEqual(dict(types)[3], "Enclosure for Gas Pipe")
        self.assertContains(resp, '<option value="1" data-label="天花防火箱">天花防火箱</option>', html=True)
        self.assertNotContains(resp, "Enclosure for Ceiling")

    def test_dropdown_english_interface(self):
        _rename(1, zh="天花防火箱", en="Ceiling box")
        self.client.force_login(self.user)
        with self.settings(FB_DEFAULT_LANGUAGE="en"):
            resp = self.client.get(reverse("calculator"))
        self.assertEqual(dict(resp.context["types"])[1], "Ceiling box")

    def test_excel_filename_keeps_english_default_name(self):
        """簡報第 2 節第 5 點：檔案名稱用英文預設名稱（避免中文檔名問題）。"""
        _rename(1, zh="天花防火箱", en="Ceiling box")
        self.client.force_login(self.user)
        resp = self.client.get(reverse("calculator_export"), {"brand": "PROMAT", "system_type": "1", "hours": "2"})
        self.assertEqual(resp.status_code, 200)
        disposition = resp["Content-Disposition"]
        self.assertIn("PROMAT-Enclosure-for-Ceiling-2hr", disposition)
        self.assertNotIn("Ceiling-box", disposition)
        self.assertNotIn("天花防火箱", disposition)


class AdminTests(TestCase):
    """驗收 5：系統管理「系統名稱」頁可列表修改並儲存；刪除被拒絕（403）；不可改類型編號。"""

    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)
        cls.admin = User.objects.create_superuser("stn_admin", password="pw-12345-x")

    def setUp(self):
        self.client.force_login(self.admin)

    def test_changelist_lists_all_types_with_default_name(self):
        resp = self.client.get(reverse("admin:estimator_systemtypename_changelist"))
        self.assertEqual(resp.status_code, 200)
        rows = list(resp.context["cl"].result_list)
        self.assertEqual([r.system_type for r in rows], [v for v, _ in FireSystem.TYPE_CHOICES])
        self.assertContains(resp, "Enclosure for Ceiling")              # 預設名稱欄
        self.assertContains(resp, 'name="form-0-name_zh"')            # 可直接修改

    def test_list_editable_save(self):
        rows = list(SystemTypeName.objects.all())
        data = {
            "form-TOTAL_FORMS": str(len(rows)), "form-INITIAL_FORMS": str(len(rows)),
            "form-MIN_NUM_FORMS": "0", "form-MAX_NUM_FORMS": "1000", "_save": "Save",
        }
        for i, row in enumerate(rows):
            data[f"form-{i}-id"] = str(row.pk)
            data[f"form-{i}-name_zh"] = "天花防火箱" if row.system_type == 1 else ""
            data[f"form-{i}-name_en"] = "Ceiling box" if row.system_type == 1 else ""
        resp = self.client.post(reverse("admin:estimator_systemtypename_changelist"), data)
        self.assertEqual(resp.status_code, 302)
        row = SystemTypeName.objects.get(system_type=1)
        self.assertEqual((row.name_zh, row.name_en), ("天花防火箱", "Ceiling box"))
        self.assertEqual(SystemTypeName.objects.get(system_type=3).name_zh, "")
        with translation.override("zh-hant"):
            self.assertIn("天花防火箱", str(services.find_system("PROMAT", 1, 2)))

    def test_change_form_type_number_read_only(self):
        row = SystemTypeName.objects.get(system_type=1)
        resp = self.client.post(reverse("admin:estimator_systemtypename_change", args=[row.pk]),
                                {"system_type": "3", "name_zh": "天花防火箱", "name_en": ""})
        self.assertEqual(resp.status_code, 302)
        row.refresh_from_db()
        self.assertEqual((row.system_type, row.name_zh), (1, "天花防火箱"))

    def test_delete_forbidden(self):
        row = SystemTypeName.objects.get(system_type=1)
        resp = self.client.post(reverse("admin:estimator_systemtypename_delete", args=[row.pk]), {"post": "yes"})
        self.assertEqual(resp.status_code, 403)
        self.assertTrue(SystemTypeName.objects.filter(pk=row.pk).exists())
        # 列表也沒有「刪除所選」動作
        resp = self.client.get(reverse("admin:estimator_systemtypename_changelist"))
        self.assertNotIn("delete_selected", resp.context["cl"].model_admin.get_actions(resp.wsgi_request))


class HelpTextTests(TestCase):
    """系統名稱欄的說明文字：有設定，並按介面語言顯示（英文有對照）。"""

    def test_help_texts_translated(self):
        from ..translations_en import EN
        name_zh = SystemTypeName._meta.get_field("name_zh")
        name_en = SystemTypeName._meta.get_field("name_en")
        with translation.override("zh-hant"):
            self.assertEqual(str(name_zh.help_text), "留空就用預設名稱")
            self.assertEqual(str(name_en.help_text), "英文介面使用；留空就用中文名稱")
        with translation.override("en"):
            self.assertEqual(str(name_zh.help_text), EN["留空就用預設名稱"])
            self.assertEqual(str(name_en.help_text), EN["英文介面使用；留空就用中文名稱"])
            self.assertTrue(str(name_zh.help_text).startswith("Leave blank"))


class SeedTests(TestCase):
    """驗收 6：seed_data 重覆執行，每個類型仍然只有一行；已改的名稱不覆蓋。"""

    def test_seed_twice_one_row_per_type(self):
        call_command("seed_data", verbosity=0)
        _rename(1, zh="天花防火箱", en="Ceiling box")
        SystemTypeName.objects.filter(system_type=8).delete()       # 模擬日後新增的類型未有行
        call_command("seed_data", verbosity=0)
        call_command("seed_data", verbosity=0)
        for value, _ in FireSystem.TYPE_CHOICES:
            self.assertEqual(SystemTypeName.objects.filter(system_type=value).count(), 1, value)
        self.assertEqual(SystemTypeName.objects.count(), len(FireSystem.TYPE_CHOICES))
        row = SystemTypeName.objects.get(system_type=1)
        self.assertEqual((row.name_zh, row.name_en), ("天花防火箱", "Ceiling box"))

    def test_migration_created_blank_rows(self):
        """migration 為現有 8 個類型各建立一行（名稱留空）。"""
        self.assertEqual(sorted(SystemTypeName.objects.values_list("system_type", flat=True)),
                         sorted(v for v, _ in FireSystem.TYPE_CHOICES))
        self.assertFalse(SystemTypeName.objects.exclude(name_zh="", name_en="").exists())
