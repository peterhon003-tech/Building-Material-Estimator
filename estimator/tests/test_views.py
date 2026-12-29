"""計價頁、匯出、語言、登入時段、系統類型。"""


from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.conf import settings
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import translation

from .. import calc, services
from .. import price_import as importer
from ..models import FireSystem, ImportBatch, Material, MaterialLog, MaterialPrice


PLAIN_STATIC = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}


@override_settings(FB_DEFAULT_LANGUAGE="zh-hant")   # 這組測試檢查中文文字
class SeedAndViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)
        cls.viewer = User.objects.create_user("viewer", password="pw-12345-x")
        cls.manager = User.objects.create_user("manager", password="pw-12345-x")
        cls.manager.groups.add(Group.objects.get(name="價錢管理員"))

    def test_seed_is_idempotent(self):
        call_command("seed_data", verbosity=0)
        # Promat Ceiling + Gas Pipe 各 1 / 2 / 4 小時、Ceiling Membrane System 1–3，
        # 加 Durasteel Ceiling + Gas Pipe 各 1 / 2 / 4 小時、PROMATECT-H 風管 2 / 4 小時、
        # Durasteel 風管 1 / 2 / 4 小時（所需材料由 seed_data 建立）
        self.assertEqual(FireSystem.objects.count(), 20)
        self.assertEqual(MaterialPrice.objects.filter(material__code="PTH-09").count(), 1)

    def test_two_hour_result(self):
        system = services.find_system("PROMAT", 1, 2)
        r = services.calculate(system)
        costs = {l.item_no: l.cost for l in r.lines}
        self.assertEqual(costs[1], Decimal("129.33"))   # 板
        self.assertEqual(costs[2], Decimal("21.41"))    # 槽鐵 1.0815 × 1.1 × 18
        self.assertEqual(costs[3], Decimal("13.72"))    # 連牆角鐵 0.8605 × 1.1 × 14.50
        self.assertIsNone(costs[4])                     # 連板角鐵：待定
        self.assertEqual(costs[5], Decimal("32.08"))    # 岩棉 1.1 ÷ 0.72 × 21
        self.assertEqual(r.total, Decimal("196.54"))
        self.assertEqual(len(r.pending_lines), 4)

    def test_four_hour_two_layers_rockwool(self):
        r = services.calculate(services.find_system("PROMAT", 1, 4))
        rw = next(l for l in r.lines if l.item_no == 5)
        self.assertEqual(rw.cost, Decimal("91.67"))     # 2 × 1.1 ÷ 0.72 × 30

    def test_calculator_page_with_price_permission(self):
        estimator = User.objects.create_user("est", password="pw-12345-x")
        estimator.groups.add(Group.objects.get(name="估價員"))
        self.client.force_login(estimator)
        resp = self.client.get(reverse("calculator"), {"brand": "PROMAT", "system_type": "1", "hours": "2"})
        self.assertContains(resp, "R23J17-1A")
        self.assertContains(resp, "196.54")
        self.assertContains(resp, "單價 (HK$)")
        self.assertContains(resp, "原料價錢")                       # 選單有價錢頁
        self.assertEqual(self.client.get(reverse("price_list")).status_code, 200)

    def test_material_only_user_sees_no_prices(self):
        """沒有價錢權限：只見材料和用量，網頁內完全沒有價錢資料。"""
        self.client.force_login(self.viewer)
        resp = self.client.get(reverse("calculator"), {"brand": "PROMAT", "system_type": "1", "hours": "2"})
        self.assertContains(resp, "R23J17-1A")
        self.assertContains(resp, "0.3695")                         # 板每 m² 用量
        self.assertNotContains(resp, "單價 (HK$)")
        self.assertNotContains(resp, "129.33")
        self.assertNotContains(resp, "350.00")
        self.assertNotContains(resp, "196.54")
        self.assertNotContains(resp, "WinTech")
        self.assertNotContains(resp, "原料價錢")
        self.assertEqual(self.client.get(reverse("price_list")).status_code, 403)
        m = Material.objects.get(code="PTH-09")
        self.assertEqual(self.client.get(reverse("price_history", args=[m.pk])).status_code, 403)

    def test_calculate_without_prices_reads_no_price(self):
        r = services.calculate(services.find_system("PROMAT", 1, 2), include_prices=False)
        self.assertTrue(all(l.unit_price is None and l.cost is None for l in r.lines))
        self.assertEqual(next(l for l in r.lines if l.item_no == 1).qty, Decimal("0.3695"))

    def test_not_available(self):
        self.client.force_login(self.viewer)
        resp = self.client.get(reverse("calculator"), {"brand": "DURASTEEL", "system_type": "4", "hours": "2"})
        self.assertContains(resp, "此組合尚未提供")

    def test_login_required(self):
        resp = self.client.get(reverse("calculator"))
        self.assertEqual(resp.status_code, 302)

    def test_viewer_cannot_update_price(self):
        self.client.force_login(self.viewer)
        m = Material.objects.get(code="PTH-09")
        resp = self.client.get(reverse("price_add", args=[m.pk]))
        self.assertEqual(resp.status_code, 403)

    def test_manager_updates_price_and_keeps_history(self):
        self.client.force_login(self.manager)
        m = Material.objects.get(code="PTH-09")
        resp = self.client.post(reverse("price_add", args=[m.pk]), {
            "unit_price": "400.00", "supplier": "WinTech Century",
            "effective_date": date.today().isoformat(), "note": "",
        })
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(m.prices.count(), 2)
        self.assertEqual(m.current_price().unit_price, Decimal("400.00"))
        self.assertEqual(m.current_price().updated_by, "manager")

    def test_future_price_not_used_yet(self):
        m = Material.objects.get(code="PTH-09")
        MaterialPrice.objects.create(material=m, unit_price=Decimal("999"),
                                     effective_date=date.today() + timedelta(days=30))
        self.assertEqual(m.current_price().unit_price, Decimal("350.00"))


@override_settings(FB_DEFAULT_LANGUAGE="zh-hant")   # 這組測試檢查中文文字
class ExportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)
        cls.user = User.objects.create_user("exp", password="pw-12345-x")

    def _export_values(self):
        from io import BytesIO
        from openpyxl import load_workbook
        resp = self.client.get(reverse("calculator_export"),
                               {"brand": "PROMAT", "system_type": "1", "hours": "2"})
        self.assertEqual(resp.status_code, 200)
        ws = load_workbook(BytesIO(resp.content)).active
        return [c for row in ws.iter_rows(values_only=True) for c in row if c is not None]

    def test_export_without_price_permission(self):
        self.client.force_login(self.user)
        values = self._export_values()
        self.assertIn("R23J17-1A", values)
        self.assertIn(0.3695, values)
        self.assertNotIn(129.33, values)
        self.assertNotIn("單價 (HK$)", values)

    def test_export_xlsx(self):
        from io import BytesIO
        from openpyxl import load_workbook
        self.user.groups.add(Group.objects.get(name="估價員"))
        self.client.force_login(self.user)
        resp = self.client.get(reverse("calculator_export"),
                               {"brand": "PROMAT", "system_type": "1", "hours": "2"})
        self.assertEqual(resp.status_code, 200)
        self.assertIn("attachment", resp["Content-Disposition"])
        ws = load_workbook(BytesIO(resp.content)).active
        values = [c for row in ws.iter_rows(values_only=True) for c in row if c is not None]
        self.assertIn("R23J17-1A", values)
        self.assertIn(129.33, values)

    def test_export_invalid_redirects(self):
        self.client.force_login(self.user)
        resp = self.client.get(reverse("calculator_export"), {"brand": "DURASTEEL", "system_type": "4", "hours": "2"})
        self.assertEqual(resp.status_code, 302)


@override_settings(FB_DEFAULT_LANGUAGE="zh-hant")   # 這組測試檢查中文文字
class ViewModeTests(TestCase):
    """有價錢權限的用戶可以選「只看材料」；沒有權限的用戶不能用參數取得價錢。"""

    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)
        cls.estimator = User.objects.create_user("vm_est", password="pw-12345-x")
        cls.estimator.groups.add(Group.objects.get(name="估價員"))
        cls.plain = User.objects.create_user("vm_plain", password="pw-12345-x")
        cls.params = {"brand": "PROMAT", "system_type": "1", "hours": "2"}

    def _xlsx_values(self, params):
        from io import BytesIO
        from openpyxl import load_workbook
        resp = self.client.get(reverse("calculator_export"), params)
        self.assertEqual(resp.status_code, 200)
        ws = load_workbook(BytesIO(resp.content)).active
        return [c for row in ws.iter_rows(values_only=True) for c in row if c is not None], resp

    def test_estimator_default_shows_prices_and_option(self):
        self.client.force_login(self.estimator)
        resp = self.client.get(reverse("calculator"), self.params)
        self.assertContains(resp, 'name="view" value="material"')
        self.assertContains(resp, "196.54")
        self.assertContains(resp, "匯出 Excel（包括價錢）")

    def test_estimator_material_only_view(self):
        self.client.force_login(self.estimator)
        resp = self.client.get(reverse("calculator"), {**self.params, "view": "material"})
        self.assertContains(resp, "0.3695")
        self.assertNotContains(resp, "129.33")
        self.assertNotContains(resp, "單價 (HK$)")
        self.assertContains(resp, "匯出 Excel（只有材料）")

    def test_estimator_export_follows_choice(self):
        self.client.force_login(self.estimator)
        values, resp = self._xlsx_values({**self.params, "view": "material"})
        self.assertNotIn(129.33, values)
        self.assertIn("material", resp["Content-Disposition"])
        values, resp = self._xlsx_values({**self.params, "view": "price"})
        self.assertIn(129.33, values)
        self.assertIn("price", resp["Content-Disposition"])

    def test_plain_user_cannot_force_prices(self):
        self.client.force_login(self.plain)
        resp = self.client.get(reverse("calculator"), {**self.params, "view": "price"})
        self.assertNotContains(resp, "129.33")
        self.assertNotContains(resp, 'type="radio"')      # 沒有「包括價錢 / 只看材料」選項
        values, _ = self._xlsx_values({**self.params, "view": "price"})
        self.assertNotIn(129.33, values)


@override_settings(FB_DEFAULT_LANGUAGE="zh-hant")
class SystemTypeTests(TestCase):
    """Enclosure for Ceiling / Enclosure for Gas Pipe / Partition。"""

    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)

    def _costs(self, system_type, hours=2):
        r = services.calculate(services.find_system("PROMAT", system_type, hours))
        return {l.item_no: l for l in r.lines}, r

    def test_type_choices_order(self):
        self.assertEqual([v for v, _ in FireSystem.TYPE_CHOICES], [1, 3, 4, 2, 5, 6, 7, 8])
        self.assertEqual(dict(FireSystem.TYPE_CHOICES)[1], "Enclosure for Ceiling")

    def test_ceiling_steel_quantities(self):
        lines, _ = self._costs(1)
        self.assertEqual(lines[2].qty, Decimal("1.1897"))         # 槽鐵 1.0815 × 1.1
        self.assertEqual(lines[3].qty, Decimal("0.9466"))         # 連牆角鐵 0.8605 × 1.1
        self.assertIsNone(lines[4].qty)                           # 連板角鐵：待定

    def test_gas_pipe_steel_quantities_and_costs(self):
        lines, r = self._costs(3)
        self.assertEqual((lines[2].qty, lines[2].cost), (Decimal("0.7370"), Decimal("13.27")))   # 0.67 × 1.1 × 18
        self.assertEqual((lines[3].qty, lines[3].cost), (Decimal("0.0550"), Decimal("0.80")))    # 0.05 × 1.1 × 14.50
        self.assertEqual((lines[4].qty, lines[4].cost), (Decimal("1.4960"), Decimal("16.46")))   # 1.36 × 1.1 × 11
        self.assertEqual(lines[1].cost, Decimal("129.33"))         # 板和岩棉與 Ceiling 相同
        self.assertEqual(lines[5].cost, Decimal("32.08"))
        self.assertEqual(r.total, Decimal("191.94"))

    def test_gas_pipe_all_hours(self):
        for hours in (1, 2, 4):
            lines, _ = self._costs(3, hours)
            self.assertEqual(lines[2].qty, Decimal("0.7370"))
            self.assertEqual(lines[4].qty, Decimal("1.4960"))

    def test_calculator_dropdown_and_gas_pipe_page(self):
        user = User.objects.create_user("st_est", password="pw-12345-x")
        user.groups.add(Group.objects.get(name="估價員"))
        self.client.force_login(user)
        resp = self.client.get(reverse("calculator"), {"brand": "PROMAT", "system_type": "3", "hours": "2"})
        self.assertContains(resp, '<option value="3" data-label="Enclosure for Gas Pipe" selected>'
                                  'Enclosure for Gas Pipe</option>', html=True)
        self.assertEqual(resp.context["result"].system.system_type, 3)
        self.assertEqual(resp.context["availability"]["PROMAT"]["3"], [1, 2, 4])

    def test_migration_updates_old_enclosure_but_keeps_manual_changes(self):
        import importlib
        from django.apps import apps
        migration = importlib.import_module("estimator.migrations.0004_ceiling_gas_pipe")
        two = services.find_system("PROMAT", 1, 2)
        four = services.find_system("PROMAT", 1, 4)
        # 還原為舊的 Enclosure 設定
        for s in (two, four):
            s.components.filter(item_no=2).update(method="SPACING", spacing_m=Decimal("0.610"),
                                                  fixed_qty_per_sqm=None, note="@610mm c/c")
            s.components.filter(item_no=3).update(fixed_qty_per_sqm=None, note="每 m² 數量待定")
        four.components.filter(item_no=3).update(fixed_qty_per_sqm=Decimal("0.5"))   # 管理員改過
        migration.update_ceiling(apps, None)
        ch = two.components.get(item_no=2)
        self.assertEqual((ch.method, ch.spacing_m, ch.fixed_qty_per_sqm, ch.wastage_pct),
                         ("FIXED", None, Decimal("1.0815"), Decimal("10")))
        self.assertEqual(two.components.get(item_no=3).fixed_qty_per_sqm, Decimal("0.8605"))
        self.assertEqual(four.components.get(item_no=3).fixed_qty_per_sqm, Decimal("0.5"))   # 沒有覆蓋
        self.assertTrue(ch.note_en.startswith("Ceiling: 1.0815"))


@override_settings(STORAGES=PLAIN_STATIC)
class LanguageTests(TestCase):
    """每次登入用帳戶的預設語言；右上角切換只維持到登出；未設定 = 英文。"""

    @classmethod
    def setUpTestData(cls):
        from ..models import UserProfile
        call_command("seed_data", verbosity=0)
        cls.pw = "pw-12345-x"
        cls.user = User.objects.create_user("lang_user", password=cls.pw)       # 沒有設定 → 英文
        cls.user.groups.add(Group.objects.get(name="估價員"))
        cls.zh_user = User.objects.create_user("lang_zh", password=cls.pw)
        cls.zh_user.groups.add(Group.objects.get(name="估價員"))
        UserProfile.objects.create(user=cls.zh_user, language="zh-hant")       # 預設繁體
        cls.params = {"brand": "PROMAT", "system_type": "1", "hours": "2", "area": "100"}

    def _set(self, lang):
        return self.client.post(reverse("set_language"), {"language": lang, "next": "/"})

    def _calc(self):
        return self.client.get(reverse("calculator"), self.params)

    def test_no_profile_defaults_to_english(self):
        self.client.login(username="lang_user", password=self.pw)
        resp = self._calc()
        self.assertContains(resp, ">Calculate</button>")
        self.assertContains(resp, "G.I. channel")
        self.assertContains(resp, "Unit price (HK$)")
        self.assertContains(resp, "sheet")

    def test_profile_default_used_at_login(self):
        self.client.login(username="lang_zh", password=self.pw)
        resp = self._calc()
        self.assertContains(resp, ">計算</button>")
        self.assertContains(resp, "G.I. 槽鐵")

    def test_switch_lasts_until_logout_only(self):
        from ..models import UserProfile
        self.client.login(username="lang_zh", password=self.pw)
        self._set("en")
        self.assertContains(self._calc(), ">Calculate</button>")         # 這次登入有效
        self.assertEqual(UserProfile.objects.get(user=self.zh_user).language, "zh-hant")  # 預設不變
        self.client.logout()
        self.client.login(username="lang_zh", password=self.pw)
        self.assertContains(self._calc(), ">計算</button>")              # 重新登入回到預設

    def test_login_page_choice_does_not_override_account_default(self):
        self._set("zh-hant")                                             # 登入前在登入頁選繁體
        resp = self.client.get(reverse("login"))
        self.assertContains(resp, ">登入</button>")
        self.client.login(username="lang_user", password=self.pw)       # 帳戶未設定 → 英文
        self.assertContains(self._calc(), ">Calculate</button>")

    def test_login_page_defaults_to_english(self):
        resp = self.client.get(reverse("login"))
        self.assertContains(resp, ">Log in</button>")

    def test_other_user_not_affected(self):
        self.client.login(username="lang_user", password=self.pw)
        self._set("zh-hant")
        self.client.logout()
        self.client.login(username="lang_zh", password=self.pw)
        self.assertContains(self._calc(), ">計算</button>")

    def test_simplified_auto_conversion(self):
        try:
            import opencc  # noqa: F401
        except ImportError:
            self.skipTest("opencc 未安裝")
        self.client.login(username="lang_user", password=self.pw)
        self._set("zh-hans")
        resp = self._calc()
        self.assertContains(resp, ">计算</button>")
        self.assertContains(resp, "G.I. 槽铁")

    def test_invalid_language_ignored(self):
        self.client.login(username="lang_zh", password=self.pw)
        self._set("fr")
        self.assertContains(self._calc(), ">計算</button>")

    def test_unsafe_next_redirects_home(self):
        self.client.login(username="lang_user", password=self.pw)
        resp = self.client.post(reverse("set_language"), {"language": "en", "next": "https://evil.example/"})
        self.assertEqual(resp["Location"], "/")

    def test_excel_export_follows_current_language(self):
        from io import BytesIO
        from openpyxl import load_workbook
        self.client.login(username="lang_zh", password=self.pw)
        self._set("en")
        resp = self.client.get(reverse("calculator_export"), self.params)
        ws = load_workbook(BytesIO(resp.content)).active
        values = [c for row in ws.iter_rows(values_only=True) for c in row if c is not None]
        self.assertIn("Unit price (HK$)", values)
        self.assertIn("Order qty", values)
        self.assertIn("G.I. channel 50×50×50×0.8mm × 8 ft", values)
        self.assertIn(12933.35, values)

    def test_english_template_can_be_imported_in_chinese(self):
        from io import BytesIO
        from openpyxl import load_workbook
        from django.core.files.uploadedfile import SimpleUploadedFile
        manager = User.objects.create_user("lang_mgr", password=self.pw)
        manager.groups.add(Group.objects.get(name="價錢管理員"))
        self.client.login(username="lang_mgr", password=self.pw)          # 未設定 → 英文
        wb = load_workbook(BytesIO(self.client.get(reverse("price_import_template")).content))
        ws = wb.active
        C = importer.COL
        self.assertEqual(ws.cell(1, C["新單價"]).value, "New price")
        self.assertEqual(ws.cell(1, C["中文名稱"]).value, "Chinese name")
        codes = {ws.cell(r, C["編號"]).value: r for r in range(2, ws.max_row + 1)}
        self.assertEqual(ws.cell(codes["PTH-09"], C["中文計價單位"]).value, "張")
        self.assertEqual(ws.cell(codes["PTH-09"], C["英文計價單位"]).value, "sheet")
        self.assertEqual(ws.cell(1, C["英文計價單位"]).value, "English pricing unit")
        ws.cell(codes["PTH-09"], C["新單價"]).value = 380
        out = BytesIO()
        wb.save(out)
        self._set("zh-hant")                                               # 換繁體才上載
        resp = self.client.post(reverse("price_import"), {
            "file": SimpleUploadedFile("p.xlsx", out.getvalue()),
            "default_date": date.today().isoformat(),
        })
        self.assertContains(resp, "可更新 1 項")
        result = resp.context["result"]
        self.assertEqual((result.errors, result.changes), ([], []))         # 英文單位（pc 等）當作沒有改動

    def test_admin_switcher_and_default_language_field(self):
        admin_user = User.objects.create_superuser("lang_admin", password=self.pw)
        self.client.login(username="lang_admin", password=self.pw)
        resp = self.client.get(reverse("admin:estimator_material_changelist"))
        self.assertContains(resp, 'name="language"')
        self.assertContains(resp, "English name")
        resp = self.client.get(reverse("admin:auth_user_change", args=[self.zh_user.pk]))
        self.assertContains(resp, "Default language")

    def test_existing_users_migration_sets_english(self):
        from importlib import import_module
        from django.apps import apps as global_apps
        from ..models import UserProfile
        mig = import_module("estimator.migrations.0003_default_language")
        mig.set_existing_users_to_english(global_apps, None)
        self.assertEqual(UserProfile.objects.get(user=self.zh_user).language, "en")
        self.assertEqual(UserProfile.objects.get(user=self.user).language, "en")


class SessionTests(TestCase):
    """關閉瀏覽器即登出：登入後的 session cookie 沒有到期日（瀏覽器關閉就刪除）。"""

    def test_session_cookie_is_browser_session_only(self):
        User.objects.create_user("sess_user", password="pw-12345-x")
        resp = self.client.post(reverse("login"), {"username": "sess_user", "password": "pw-12345-x"})
        self.assertEqual(resp.status_code, 302)                     # 登入成功
        cookie = resp.cookies[settings.SESSION_COOKIE_NAME]
        self.assertEqual(cookie["max-age"], "")
        self.assertEqual(cookie["expires"], "")


@override_settings(STORAGES=PLAIN_STATIC, FB_DEFAULT_LANGUAGE="zh-hant")
class AdminCancelButtonTests(TestCase):
    """後台新增頁有「取消」、編輯頁有「返回列表」，都返回列表頁；唯讀頁不加。"""

    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)
        cls.admin = User.objects.create_superuser("cb_admin", password="pw-12345-x")

    def setUp(self):
        self.client.force_login(self.admin)

    def test_add_page_has_cancel(self):
        resp = self.client.get(reverse("admin:auth_user_add"))
        self.assertContains(resp, f'href="{reverse("admin:auth_user_changelist")}" class="closelink" data-fb-cancel>取消</a>')

    def test_change_page_has_back_to_list(self):
        m = Material.objects.get(code="PTH-09")
        resp = self.client.get(reverse("admin:estimator_material_change", args=[m.pk]))
        self.assertContains(resp, 'class="closelink" data-fb-cancel>返回列表</a>')
        self.assertContains(resp, "有未儲存的修改")              # 離開確認的程式碼

    def test_read_only_page_has_no_extra_button(self):
        p = MaterialPrice.objects.first()
        resp = self.client.get(reverse("admin:estimator_materialprice_change", args=[p.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, "data-fb-cancel")

    def test_price_form_cancel_has_confirm_marker(self):
        m = Material.objects.get(code="PTH-09")
        resp = self.client.get(reverse("price_add", args=[m.pk]))
        self.assertContains(resp, 'data-fb-cancel>取消</a>')
