from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.conf import settings
from django.test import TestCase, override_settings
from django.urls import reverse

from . import calc, services
from . import price_import as importer
from .models import FireSystem, ImportBatch, Material, MaterialLog, MaterialPrice


class CalcTests(TestCase):
    def test_area_board(self):
        # Promatect-H 9mm：1 層，損耗 10%，每張 2.9768 m²
        q = calc.qty_per_sqm(calc.AREA, "2.9768", layers=1, wastage_pct=10)
        self.assertEqual(calc.line_cost(q, "350"), Decimal("129.33"))

    def test_spacing_channel(self):
        # 槽鐵 @610，每支 2.44 m，$18
        q = calc.qty_per_sqm(calc.SPACING, "2.44", spacing_m="0.61", wastage_pct=10)
        self.assertEqual(calc.round_qty(q), Decimal("0.7390"))
        self.assertEqual(calc.line_cost(q, "18"), Decimal("13.30"))

    def test_fixed_pending(self):
        self.assertIsNone(calc.qty_per_sqm(calc.FIXED, "1", fixed_qty=None))
        self.assertIsNone(calc.line_cost(None, "10"))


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
        # 加 Durasteel Ceiling + Gas Pipe 各 1 / 2 / 4 小時（所需材料由 seed_data 建立）
        self.assertEqual(FireSystem.objects.count(), 15)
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
class AdminAndImportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)
        cls.viewer = User.objects.create_user("viewer2", password="pw-12345-x")
        cls.manager = User.objects.create_user("manager2", password="pw-12345-x")
        cls.manager.groups.add(Group.objects.get(name="價錢管理員"))
        cls.admin = User.objects.create_superuser("boss", password="pw-12345-x")

    # --- 1. 後台價錢唯讀 ---
    def test_admin_price_is_read_only(self):
        from django.contrib import admin as dj_admin
        from django.test import RequestFactory
        ma = dj_admin.site._registry[MaterialPrice]
        req = RequestFactory().get("/")
        req.user = self.admin
        self.assertFalse(ma.has_add_permission(req))
        self.assertFalse(ma.has_change_permission(req))
        self.assertFalse(ma.has_delete_permission(req))
        self.assertTrue(ma.has_view_permission(req))

    def test_admin_price_delete_blocked(self):
        self.client.force_login(self.admin)
        p = MaterialPrice.objects.first()
        resp = self.client.post(reverse("admin:estimator_materialprice_delete", args=[p.pk]), {"post": "yes"})
        self.assertEqual(resp.status_code, 403)
        self.assertTrue(MaterialPrice.objects.filter(pk=p.pk).exists())

    # --- 2. 新增材料 ---
    def test_manager_adds_material_with_price(self):
        self.client.force_login(self.manager)
        resp = self.client.post(reverse("material_add"), {
            "code": "pth-30", "name": "Promatect-H", "spec": "30mm", "category": "BOARD",
            "unit": "張", "coverage": "2.9768", "unit_price": "1100", "supplier": "WinTech",
            "effective_date": date.today().isoformat(),
        })
        self.assertEqual(resp.status_code, 302)
        m = Material.objects.get(code="PTH-30")
        self.assertEqual(m.current_price().unit_price, Decimal("1100.00"))
        self.assertEqual(m.current_price().updated_by, "manager2")

    def test_material_without_price(self):
        self.client.force_login(self.manager)
        self.client.post(reverse("material_add"), {
            "code": "X-1", "name": "Test", "category": "SEALANT", "unit": "支", "coverage": "1",
            "effective_date": date.today().isoformat(),
        })
        self.assertFalse(Material.objects.get(code="X-1").prices.exists())

    def test_duplicate_code_rejected(self):
        self.client.force_login(self.manager)
        resp = self.client.post(reverse("material_add"), {
            "code": "PTH-09", "name": "dup", "category": "BOARD", "unit": "張", "coverage": "2.9768",
        })
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(Material.objects.filter(code="PTH-09").count(), 1)

    def test_viewer_cannot_add_material(self):
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(reverse("material_add")).status_code, 403)

    # --- 4. Excel 批量更新 ---
    def _sheet(self, user=None):
        from io import BytesIO
        from openpyxl import load_workbook
        self.client.force_login(user or self.manager)
        resp = self.client.get(reverse("price_import_template"))
        self.assertEqual(resp.status_code, 200)
        wb = load_workbook(BytesIO(resp.content))
        return wb, wb.active

    def _rows(self, ws):
        C = importer.COL
        return {ws.cell(r, C["編號"]).value: r for r in range(2, ws.max_row + 1) if ws.cell(r, C["編號"]).value}

    def _upload(self, wb, default_date=None, **extra):
        from io import BytesIO
        from django.core.files.uploadedfile import SimpleUploadedFile
        out = BytesIO()
        wb.save(out)
        return self.client.post(reverse("price_import"), {
            "file": SimpleUploadedFile("prices.xlsx", out.getvalue()),
            "default_date": default_date or date.today().isoformat(), **extra})

    def _xlsx(self, edits):
        """edits：{編號: 新單價}，傳回可上載的檔案。"""
        from io import BytesIO
        from django.core.files.uploadedfile import SimpleUploadedFile
        wb, ws = self._sheet()
        rows = self._rows(ws)
        for code, price in edits.items():
            ws.cell(rows[code], importer.COL["新單價"]).value = price
        out = BytesIO()
        wb.save(out)
        return SimpleUploadedFile("prices.xlsx", out.getvalue())

    def _set_row(self, ws, row, **values):
        """values 的 key 用欄名，例如 中文名稱="..."。"""
        for header, value in values.items():
            ws.cell(row, importer.COL[header]).value = value

    def _blank_row(self, ws):
        C = importer.COL
        return next(r for r in range(2, ws.max_row + 2) if not ws.cell(r, C["編號"]).value)

    def test_import_preview_then_confirm(self):
        f = self._xlsx({"PTH-09": 380, "FX-M4-SCREW": 0.35, "AG-50x50x1.0": "abc"})
        resp = self.client.post(reverse("price_import"), {
            "file": f, "default_supplier": "WinTech", "default_date": date.today().isoformat(),
        })
        self.assertContains(resp, "可更新 2 項")
        self.assertContains(resp, "不是數字")
        self.assertEqual(Material.objects.get(code="PTH-09").prices.count(), 1)  # 未確認前不儲存

        resp = self.client.post(reverse("price_import_confirm"))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(Material.objects.get(code="PTH-09").current_price().unit_price, Decimal("380.00"))
        self.assertEqual(Material.objects.get(code="FX-M4-SCREW").current_price().unit_price, Decimal("0.35"))
        self.assertEqual(Material.objects.get(code="PTH-09").prices.count(), 2)  # 舊價保留

    def test_confirm_twice_does_not_duplicate(self):
        f = self._xlsx({"PTH-09": 380})
        self.client.post(reverse("price_import"), {"file": f, "default_date": date.today().isoformat()})
        self.client.post(reverse("price_import_confirm"))
        self.client.post(reverse("price_import_confirm"))
        self.assertEqual(Material.objects.get(code="PTH-09").prices.count(), 2)

    def test_viewer_cannot_import(self):
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(reverse("price_import")).status_code, 403)
        self.assertEqual(self.client.get(reverse("price_import_template")).status_code, 403)

    def test_template_columns_and_current_values(self):
        C = importer.COL
        wb, ws = self._sheet()
        self.assertEqual([c.value for c in ws[1]], importer.HEADERS)
        rows = self._rows(ws)
        r = rows["PTH-09"]
        m = Material.objects.get(code="PTH-09")
        self.assertEqual(ws.cell(r, C["中文名稱"]).value, m.name)
        self.assertEqual(ws.cell(r, C["類別"]).value, "板")
        self.assertEqual(ws.cell(r, C["中文計價單位"]).value, "張")
        self.assertEqual(ws.cell(r, C["英文計價單位"]).value, "sheet")
        self.assertAlmostEqual(ws.cell(r, C["每單位涵蓋量"]).value, 2.9768)
        current = ws.cell(r, C["現時生效日期"])
        self.assertEqual(current.value.date(), m.current_price().effective_date)
        self.assertEqual(current.number_format, "yyyy-mm-dd")
        self.assertIsNone(ws.cell(r, C["生效日期"]).value)                     # 要填的生效日期：留空
        self.assertIsNone(ws.cell(rows["FX-M4-SCREW"], C["現時生效日期"]).value)  # 未有價錢
        self.assertEqual(ws.cell(r, C["現時供應商"]).value, m.current_price().supplier)
        self.assertIsNone(ws.cell(r, C["供應商"]).value)                       # 要填的供應商：留空

    def test_unchanged_template_has_nothing_to_update(self):
        wb, ws = self._sheet()
        resp = self._upload(wb)
        self.assertFalse(resp.context["result"].has_updates)
        self.assertEqual(resp.context["result"].errors, [])

    def test_blank_supplier_keeps_current_supplier(self):
        wb, ws = self._sheet()
        rows = self._rows(ws)
        self._set_row(ws, rows["PTH-09"], 新單價=380)                           # 留空：沿用 WinTech Century
        self._set_row(ws, rows["PTH-12"], 新單價=480, 供應商="新供應商")         # 有填：用填寫的
        self._set_row(ws, rows["FX-M4-SCREW"], 新單價=0.4)                       # 未有現時供應商：用預設
        result = self._upload(wb, default_supplier="預設供應商").context["result"]
        suppliers = {r.code: r.supplier for r in result.valid}
        self.assertEqual(suppliers, {"PTH-09": Material.objects.get(code="PTH-09").current_price().supplier,
                                     "PTH-12": "新供應商", "FX-M4-SCREW": "預設供應商"})

    def test_preview_warns_when_date_not_later_than_current(self):
        f = self._xlsx({"PTH-09": 380})
        resp = self.client.post(reverse("price_import"), {"file": f, "default_date": "2020-01-01"})
        self.assertContains(resp, "可更新 1 項")
        self.assertEqual(resp.context["result"].warning_count, 1)
        self.assertIn("2020-01-01", resp.context["result"].valid[0].warning)
        f = self._xlsx({"PTH-09": 380})
        resp = self.client.post(reverse("price_import"), {"file": f, "default_date": date.today().isoformat()})
        self.assertEqual(resp.context["result"].warning_count, 0)
        self.client.post(reverse("price_import_confirm"))               # 有提示也可以儲存
        self.assertEqual(Material.objects.get(code="PTH-09").current_price().unit_price, Decimal("380.00"))

    def test_price_manager_can_change_materials(self):
        self.assertTrue(self.manager.has_perm("estimator.change_material"))
        self.assertTrue(self.manager.has_perm("estimator.add_material"))

    def test_add_new_material_with_price(self):
        wb, ws = self._sheet()
        r = self._blank_row(ws)
        self._set_row(ws, r, 動作="新增", 編號="pth-30", 中文名稱="Promatect-H", 中文規格="30mm",
                      英文名稱="Promatect-H", 類別="板", 中文計價單位="張", 每單位涵蓋量=2.9768, 新單價=1100)
        resp = self._upload(wb)
        result = resp.context["result"]
        self.assertEqual([n.code for n in result.new], ["PTH-30"])
        self.assertEqual([p.code for p in result.valid], ["PTH-30"])
        self.assertFalse(Material.objects.filter(code="PTH-30").exists())     # 未確認前不儲存
        self.client.post(reverse("price_import_confirm"))
        m = Material.objects.get(code="PTH-30")
        self.assertEqual((m.name, m.spec, m.category, m.unit, m.coverage, m.active),
                         ("Promatect-H", "30mm", "BOARD", "張", Decimal("2.9768"), True))
        self.assertEqual(m.current_price().unit_price, Decimal("1100.00"))

    def test_add_errors(self):
        wb, ws = self._sheet()
        r = self._blank_row(ws)
        self._set_row(ws, r, 動作="新增", 編號="PTH-09", 中文名稱="x", 類別="板", 中文計價單位="張", 每單位涵蓋量=1)
        self._set_row(ws, r + 1, 編號="NEW-1", 新單價=10)                       # 沒有填「新增」
        self._set_row(ws, r + 2, 動作="新增", 編號="NEW-2", 中文名稱="y", 類別="水泥", 中文計價單位="包", 每單位涵蓋量=1)
        self._set_row(ws, r + 3, 動作="新增", 編號="NEW-3", 類別="板", 中文計價單位="張", 每單位涵蓋量=1)   # 沒有名稱
        result = self._upload(wb).context["result"]
        self.assertEqual(result.new, [])
        self.assertEqual([row for row, _ in result.errors], [r, r + 1, r + 2, r + 3])
        self.assertIn("已存在", result.errors[0][1])
        self.assertIn("新材料「NEW-1」", result.errors[1][1])                 # 找不到的編號當作新材料，但缺資料

    def test_unknown_code_is_added_without_action(self):
        wb, ws = self._sheet()
        r = self._blank_row(ws)
        self._set_row(ws, r, 編號="rw-r140-50", 中文名稱="TANDA R140 岩棉", 中文規格="50mm 140kg/m³",
                      類別="岩棉", 中文計價單位="件", 英文計價單位="pc", 每單位涵蓋量=0.72, 新單價=45)
        self._set_row(ws, r + 1, 動作="更新", 編號="PTH-O9", 中文名稱="Promatect-H", 類別="板",
                      中文計價單位="張", 每單位涵蓋量=2.9768)                        # 可能打錯（O 和 0）
        result = self._upload(wb).context["result"]
        self.assertEqual(result.errors, [])
        self.assertEqual([n.code for n in result.new], ["RW-R140-50", "PTH-O9"])
        self.assertEqual(result.new[0].warning, "")
        self.assertIn("PTH-09", result.new[1].warning)                       # 和現有編號相似：提示
        self.assertEqual([p.code for p in result.valid], ["RW-R140-50"])
        self.client.post(reverse("price_import_confirm"))
        m = Material.objects.get(code="RW-R140-50")
        self.assertEqual((m.category, m.unit, m.unit_en, m.coverage), ("ROCKWOOL", "件", "pc", Decimal("0.7200")))
        self.assertEqual(m.current_price().unit_price, Decimal("45.00"))
        self.assertTrue(Material.objects.filter(code="PTH-O9").exists())    # 提示但仍可儲存

    def test_change_material_details(self):
        wb, ws = self._sheet()
        r = self._rows(ws)["AG-50x50x1.0"]
        self._set_row(ws, r, 動作="更新", 中文名稱="鍍鋅角鐵", 英文規格="50x50x1.0mm", 每單位涵蓋量=3)
        result = self._upload(wb).context["result"]
        self.assertEqual(len(result.changes), 1)
        change = result.changes[0]
        self.assertTrue(change.coverage_changed)
        self.assertEqual(set(change.values), {"name", "spec_en", "coverage"})
        self.client.post(reverse("price_import_confirm"))
        m = Material.objects.get(code="AG-50x50x1.0")
        self.assertEqual((m.name, m.spec_en, m.coverage), ("鍍鋅角鐵", "50x50x1.0mm", Decimal("3.0000")))
        self.assertEqual(m.prices.count(), 1)                                 # 價錢沒有改動

    def test_blank_required_details_mean_no_change_and_units(self):
        wb, ws = self._sheet()
        rows = self._rows(ws)
        self._set_row(ws, rows["AG-50x50x1.0"], 每單位涵蓋量=None, 類別=None, 中文名稱=None)   # 留空 = 不改動
        self._set_row(ws, rows["PTH-09"], 英文計價單位="pc")                                  # 只改英文單位
        r = self._blank_row(ws)
        self._set_row(ws, r, 動作="新增", 編號="DURA-12.0", 中文名稱="Durasteel Panel", 類別="板",
                      中文計價單位="張", 英文計價單位="pc", 每單位涵蓋量=None)               # 新材料必須填涵蓋量
        self._set_row(ws, r + 1, 動作="新增", 編號="DURA-9.5", 中文名稱="Durasteel Panel", 類別="板",
                      中文計價單位="張", 英文計價單位="panel", 每單位涵蓋量=2.88)
        result = self._upload(wb).context["result"]
        self.assertEqual([(row, "每單位涵蓋量" in msg) for row, msg in result.errors], [(r, True)])
        self.assertEqual([(c.code, c.values) for c in result.changes], [("PTH-09", {"unit_en": "pc"})])
        self.client.post(reverse("price_import_confirm"))
        pth = Material.objects.get(code="PTH-09")
        self.assertEqual((pth.unit, pth.unit_en), ("張", "pc"))
        self.assertEqual(Material.objects.get(code="AG-50x50x1.0").coverage, Decimal("2.4400"))
        dura = Material.objects.get(code="DURA-9.5")
        self.assertEqual((dura.unit, dura.unit_en), ("張", "panel"))
        self.assertEqual(dura.display_unit("en"), "panel")
        self.assertEqual(dura.display_unit("zh-hant"), "張")

    def test_display_unit_falls_back_to_translation(self):
        m = Material.objects.get(code="PTH-09")
        self.assertEqual(m.unit_en, "sheet")                                  # seed_data 已填上
        m.unit_en = ""
        self.assertEqual(m.display_unit("en"), "sheet")                       # 留空：按翻譯表
        self.assertEqual(m.display_unit("zh-hans"), "张")

    def test_deactivate_unused_material_only(self):
        wb, ws = self._sheet()
        rows = self._rows(ws)
        self._set_row(ws, rows["PTH-25"], 動作="停用")                          # 沒有系統使用
        self._set_row(ws, rows["PTH-09"], 動作="停用")                          # 2hr 系統使用中
        result = self._upload(wb).context["result"]
        self.assertEqual([d.code for d in result.deactivate], ["PTH-25"])
        self.assertEqual([row for row, _ in result.errors], [rows["PTH-09"]])
        self.client.post(reverse("price_import_confirm"))
        self.assertFalse(Material.objects.get(code="PTH-25").active)
        self.assertTrue(Material.objects.get(code="PTH-09").active)
        self.assertNotIn("PTH-25", self._rows(self._sheet()[1]))               # 範本不再列出
        self.assertTrue(Material.objects.get(code="PTH-25").prices.exists())   # 紀錄保留

    def test_price_only_user_cannot_change_materials(self):
        from django.contrib.auth.models import Permission
        user = User.objects.create_user("price_only", password="pw-12345-x")
        user.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="estimator", codename__in=["view_materialprice", "add_materialprice"]))
        wb, ws = self._sheet(user)
        rows = self._rows(ws)
        self._set_row(ws, rows["AG-50x50x1.0"], 中文名稱="改名")
        self._set_row(ws, rows["PTH-25"], 動作="停用")
        self._set_row(ws, rows["PTH-09"], 新單價=380)
        r = self._blank_row(ws)
        self._set_row(ws, r, 動作="新增", 編號="NEW-9", 中文名稱="x", 類別="板", 中文計價單位="張", 每單位涵蓋量=1)
        result = self._upload(wb).context["result"]
        self.assertEqual((result.new, result.changes, result.deactivate), ([], [], []))
        self.assertEqual([p.code for p in result.valid], ["PTH-09"])
        self.assertEqual(len(result.errors), 3)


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


@override_settings(FB_DEFAULT_LANGUAGE="zh-hant")   # 這組測試檢查中文文字
class AreaTests(TestCase):
    """輸入總面積：總用量、訂購數量（向上進位）、總價。"""

    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)
        cls.estimator = User.objects.create_user("ar_est", password="pw-12345-x")
        cls.estimator.groups.add(Group.objects.get(name="估價員"))
        cls.plain = User.objects.create_user("ar_plain", password="pw-12345-x")
        cls.params = {"brand": "PROMAT", "system_type": "1", "hours": "2", "area": "100"}

    def test_calc_order_qty_rounding(self):
        self.assertEqual(calc.order_qty(Decimal("36.95"), "張"), Decimal("37"))
        self.assertEqual(calc.order_qty(Decimal("37"), "張"), Decimal("37"))
        self.assertEqual(calc.order_qty(Decimal("100.5"), "m²"), Decimal("100.5000"))
        self.assertIsNone(calc.order_qty(None, "張"))

    def test_service_totals(self):
        r = services.calculate(services.find_system("PROMAT", 1, 2), area=Decimal("100"))
        board = next(l for l in r.lines if l.item_no == 1)
        self.assertEqual(board.total_qty, Decimal("36.9524"))
        self.assertEqual(board.order_qty, Decimal("37"))
        self.assertEqual(board.total_cost, Decimal("12933.35"))
        self.assertEqual(r.grand_total, Decimal("19655.55"))   # 板 + 槽鐵 + 連牆角鐵 + 岩棉

    def test_page_with_area_and_prices(self):
        self.client.force_login(self.estimator)
        resp = self.client.get(reverse("calculator"), self.params)
        self.assertContains(resp, "總面積 100.00 m²")
        self.assertContains(resp, "12933.35")
        self.assertContains(resp, "19655.55")
        self.assertContains(resp, "196.54")                   # 每 m² 合計仍然顯示

    def test_page_with_area_material_only(self):
        self.client.force_login(self.plain)
        resp = self.client.get(reverse("calculator"), self.params)
        self.assertContains(resp, "訂購數量")
        self.assertContains(resp, "36.95")
        self.assertNotContains(resp, "12933.35")
        self.assertNotContains(resp, "總價 (HK$)")

    def test_invalid_area_falls_back_to_per_sqm(self):
        self.client.force_login(self.estimator)
        resp = self.client.get(reverse("calculator"), {**self.params, "area": "abc"})
        self.assertContains(resp, "總面積必須是數字")
        self.assertContains(resp, "196.54")
        self.assertNotContains(resp, "訂購數量")

    def test_export_with_area(self):
        from io import BytesIO
        from openpyxl import load_workbook
        self.client.force_login(self.estimator)
        resp = self.client.get(reverse("calculator_export"), self.params)
        ws = load_workbook(BytesIO(resp.content)).active
        values = [c for row in ws.iter_rows(values_only=True) for c in row if c is not None]
        self.assertIn("總面積", values)
        self.assertIn(37, values)
        self.assertIn(12933.35, values)


# 後台頁面會用到靜態檔案；測試時不需要先執行 collectstatic
PLAIN_STATIC = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}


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


@override_settings(STORAGES=PLAIN_STATIC)
class LanguageTests(TestCase):
    """每次登入用帳戶的預設語言；右上角切換只維持到登出；未設定 = 英文。"""

    @classmethod
    def setUpTestData(cls):
        from .models import UserProfile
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
        from .models import UserProfile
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
        from .models import UserProfile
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


@override_settings(FB_DEFAULT_LANGUAGE="zh-hant")
class AdjustTests(TestCase):
    """臨時調整：頁面提供調整資料；匯出調整後的 Excel；不寫入數據庫；價錢權限由伺服器控制。"""

    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)
        cls.estimator = User.objects.create_user("adj_est", password="pw-12345-x")
        cls.estimator.groups.add(Group.objects.get(name="估價員"))
        cls.plain = User.objects.create_user("adj_plain", password="pw-12345-x")
        cls.params = {"brand": "PROMAT", "system_type": "1", "hours": "2", "area": "100"}

    def _payload(self, view="price"):
        import json
        return {"payload": json.dumps({
            "brand": "PROMAT", "system_type": "1", "hours": "2", "view": view, "area": "100",
            "lines": [
                {"item_no": 1, "description": "Promat 板", "material": "Promatect-H 9mm", "unit": "張",
                 "qty": "0.3695243214189734", "unit_price": "330", "round_up": True, "state": "edited"},
                {"item_no": 9, "description": "運輸費", "material": "", "unit": "次",
                 "qty": "0.01", "unit_price": "500", "round_up": False, "state": "added"},
            ]})}

    def _values(self, resp):
        from io import BytesIO
        from openpyxl import load_workbook
        ws = load_workbook(BytesIO(resp.content)).active
        return [c for row in ws.iter_rows(values_only=True) for c in row if c is not None]

    def _adjust_data(self, resp):
        """只解析頁面上的調整資料（JSON），不搜尋整頁，避免被 JavaScript 程式碼的文字誤導。"""
        import json, re
        m = re.search(r'<script id="adjust-data" type="application/json">(.*?)</script>',
                      resp.content.decode(), re.S)
        self.assertIsNotNone(m, "頁面沒有調整資料")
        return json.loads(m.group(1))

    def test_page_has_adjust_data_with_prices(self):
        self.client.force_login(self.estimator)
        resp = self.client.get(reverse("calculator"), self.params)
        self.assertContains(resp, 'id="adj-toggle"')
        data = self._adjust_data(resp)
        self.assertTrue(data["show_prices"])
        board = next(l for l in data["lines"] if l["item_no"] == 1)
        self.assertEqual(board["unit_price"], "350.00")

    def test_page_adjust_data_without_prices_for_plain_user(self):
        self.client.force_login(self.plain)
        data = self._adjust_data(self.client.get(reverse("calculator"), self.params))
        self.assertFalse(data["show_prices"])
        price_keys = {"unit_price", "cost", "total_cost", "supplier", "price_date"}
        for line in data["lines"]:
            self.assertFalse(price_keys & set(line), f"第 {line['item_no']} 項含有價錢資料")

    def test_export_adjusted_with_prices(self):
        self.client.force_login(self.estimator)
        before = MaterialPrice.objects.count()
        resp = self.client.post(reverse("calculator_export_adjusted"), self._payload())
        self.assertEqual(resp.status_code, 200)
        self.assertIn("adjusted", resp["Content-Disposition"])
        values = self._values(resp)
        self.assertIn("已手動調整（未儲存到系統）", values)
        self.assertIn(12194.30, values)                 # 0.36952… × 100 × 330
        self.assertIn("運輸費", values)
        self.assertIn(500, values)
        self.assertEqual(MaterialPrice.objects.count(), before)          # 沒有寫入數據庫
        self.assertEqual(Material.objects.get(code="PTH-09").current_price().unit_price, Decimal("350.00"))

    def test_plain_user_prices_ignored(self):
        self.client.force_login(self.plain)
        resp = self.client.post(reverse("calculator_export_adjusted"), self._payload())
        values = self._values(resp)
        self.assertIn("運輸費", values)
        self.assertNotIn(12194.30, values)
        self.assertNotIn(330, values)
        self.assertNotIn("單價 (HK$)", values)

    def test_material_view_ignores_prices(self):
        self.client.force_login(self.estimator)
        values = self._values(self.client.post(reverse("calculator_export_adjusted"), self._payload("material")))
        self.assertNotIn(330, values)

    def test_bad_payload(self):
        self.client.force_login(self.estimator)
        self.assertEqual(self.client.post(reverse("calculator_export_adjusted"), {"payload": "x"}).status_code, 400)
        import json
        bad = json.loads(self._payload()["payload"])
        bad["lines"][0]["qty"] = "abc"
        resp = self.client.post(reverse("calculator_export_adjusted"), {"payload": json.dumps(bad)})
        self.assertEqual(resp.status_code, 400)

    def test_get_not_allowed_and_login_required(self):
        self.client.force_login(self.estimator)
        self.assertEqual(self.client.get(reverse("calculator_export_adjusted")).status_code, 405)
        self.client.logout()
        resp = self.client.post(reverse("calculator_export_adjusted"), self._payload())
        self.assertEqual(resp.status_code, 302)


@override_settings(FB_DEFAULT_LANGUAGE="zh-hant")
class ProductOptionTests(TestCase):
    """臨時調整的產品下拉選單：同類別可選、用量由伺服器計算、價錢權限、匯出備註。"""

    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)
        cls.estimator = User.objects.create_user("po_est", password="pw-12345-x")
        cls.estimator.groups.add(Group.objects.get(name="估價員"))
        cls.plain = User.objects.create_user("po_plain", password="pw-12345-x")
        cls.params = {"brand": "PROMAT", "system_type": "1", "hours": "2", "area": "100"}

    def _data(self, user):
        import json, re
        self.client.force_login(user)
        html = self.client.get(reverse("calculator"), self.params).content.decode()
        m = re.search(r'<script id="adjust-data" type="application/json">(.*?)</script>', html, re.S)
        return json.loads(m.group(1))

    def test_channel_options_same_category_original_first(self):
        data = self._data(self.estimator)
        channel = next(l for l in data["lines"] if l["item_no"] == 2)
        codes = [o["code"] for o in channel["options"]]
        self.assertEqual(codes[0], "CH-50x50x50x0.8")
        self.assertTrue(channel["options"][0]["original"])
        # 同類別（槽鐵）全部可選，包括 Ceiling Membrane 用的同高槽鐵
        self.assertTrue({"CH-30x50x30x0.6", "CH-50x50x50x0.8", "CH-100x50x100x1.0"} <= set(codes))
        self.assertEqual(set(Material.objects.filter(code__in=codes).values_list("category", flat=True)),
                         {"CHANNEL"})
        heavy = next(o for o in channel["options"] if o["code"] == "CH-100x50x100x1.0")
        self.assertFalse(heavy["original"])
        self.assertEqual(heavy["unit_price"], "33.00")
        self.assertEqual(round(float(heavy["qty"]), 4), 1.1897)        # 伺服器按該組件的設定計好（1.0815 × 1.1）

    def test_board_options_only_boards(self):
        data = self._data(self.estimator)
        board = next(l for l in data["lines"] if l["item_no"] == 1)
        self.assertTrue(all(o["code"].startswith(("PTH-", "PRM60-", "DURA-")) for o in board["options"]))

    def test_catalogue_has_all_materials(self):
        data = self._data(self.estimator)
        codes = {c["code"] for c in data["catalogue"]}
        self.assertEqual(codes, set(Material.objects.filter(active=True).values_list("code", flat=True)))

    def test_no_prices_in_options_for_plain_user(self):
        data = self._data(self.plain)
        price_keys = {"unit_price", "supplier", "price_date"}
        for line in data["lines"]:
            for o in line["options"]:
                self.assertFalse(price_keys & set(o))
        for c in data["catalogue"]:
            self.assertFalse(price_keys & set(c))

    def test_export_notes_replacement_and_warning(self):
        import json
        from io import BytesIO
        from openpyxl import load_workbook
        self.client.force_login(self.estimator)
        payload = {"brand": "PROMAT", "system_type": "1", "hours": "2", "view": "price", "area": "100",
                   "lines": [{"item_no": 2, "description": "G.I. 槽鐵", "material": "G.I. 槽鐵 100×50×100×1.0mm × 8尺",
                              "unit": "支", "qty": "0.7390486428", "unit_price": "33", "round_up": True,
                              "state": "edited", "code": "CH-100x50x100x1.0",
                              "replaced_from": "G.I. 槽鐵 50×50×50×0.8mm × 8尺", "off_spec": True}]}
        resp = self.client.post(reverse("calculator_export_adjusted"), {"payload": json.dumps(payload)})
        self.assertEqual(resp.status_code, 200)
        ws = load_workbook(BytesIO(resp.content)).active
        notes = " ".join(str(c) for row in ws.iter_rows(values_only=True) for c in row if isinstance(c, str))
        self.assertIn("已替換：G.I. 槽鐵 50×50×50×0.8mm × 8尺 → G.I. 槽鐵 100×50×100×1.0mm × 8尺", notes)
        self.assertIn("不在測試報告配方內", notes)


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
        self.assertEqual([v for v, _ in FireSystem.TYPE_CHOICES], [1, 3, 4, 2, 5, 6, 7])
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


class NoRoundUnitTests(TestCase):
    """面積、長度、重量的單位不進位，例如人工的「平方米」。"""

    def test_area_units_not_rounded(self):
        for unit in ("m²", "m2", "sqm", "平方米"):
            self.assertEqual(calc.order_qty(Decimal("100.5"), unit), Decimal("100.5"), unit)

    def test_count_units_rounded_up(self):
        for unit in ("張", "支", "件", "粒", "pc"):
            self.assertEqual(calc.order_qty(Decimal("100.5"), unit), Decimal("101"), unit)


@override_settings(FB_DEFAULT_LANGUAGE="zh-hant")
class MaterialLogTests(TestCase):
    """材料修改紀錄：Excel 匯入、系統管理、新增材料頁、更新價錢頁都記錄帳戶、時間、改之前 → 改之後。"""

    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)
        cls.viewer = User.objects.create_user("log_viewer", password="pw-12345-x")
        cls.manager = User.objects.create_user("log_manager", password="pw-12345-x")
        cls.manager.groups.add(Group.objects.get(name="價錢管理員"))
        cls.admin = User.objects.create_superuser("log_admin", password="pw-12345-x")

    # ---- 工具 ----
    def _template(self):
        from io import BytesIO
        from openpyxl import load_workbook
        self.client.force_login(self.manager)
        wb = load_workbook(BytesIO(self.client.get(reverse("price_import_template")).content))
        ws = wb.active
        C = importer.COL
        rows = {ws.cell(r, C["編號"]).value: r for r in range(2, ws.max_row + 1) if ws.cell(r, C["編號"]).value}
        return wb, ws, rows

    def _upload(self, wb):
        from io import BytesIO
        from django.core.files.uploadedfile import SimpleUploadedFile
        out = BytesIO()
        wb.save(out)
        content = out.getvalue()
        resp = self.client.post(reverse("price_import"), {
            "file": SimpleUploadedFile("新價錢 2026.xlsx", content), "default_supplier": "預設",
            "default_date": date.today().isoformat()})
        return resp, content

    def _logs(self, code, **kw):
        return list(MaterialLog.objects.filter(code=code, **kw).order_by("id"))

    def _changes(self, entry):
        return {c["field"]: (c["old"], c["new"]) for c in entry.changes}

    def _admin_request(self):
        from django.test import RequestFactory
        request = RequestFactory().post("/")
        request.user = self.admin
        return request

    # ---- Excel 匯入 ----
    def test_excel_import_records_batch_file_and_changes(self):
        C = importer.COL
        wb, ws, rows = self._template()
        ws.cell(rows["AG-50x50x1.0"], C["中文名稱"]).value = "鍍鋅角鐵"
        ws.cell(rows["PTH-09"], C["新單價"]).value = 380
        ws.cell(rows["PTH-25"], C["動作"]).value = "停用"
        r = ws.max_row + 1
        for h, v in {"編號": "DURA-12.0", "中文名稱": "Durasteel Panel", "類別": "板", "中文計價單位": "件",
                     "每單位涵蓋量": 2.88}.items():
            ws.cell(r, C[h]).value = v
        resp, content = self._upload(wb)
        self.assertTrue(resp.context["result"].has_updates)
        self.assertEqual(ImportBatch.objects.filter(status=ImportBatch.PREVIEW).count(), 1)
        self.assertFalse(MaterialLog.objects.filter(source=MaterialLog.EXCEL).exists())   # 預覽不記錄
        self.assertEqual(list(self.client.get(reverse("import_batches")).context["page"]), [])

        self.client.post(reverse("price_import_confirm"))
        batch = ImportBatch.objects.get()
        self.assertEqual(batch.status, ImportBatch.CONFIRMED)
        self.assertEqual((batch.username, batch.filename, batch.default_supplier),
                         ("log_manager", "新價錢 2026.xlsx", "預設"))
        self.assertEqual(bytes(batch.file_data), content)
        self.assertEqual({k: batch.counts[k] for k in ("new", "changes", "deactivate", "prices")},
                         {"new": 1, "changes": 1, "deactivate": 1, "prices": 1})

        changed = self._logs("AG-50x50x1.0", source=MaterialLog.EXCEL)
        self.assertEqual([e.action for e in changed], [MaterialLog.CHANGED])
        self.assertEqual(self._changes(changed[0]), {"name": ("G.I. 角鐵", "鍍鋅角鐵")})
        self.assertEqual((changed[0].username, changed[0].batch), ("log_manager", batch))
        price = self._logs("PTH-09", source=MaterialLog.EXCEL)[0]
        self.assertEqual(price.action, MaterialLog.PRICE)
        self.assertEqual(self._changes(price)["unit_price"], ("350", "380"))
        self.assertEqual(self._logs("PTH-25", source=MaterialLog.EXCEL)[0].action, MaterialLog.DEACTIVATED)
        created = self._logs("DURA-12.0")[0]
        self.assertEqual((created.action, created.source), (MaterialLog.CREATED, MaterialLog.EXCEL))
        self.assertEqual(self._changes(created)["coverage"], ("", "2.88"))

        # 匯入紀錄頁、明細、下載原檔
        self.assertEqual(list(self.client.get(reverse("import_batches")).context["page"]), [batch])
        detail = self.client.get(reverse("import_batch_detail", args=[batch.pk]))
        self.assertEqual(len(detail.context["logs"]), 4)
        self.assertContains(detail, 'id="download-file"')
        download = self.client.get(reverse("import_batch_file", args=[batch.pk]))
        self.assertEqual(download.content, content)
        self.assertIn("filename*=UTF-8''", download["Content-Disposition"])

    def test_old_previews_are_cleaned_up(self):
        from datetime import timedelta
        from django.utils import timezone
        old = ImportBatch.objects.create(username="x", filename="old.xlsx")
        ImportBatch.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=2))
        wb, ws, rows = self._template()
        self._upload(wb)
        self.assertFalse(ImportBatch.objects.filter(pk=old.pk).exists())

    # ---- 系統管理 ----
    def test_admin_add_change_deactivate_are_logged(self):
        from django.contrib.admin.sites import site
        material_admin = site._registry[Material]
        request = self._admin_request()
        m = Material.objects.get(code="PTH-09")
        m.coverage = Decimal("3")
        m.unit = "件"
        material_admin.save_model(request, m, None, True)
        entry = self._logs("PTH-09", source=MaterialLog.ADMIN)[0]
        self.assertEqual((entry.action, entry.username), (MaterialLog.CHANGED, "log_admin"))
        self.assertEqual(self._changes(entry), {"coverage": ("2.9768", "3"), "unit": ("張", "件")})

        m.active = False
        material_admin.save_model(request, m, None, True)
        self.assertEqual(self._logs("PTH-09", source=MaterialLog.ADMIN)[-1].action, MaterialLog.DEACTIVATED)

        material_admin.save_model(request, m, None, True)                   # 沒有改動：不記錄
        self.assertEqual(len(self._logs("PTH-09", source=MaterialLog.ADMIN)), 2)

        new = Material(code="NEW-1", name="新材料", category="BOARD", unit="張", coverage=Decimal("1"))
        material_admin.save_model(request, new, None, False)
        self.assertEqual(self._logs("NEW-1")[0].action, MaterialLog.CREATED)

    # ---- 新增材料頁、更新價錢頁 ----
    def test_material_add_page_and_price_page_are_logged(self):
        self.client.force_login(self.manager)
        self.client.post(reverse("material_add"), {
            "code": "pth-30", "name": "Promatect-H", "spec": "30mm", "name_en": "", "spec_en": "",
            "category": "BOARD", "unit": "張", "unit_en": "sheet", "coverage": "2.9768",
            "unit_price": "1100", "supplier": "WinTech", "effective_date": date.today().isoformat()})
        logs = self._logs("PTH-30")
        self.assertEqual([(e.action, e.source) for e in logs],
                         [(MaterialLog.CREATED, MaterialLog.FORM), (MaterialLog.PRICE, MaterialLog.FORM)])
        m = Material.objects.get(code="PTH-09")
        self.client.post(reverse("price_add", args=[m.pk]), {
            "unit_price": "360", "supplier": "WinTech Century", "effective_date": date.today().isoformat(),
            "note": "新報價"})
        entry = self._logs("PTH-09", source=MaterialLog.PRICE_FORM)[0]
        self.assertEqual(self._changes(entry)["unit_price"], ("350", "360"))
        self.assertEqual(entry.username, "log_manager")

    # ---- 查看 ----
    def test_material_history_shows_all_logs(self):
        m = Material.objects.get(code="PTH-09")
        self.client.force_login(self.manager)
        resp = self.client.get(reverse("price_history", args=[m.pk]))
        logs = resp.context["logs"]
        self.assertEqual([(e.action, e.source) for e in logs], [(MaterialLog.CREATED, MaterialLog.SYSTEM)])
        self.assertIn(("中文名稱", "—", "Promatect-H"), logs[0].rows)
        resp = self.client.get(reverse("material_logs"), {"q": "PTH-09"})
        self.assertEqual([e.code for e in resp.context["page"].object_list], ["PTH-09"])

    def test_viewer_cannot_see_logs(self):
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(reverse("material_logs")).status_code, 403)
        self.assertEqual(self.client.get(reverse("import_batches")).status_code, 403)

    def test_backfill_for_existing_materials(self):
        import importlib
        from django.apps import apps
        migration = importlib.import_module("estimator.migrations.0006_material_log")
        MaterialLog.objects.all().delete()
        migration.backfill(apps, None)
        self.assertEqual(MaterialLog.objects.count(), Material.objects.count())
        entry = MaterialLog.objects.get(code="PTH-09")
        self.assertEqual((entry.action, entry.source, entry.username), ("created", "system", "seed_data"))
        self.assertEqual(entry.created_at, Material.objects.get(code="PTH-09").prices.first().created_at)
        migration.backfill(apps, None)                                     # 重複執行不會再加
        self.assertEqual(MaterialLog.objects.count(), Material.objects.count())


class SortingTests(TestCase):
    """多重排序：estimator/sorting.py，以及有分頁的列表（材料修改紀錄、Excel 匯入紀錄）。"""

    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)
        cls.manager = User.objects.create_user("sort_mgr", password="pw-12345-x")
        cls.manager.groups.add(Group.objects.get(name="價錢管理員"))
        MaterialLog.objects.all().delete()
        for code, action, username in [("B-2", MaterialLog.CHANGED, "amy"), ("A-1", MaterialLog.PRICE, "bob"),
                                       ("A-1", MaterialLog.CHANGED, "cat"), ("B-2", MaterialLog.PRICE, "amy")]:
            MaterialLog.objects.create(code=code, action=action, source=MaterialLog.FORM, username=username)
        for name, new in [("a.xlsx", 5), ("b.xlsx", 20), ("c.xlsx", 0)]:
            ImportBatch.objects.create(status=ImportBatch.CONFIRMED, filename=name, counts={"new": new})

    def test_parse_ignores_unknown_and_duplicate_keys(self):
        from . import sorting
        allowed = {"a": "a", "b": "b"}
        self.assertEqual(sorting.parse("a,-b", allowed), [("a", False), ("b", True)])
        self.assertEqual(sorting.parse("-x, b, -b ,a", allowed), [("b", False), ("a", False)])
        self.assertEqual(sorting.parse("", allowed), [])
        self.assertEqual(sorting.to_param([("a", False), ("b", True)]), "a,-b")

    def logs(self, **params):
        self.client.force_login(self.manager)
        resp = self.client.get(reverse("material_logs"), params)
        return resp, [(e.code, e.action, e.username) for e in resp.context["page"].object_list]

    def test_material_logs_multi_column_sort(self):
        resp, rows = self.logs(sort="code,-user")
        self.assertEqual(resp.context["sort"], "code,-user")
        self.assertEqual(rows, [("A-1", "changed", "cat"), ("A-1", "price", "bob"),
                                ("B-2", "price", "amy"), ("B-2", "changed", "amy")])
        _, rows = self.logs(sort="-code,action")
        self.assertEqual(rows, [("B-2", "changed", "amy"), ("B-2", "price", "amy"),
                                ("A-1", "changed", "cat"), ("A-1", "price", "bob")])

    def test_material_logs_default_and_bad_sort(self):
        resp, rows = self.logs(sort="nope,-also_nope")
        self.assertEqual(resp.context["sort"], "")
        self.assertEqual(rows[0], ("B-2", "price", "amy"))              # 預設：最新的在最上面
        self.assertContains(resp, 'data-multisort="server"')

    def test_sort_kept_in_paging_links_and_filters(self):
        resp, rows = self.logs(sort="-code", user="amy")
        self.assertEqual({r[2] for r in rows}, {"amy"})
        self.assertIn("sort=-code", resp.context["query"])
        self.assertIn("user=amy", resp.context["query"])

    def test_import_batches_sort_by_count(self):
        self.client.force_login(self.manager)
        resp = self.client.get(reverse("import_batches"), {"sort": "-new"})
        self.assertEqual([b.filename for b in resp.context["page"]], ["b.xlsx", "a.xlsx", "c.xlsx"])
        resp = self.client.get(reverse("import_batches"), {"sort": "file"})
        self.assertEqual([b.filename for b in resp.context["page"]], ["a.xlsx", "b.xlsx", "c.xlsx"])

    def test_client_side_tables_are_marked(self):
        self.client.force_login(self.manager)
        resp = self.client.get(reverse("price_list"))
        self.assertContains(resp, 'id="price-table" data-multisort="client"')
        self.assertContains(resp, 'data-sort="price"')
        self.assertContains(resp, "window.MultiSort")


# ---------- Partition（按牆高揀 stud） ----------

class StudPickerTests(TestCase):
    """partition.py：純計算，不用數據庫。"""

    @staticmethod
    def _mat(code, spec, coverage="2.44"):
        from types import SimpleNamespace
        return SimpleNamespace(code=code, spec=spec, coverage=Decimal(coverage))

    def setUp(self):
        from . import partition
        from .seed_partition import PROMAT_H_2HR_RULES
        self.p = partition
        self.rules = [partition.StudRule(s, Decimal(w), Decimal(f), Decimal(t), h)
                      for s, w, f, t, h in PROMAT_H_2HR_RULES]
        self.mats = [
            self._mat("CH-30x50x30x0.6", "30×50×30×0.6mm × 8尺"),
            self._mat("CH-50x100x50x0.6", "50×100×50×0.6mm × 8尺"),
            self._mat("CH-50x100x50x0.8", "50×100×50×0.8mm × 8尺"),
            self._mat("CH-60x80x60x3.0", "60×80×60×3.0mm × 8尺"),
            self._mat("CH-100x50x100x1.0", "100×50×100×1.0mm × 8尺"),
        ]

    def test_parse_channel(self):
        size = self.p.parse_channel("50×100×50×0.6mm × 8尺")
        self.assertEqual((size.flange, size.web, size.thickness), (50, 100, Decimal("0.6")))
        self.assertIsNone(self.p.parse_channel("50×50×0.6mm × 8尺"))      # 角鐵格式
        self.assertIsNone(self.p.parse_channel(""))

    def test_lightest_that_fits(self):
        # 5.5m：75×50 要 1.5mm（材料表沒有），100×50 只要 0.6mm → 揀 CH-50x100x50x0.6
        c = self.p.pick_stud(self.rules, 350, 5500, self.mats)
        self.assertEqual(c.material.code, "CH-50x100x50x0.6")
        self.assertEqual(c.rule.label(), "100×50×0.6mm")
        # 6.0m：100×50×0.6 只到 5.6m → 揀 0.8mm
        self.assertEqual(self.p.pick_stud(self.rules, 350, 6000, self.mats).material.code, "CH-50x100x50x0.8")

    def test_round_up_to_bigger_channel(self):
        # 3.0m：要 75×50×0.6；沒有 web 75，用較大的 web 100（比 60×80×60×3.0 輕）
        c = self.p.pick_stud(self.rules, 350, 3000, self.mats)
        self.assertEqual(c.material.code, "CH-50x100x50x0.6")

    def test_none_when_nothing_fits(self):
        self.assertIsNone(self.p.pick_stud(self.rules, 350, 7700, self.mats))
        needed = self.p.minimum_needed(self.rules, 350, 7700)
        self.assertEqual(needed[0].label(), "100×50×3mm")

    def test_track_and_anchor_qty(self):
        self.assertEqual(self.p.track_qty(Decimal("4"), Decimal("2.44"), 10).quantize(Decimal("0.0001")),
                         Decimal("0.2254"))                          # 2 ÷ 4 × 1.1 ÷ 2.44
        self.assertEqual(self.p.anchor_qty(Decimal("4"), Decimal("0.5")), Decimal("1"))   # 2 ÷ 0.5 ÷ 4


@override_settings(FB_DEFAULT_LANGUAGE="zh-hant")
class PartitionSystemTests(TestCase):
    """Partition Promina / Promat-H：材料齊全後 seed_data 建立系統，計價按牆高和屈服強度。"""

    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)
        for code, spec, cat, unit, cov in [
            ("RW-R100-40", "40mm 100kg/m³", "ROCKWOOL", "件", "0.72"),
            ("FX-M6-ANCHOR", "", "FIXING", "粒", "1"),
            ("SL-PROMASEAL-A", "", "SEALANT", "支", "1"),
            ("LB-PART-1", "", "LABOUR", "平方米", "1"),
            ("LB-PART-2", "", "LABOUR", "平方米", "1"),
            ("LB-PART-4", "", "LABOUR", "平方米", "1"),
            ("CH-50x100x50x0.6", "50×100×50×0.6mm × 8尺", "CHANNEL", "支", "2.44"),
            ("CH-50x100x50x0.8", "50×100×50×0.8mm × 8尺", "CHANNEL", "支", "2.44"),
        ]:
            # 部分材料（例如 RW-R100-40）已由 Ceiling Membrane 的 seed 建立
            Material.objects.get_or_create(code=code, defaults=dict(name=code, spec=spec, category=cat, unit=unit,
                                                                    coverage=Decimal(cov)))
        m = Material.objects.get(code="CH-50x100x50x0.6")
        MaterialPrice.objects.create(material=m, unit_price=Decimal("25"), effective_date=date(2025, 1, 7))
        m = Material.objects.get(code="LB-PART-2")
        MaterialPrice.objects.create(material=m, unit_price=Decimal("750"), effective_date=date(2026, 11, 19))
        call_command("seed_data", verbosity=0)
        cls.user = User.objects.create_user("part_est", password="pw-12345-x")
        cls.user.groups.add(Group.objects.get(name="估價員"))

    def test_systems_created(self):
        self.assertEqual(FireSystem.objects.filter(system_type=4).count(), 2)      # Promina 1、2 小時
        self.assertEqual(FireSystem.objects.filter(system_type=2).count(), 3)      # Promat-H 1、2、4 小時
        s = services.find_system("PROMAT", 4, 1)
        self.assertEqual(s.height_options(350), [3300, 4000, 5000, 6000, 7000])
        self.assertEqual(s.height_options(200), [3100, 4000, 5000, 6000, 7000])
        labour = s.components.get(material__category="LABOUR")
        self.assertEqual(labour.material.code, "LB-PART-1")                       # 1 小時人工
        seed_again = FireSystem.objects.count()
        call_command("seed_data", verbosity=0)
        self.assertEqual(FireSystem.objects.count(), seed_again)                  # 不會重複建立

    def test_calculate_promat_h_2hr(self):
        s = services.find_system("PROMAT", 2, 2)
        part, err = services.parse_partition(s, "5000", "350")
        self.assertEqual(err, "")
        r = services.calculate(s, part=part, area=Decimal("100"))
        lines = {l.item_no: l for l in r.lines}
        self.assertEqual(lines[4].code, "CH-50x100x50x0.6")                       # stud
        self.assertEqual(lines[4].qty, Decimal("0.7390"))                         # 1 ÷ 0.61 × 1.1 ÷ 2.44 = 0.73905
        self.assertEqual(lines[5].code, "CH-50x100x50x0.6")                       # 頂底槽同一款
        self.assertEqual(lines[5].qty, Decimal("0.1803"))                         # 2 ÷ 5 × 1.1 ÷ 2.44
        self.assertEqual(lines[6].qty, Decimal("0.8000"))                         # 2 ÷ 0.5 ÷ 5
        self.assertEqual(lines[9].cost, Decimal("750.00"))
        self.assertEqual(lines[7].qty, Decimal("16.4000"))                        # M4 螺絲按報告間距估算
        self.assertIsNone(lines[8].qty)                                           # 防火膠：待定
        self.assertIn("牆高 5 m", r.label)
        self.assertIn("CH-50x100x50x0.6", r.stud + lines[4].code)

    def test_no_fitting_stud_is_pending(self):
        s = services.find_system("PROMAT", 2, 4)
        part, _ = services.parse_partition(s, "7700", "350")
        r = services.calculate(s, part=part)
        lines = {l.item_no: l for l in r.lines}
        self.assertIsNone(lines[3].qty)
        self.assertEqual(lines[3].code, "")
        self.assertIn("150×50×2mm", lines[3].note)
        self.assertIn(lines[3], r.pending_lines)

    def test_parse_partition_errors(self):
        s = services.find_system("PROMAT", 4, 2)
        self.assertEqual(services.parse_partition(s, "", "350")[1], "請選擇牆高。")
        self.assertTrue(services.parse_partition(s, "4500", "350")[1])           # 不在選項內
        self.assertEqual(services.parse_partition(s, "3100", "999")[1], "牆高不在這個系統的選項內，請重新選擇。")
        self.assertEqual(services.parse_partition(services.find_system("PROMAT", 1, 2), "", "")[0], None)

    def test_calculator_page_and_export(self):
        self.client.force_login(self.user)
        params = {"brand": "PROMAT", "system_type": "4", "hours": "2", "height": "4000", "stress": "350",
                  "area": "50"}
        resp = self.client.get(reverse("calculator"), params)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context["result"].partition.height_mm, 4000)
        self.assertEqual(resp.context["adjust_data"]["height"], 4000)
        self.assertEqual(resp.context["partition_choices"]["PROMAT"]["4"]["2"]["200"][0], 3100)
        resp = self.client.get(reverse("calculator"), {**params, "height": ""})
        self.assertIsNone(resp.context["result"])
        self.assertContains(resp, "請選擇牆高。")
        resp = self.client.get(reverse("calculator_export"), params)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("H4000-350", resp["Content-Disposition"])


# ---------- 組件自訂公式 ----------

class FormulaTests(TestCase):
    """formula.py：預設公式要和原本的計法一樣；不安全或錯誤的公式要拒絕。"""

    def test_defaults_match_calc(self):
        from . import formula
        v = {"層數": 2, "涵蓋量": Decimal("2.9768"), "間距": Decimal("0.61"), "每平方米數量": Decimal("16.4"),
             "損耗": Decimal("10"), "牆高": Decimal("5")}
        q = lambda f, **kw: calc.round_qty(formula.evaluate(formula.DEFAULT[f], {**v, **kw}))
        self.assertEqual(q(calc.AREA), calc.round_qty(calc.qty_per_sqm(calc.AREA, Decimal("2.9768"), layers=2,
                                                                       wastage_pct=10)))
        self.assertEqual(q(calc.SPACING, 涵蓋量=Decimal("2.44")),
                         calc.round_qty(calc.qty_per_sqm(calc.SPACING, Decimal("2.44"), spacing_m=Decimal("0.61"),
                                                         wastage_pct=10)))
        self.assertEqual(q(calc.FIXED), Decimal("18.0400"))
        self.assertEqual(q(calc.TRACK, 涵蓋量=Decimal("2.44")), Decimal("0.1803"))
        self.assertEqual(q(calc.ANCHOR, 間距=Decimal("0.5"), 損耗=0), Decimal("0.8000"))

    def test_rejects_unsafe_or_wrong(self):
        from . import formula
        for bad in ["__import__('os')", "層數 ** 2", "abc + 1", "(層數", "最大 + 1", ""]:
            self.assertTrue(formula.validate(bad), bad)
        self.assertEqual(formula.validate("2 ÷ 牆高", allow_height=False), "只有 Partition 系統才可以用「牆高」。")
        self.assertEqual(formula.validate("最大(層數, 2) × 1.5 ÷ 涵蓋量"), "")

    def test_normal_maths(self):
        """和一般數學一樣：先括號，再 * /，最後 + -；空格可有可無；× ÷ 仍然接受。"""
        from . import formula
        v = {"層數": 2, "涵蓋量": Decimal("4")}
        cases = {"1+2*3": 7, "(1+2)*3": 9, "10/4-1": Decimal("1.5"), "8/2/2": 2, "-層數+5": 3, "2*-3": -6,
                 "層數+層數": 4, "層數*2/涵蓋量": 1, "層數 * 2 / 涵蓋量": 1, "層數×2÷涵蓋量": 1,
                 "（1+2）＊3": 9, "最大(層數,3)*2": 6, "最小( 層數 , 1 )": 1, "层数*2": 4}
        for text, expected in cases.items():
            self.assertEqual(formula.evaluate(text, v), Decimal(expected), text)
        self.assertEqual(formula.variables_used("涵蓋量*層數+層數"), ["層數", "涵蓋量"])

    def test_english_and_simplified_names(self):
        """英文變數（不分大小寫）、簡體、繁體都可以，計法一樣。"""
        from . import formula
        v = {"層數": 2, "涵蓋量": Decimal("4"), "損耗": Decimal("10"), "每平方米數量": Decimal("3")}
        self.assertEqual(formula.evaluate("layers*2/coverage", v), 1)
        self.assertEqual(formula.evaluate("Layers + 层数 + 層數", v), 6)
        self.assertEqual(formula.evaluate("MAX(layers, 3) * 2", v), 6)
        self.assertEqual(formula.evaluate("qty_per_m2 * (1 + wastage / 100)", v), Decimal("3.3"))
        self.assertEqual(formula.variables_used("layers/coverage"), ["層數", "涵蓋量"])
        self.assertEqual(formula.validate("2 / height", allow_height=False), "只有 Partition 系統才可以用「牆高」。")
        self.assertIn("乘號請用 *", formula.validate("layersx2"))
        self.assertTrue(formula.validate("maxi(1, 2)"))

    def test_localize(self):
        from . import formula
        self.assertEqual(formula.localize("最大(層數, 2) * 1.5 / 涵蓋量", True), "max(layers, 2) * 1.5 / coverage")
        self.assertEqual(formula.localize("Layers*2 + max(1, 2)", False), "層數*2 + 最大(1, 2)")
        for text in formula.DEFAULT.values():                 # 換成英文後計法不變
            self.assertEqual(formula.localize(formula.localize(text, True), False), text)

    def test_power_and_percent(self):
        """^ 次方、% 百分比：先括號，再 %，再 ^，再 * /，最後 + -。"""
        from . import formula
        v = {"層數": 2, "涵蓋量": Decimal("4"), "損耗": Decimal("10")}
        cases = {"3^2": 9, "10%": Decimal("0.1"), "2^3^2": 512, "-3^2": -9, "(-3)^2": 9, "2^-1": Decimal("0.5"),
                 "2*3^2": 18, "(1+2)^2": 9, "層數^2+1": 5, "損耗%": Decimal("0.1"), "50%*層數": 1,
                 "層數/涵蓋量*(1+損耗%)": Decimal("0.55"), "３＾２": 9, "１０％": Decimal("0.1")}
        for text, expected in cases.items():
            self.assertEqual(formula.evaluate(text, v), Decimal(expected), text)
        self.assertEqual(calc.round_qty(formula.evaluate("4^0.5", v)), 2)
        self.assertEqual(formula.evaluate("層數/涵蓋量*(1+損耗%)", v), formula.evaluate(formula.DEFAULT[calc.AREA], v))
        for bad in ["^2", "2^", "%3", "2^^3", "3%2", "0^-1", "(-8)^0.5"]:
            self.assertTrue(formula.validate(bad), bad)

    def test_x_is_not_multiply(self):
        from . import formula
        for bad in ["層數x2 / 涵蓋量", "層數 x 2"]:
            msg = formula.validate(bad)
            self.assertIn("乘號請用 *", msg)
            self.assertNotIn("layers", msg)

    def test_error_messages(self):
        from . import formula
        self.assertEqual(formula.validate("(層數"), "括號不配對：缺少「)」。")
        self.assertEqual(formula.validate("層數)"), "括號不配對：多了「)」。")
        self.assertEqual(formula.validate("層數 2"), "公式中間缺少運算符號（+ - * /）。")
        self.assertEqual(formula.validate("層數 +"), "公式不完整：最後缺少數字或變數。")
        self.assertEqual(formula.validate("1/0"), "公式計算時出錯（例如除以 0），請檢查。")

    def test_missing_value_is_pending(self):
        from . import formula
        self.assertIsNone(formula.evaluate("每平方米數量 × 2", {"每平方米數量": None}))
        self.assertIsNone(formula.evaluate("1 ÷ 間距", {"間距": Decimal("0")}))


@override_settings(FB_DEFAULT_LANGUAGE="zh-hant")
class ComponentFormulaTests(TestCase):
    """系統組件填了自訂公式，計價就用自訂公式；錯誤公式不能儲存。"""

    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)

    def _board(self):
        s = services.find_system("PROMAT", 1, 1)
        return s, s.components.filter(method=calc.AREA).select_related("material").first()

    def test_custom_formula_used(self):
        s, c = self._board()
        pick = lambda r: next(l for l in r.lines if l.item_no == c.item_no and l.description == c.description)
        before = pick(services.calculate(s))
        c.formula = "層數*2/涵蓋量"
        c.full_clean()
        c.save()
        line = pick(services.calculate(s))
        expected = calc.round_qty(Decimal(c.layers) * 2 / c.material.coverage)
        self.assertEqual(line.qty, expected)
        self.assertNotEqual(line.qty, before.qty)
        self.assertIn("自訂公式：層數*2/涵蓋量", line.basis)
        self.assertIn("（自訂公式）", line.method)
        c.formula = ""
        c.save()
        self.assertEqual(pick(services.calculate(s)).qty, before.qty)

    def test_invalid_formula_not_saved(self):
        from django.core.exceptions import ValidationError
        s, c = self._board()
        for bad in ["層數 ÷ 牆高", "import os", "層數x2"]:
            c.formula = bad
            with self.assertRaises(ValidationError):
                c.full_clean()

    def test_default_formula_shown(self):
        s, c = self._board()
        self.assertEqual(c.default_formula(), "層數 / 涵蓋量 * (1 + 損耗 / 100)")
        self.assertEqual(c.active_formula(), c.default_formula())

    def test_formula_shown_in_interface_language(self):
        """英文介面顯示英文變數，簡體介面顯示簡體；英文寫的自訂公式也可以儲存和計算。"""
        from django.utils import translation
        s, c = self._board()
        with translation.override("en"):
            self.assertEqual(services.show_formula(c.default_formula()), "layers / coverage * (1 + wastage / 100)")
        with translation.override("zh-hans"):
            self.assertEqual(services.show_formula(c.default_formula()), "层数 / 涵盖量 * (1 + 损耗 / 100)")
        c.formula = "layers*2/coverage"
        c.full_clean()
        c.save()
        lines = services.calculate(s).lines
        i = next(n for n, l in enumerate(lines) if l.item_no == c.item_no and l.description == c.description)
        self.assertEqual(lines[i].qty, calc.round_qty(Decimal(c.layers) * 2 / c.material.coverage))
        self.assertIn("自訂公式：層數*2/涵蓋量", lines[i].basis)
        with translation.override("en"):              # 英文介面的材料名稱是英文，所以按同一行次序找
            self.assertIn("Custom formula: layers*2/coverage", services.calculate(s).lines[i].basis)


# ---------- 臨時調整：修改損耗 % ----------

@override_settings(FB_DEFAULT_LANGUAGE="zh-hant")
class AdjustWastageTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)

    def test_payload_has_wastage_and_linear_qty(self):
        s = services.find_system("PROMAT", 1, 1)
        r = services.calculate(s, with_options=True)
        data = services.adjust_payload(r, "PROMAT", "1", "1", "price")
        board = next(l for l in data["lines"] if l["qty0"] is not None and Decimal(l["wastage"]) > 0)
        q = Decimal(board["qty0"]) + Decimal(board["slope"]) * Decimal(board["wastage"])
        self.assertEqual(calc.round_qty(q), calc.round_qty(Decimal(board["qty"])))
        # 改損耗 0%：用量 = qty0；用其他產品時也有 qty0、slope
        self.assertLess(Decimal(board["qty0"]), Decimal(board["qty"]))
        self.assertTrue(all("qty0" in o and "slope" in o for o in board["options"]))

    def test_changed_wastage_noted(self):
        from .adjust import compute_rows
        rows = [{"item_no": 1, "description": "板", "material": "x", "unit": "張", "qty": "0.5", "state": "edited",
                 "wastage": "5", "wastage_orig": "10"},
                {"item_no": 2, "description": "槽", "material": "y", "unit": "支", "qty": "1", "state": "original",
                 "wastage": "10", "wastage_orig": "10"}]
        out = compute_rows(rows, None, False)
        self.assertIn("損耗改為 5%（原 10%）", out[0]["note"])
        self.assertNotIn("損耗", out[1]["note"])
        with self.assertRaises(ValueError):
            compute_rows([{**rows[0], "wastage": "abc"}], None, False)


# ---------- 系統管理：組件表的公式數據欄 ----------

@override_settings(FB_DEFAULT_LANGUAGE="zh-hant")
class FormulaPreviewTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)
        cls.admin = User.objects.create_superuser("adm_prev", "a@example.com", "pw-12345-x")

    def test_preview_matches_calculation(self):
        s = services.find_system("PROMAT", 1, 1)
        c = s.components.filter(method=calc.AREA).select_related("material").first()
        p = services.formula_preview(c)
        self.assertEqual(p["used"], ["層數", "涵蓋量", "損耗"])
        self.assertEqual(p["values"]["涵蓋量"], c.material.coverage)
        line = next(l for l in services.calculate(s).lines if l.item_no == c.item_no and l.description == c.description)
        self.assertEqual(calc.round_qty(p["qty"]), line.qty)

    def test_admin_page_shows_columns(self):
        self.client.force_login(self.admin)
        s = services.find_system("PROMAT", 1, 1)
        resp = self.client.get(reverse("admin:estimator_firesystem_change", args=[s.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "公式用到的數值")
        self.assertContains(resp, "試算每 m² 用量")
        self.assertContains(resp, "材料數據")


# ---------- 登入失敗次數限制 ----------

@override_settings(FB_DEFAULT_LANGUAGE="zh-hant", FB_LOGIN_MAX_FAILURES=5, FB_LOGIN_LOCK_MINUTES=15)
class LoginLockoutTests(TestCase):
    """同一帳戶錯 5 次 → 鎖定 15 分鐘；鎖定期間密碼正確也不能登入；成功登入清除紀錄。"""

    pw = "Correct-Horse-42"

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user("lock_user", password=cls.pw)
        cls.staff = User.objects.create_user("lock_admin", password=cls.pw, is_staff=True, is_superuser=True)

    def _post(self, username, password, url=None):
        return self.client.post(url or reverse("login"), {"username": username, "password": password})

    def _fail(self, username, times):
        for _ in range(times):
            self._post(username, "wrong-password")

    def test_locked_after_five_failures(self):
        from .models import LoginFailure
        self._fail("lock_user", 4)
        self.assertEqual(self._post("lock_user", self.pw).status_code, 302)     # 4 次未鎖定，可以登入
        self.assertFalse(LoginFailure.objects.filter(username="lock_user").exists())   # 成功登入清除紀錄
        self.client.logout()
        self._fail("lock_user", 5)
        resp = self._post("lock_user", self.pw)                                  # 密碼正確也不行
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "帳戶暫時鎖定")
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertFalse(self.client.login(username="lock_user", password=self.pw))
        self.assertEqual(LoginFailure.objects.filter(username="lock_user").count(), 5)   # 鎖定期間不再記錄

    def test_unlocked_after_waiting_or_by_admin(self):
        from datetime import timedelta
        from django.utils import timezone
        from .models import LoginFailure
        self._fail("lock_user", 5)
        LoginFailure.objects.update(created_at=timezone.now() - timedelta(minutes=16))
        self.assertEqual(self._post("lock_user", self.pw).status_code, 302)     # 15 分鐘後自動解鎖
        self.client.logout()
        self._fail("lock_user", 5)
        LoginFailure.objects.filter(username="lock_user").delete()               # 管理員刪除紀錄 = 解鎖
        self.assertEqual(self._post("lock_user", self.pw).status_code, 302)

    def test_username_case_and_other_users(self):
        self._fail("LOCK_USER", 5)
        self.assertContains(self._post("lock_user", self.pw), "帳戶暫時鎖定")
        self.assertEqual(self._post("lock_admin", self.pw).status_code, 302)    # 其他帳戶不受影響

    def test_admin_login_also_locked(self):
        self._fail("lock_admin", 5)
        resp = self._post("lock_admin", self.pw, url=reverse("admin:login"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "帳戶暫時鎖定")

    def test_failure_admin_page(self):
        self._fail("lock_user", 2)
        self.client.force_login(self.staff)
        resp = self.client.get(reverse("admin:estimator_loginfailure_changelist"))
        self.assertContains(resp, "lock_user")

    def test_real_ip_recorded(self):
        """經 Windows Caddy 連入：記錄 X-Forwarded-For 的第一個 IP（同事的真正 IP）。"""
        from .models import LoginFailure
        self.client.post(reverse("login"), {"username": "lock_user", "password": "wrong"},
                         HTTP_X_FORWARDED_FOR="192.168.0.35, 172.18.0.1")
        self.assertEqual(LoginFailure.objects.get(username="lock_user").ip, "192.168.0.35")


# ---------- 安全事件紀錄 ----------

@override_settings(FB_DEFAULT_LANGUAGE="zh-hant", FB_LOGIN_MAX_FAILURES=5, FB_LOGIN_LOCK_MINUTES=15)
class SecurityEventTests(TestCase):
    pw = "Correct-Horse-42"

    @classmethod
    def setUpTestData(cls):
        cls.viewer = User.objects.create_user("sec_viewer", password=cls.pw)
        cls.admin = User.objects.create_user("sec_admin", password=cls.pw, is_staff=True, is_superuser=True)

    def _events(self, kind):
        from .models import SecurityEvent
        return SecurityEvent.objects.filter(kind=kind)

    def test_csrf_failure_recorded_with_origin(self):
        from django.test import Client
        c = Client(enforce_csrf_checks=True)
        resp = c.post(reverse("login"), {"username": "sec_viewer", "password": self.pw},
                      HTTP_ORIGIN="http://abc-offer.com", HTTP_X_FORWARDED_FOR="192.168.0.77")
        self.assertEqual(resp.status_code, 403)
        e = self._events("csrf").get()
        self.assertEqual(e.origin, "http://abc-offer.com")
        self.assertEqual(e.ip, "192.168.0.77")
        self.assertEqual(e.method, "POST")
        self.assertTrue(e.detail)                                    # Django 的拒絕原因
        c.post(reverse("login"), {"username": "x"}, HTTP_ORIGIN="http://abc-offer.com",
               HTTP_X_FORWARDED_FOR="192.168.0.77")
        self.assertEqual(self._events("csrf").count(), 1)            # 1 分鐘內重複只記一次

    def test_disallowed_host_recorded(self):
        resp = self.client.get("/accounts/login/", HTTP_HOST="evil.example")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("evil.example", self._events("host").get().detail)

    def test_permission_denied_recorded(self):
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(reverse("price_list")).status_code, 403)
        e = self._events("denied").get()
        self.assertEqual(e.username, "sec_viewer")
        self.assertEqual(e.path, reverse("price_list"))

    def test_lock_recorded(self):
        for _ in range(5):
            self.client.post(reverse("login"), {"username": "sec_viewer", "password": "wrong"})
        self.assertEqual(self._events("locked").get().username, "sec_viewer")
        self.client.post(reverse("login"), {"username": "sec_viewer", "password": self.pw})
        self.assertEqual(self._events("locked_try").get().username, "sec_viewer")

    def test_normal_use_records_nothing(self):
        from .models import SecurityEvent
        self.client.post(reverse("login"), {"username": "sec_viewer", "password": self.pw})
        self.client.get(reverse("calculator"))
        self.assertFalse(SecurityEvent.objects.exists())

    def test_admin_page(self):
        self.client.force_login(self.viewer)
        self.client.get(reverse("price_list"))
        self.client.force_login(self.admin)
        resp = self.client.get(reverse("admin:estimator_securityevent_changelist"))
        self.assertContains(resp, "sec_viewer")
        self.assertContains(resp, "權限不足")


# ---------- 使用紀錄 ----------

@override_settings(FB_DEFAULT_LANGUAGE="zh-hant")
class ActivityLogTests(TestCase):
    pw = "Correct-Horse-42"

    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)
        cls.viewer = User.objects.create_user("act_viewer", password=cls.pw)
        cls.manager = User.objects.create_user("act_manager", password=cls.pw)
        cls.manager.groups.add(Group.objects.get(name="價錢管理員"))
        cls.admin = User.objects.create_user("act_admin", password=cls.pw, is_staff=True, is_superuser=True)

    def _logs(self, action):
        from .models import ActivityLog
        return ActivityLog.objects.filter(action=action)

    def test_login_logout_and_failure(self):
        ip = {"HTTP_X_FORWARDED_FOR": "192.168.0.35"}
        self.client.post(reverse("login"), {"username": "act_viewer", "password": "wrong"}, **ip)
        failed = self._logs("login_failed").get()
        self.assertEqual((failed.username, failed.ip), ("act_viewer", "192.168.0.35"))
        self.assertNotIn("wrong", failed.detail)                          # 密碼不會被記錄
        self.client.post(reverse("login"), {"username": "act_viewer", "password": self.pw}, **ip)
        self.assertEqual(self._logs("login").get().ip, "192.168.0.35")
        self.client.post(reverse("logout"), **ip)
        self.assertEqual(self._logs("logout").get().username, "act_viewer")

    def test_calculation_recorded_but_not_plain_page(self):
        self.client.force_login(self.viewer)
        self.client.get(reverse("calculator"))
        self.assertFalse(self._logs("calc").exists())                     # 只打開頁面：不記錄
        self.client.get(reverse("calculator"), {"brand": "PROMAT", "system_type": "1", "hours": "2", "area": "10"})
        log = self._logs("calc").get()
        self.assertEqual(log.username, "act_viewer")
        self.assertIn("area=10", log.detail)

    def test_price_view_recorded(self):
        self.client.force_login(self.manager)
        self.client.get(reverse("price_list"))
        log = self._logs("view_price").get()
        self.assertEqual((log.username, log.status), ("act_manager", 200))

    def test_export_recorded(self):
        self.client.force_login(self.viewer)
        self.client.get(reverse("calculator_export"), {"brand": "PROMAT", "system_type": "1", "hours": "2"})
        self.assertTrue(self._logs("export").filter(username="act_viewer").exists())

    def test_admin_change_recorded(self):
        from django.contrib.admin.models import CHANGE, LogEntry
        from django.contrib.contenttypes.models import ContentType
        m = Material.objects.first()
        LogEntry.objects.create(user=self.admin, content_type=ContentType.objects.get_for_model(Material),
                                object_id=str(m.pk), object_repr=str(m), action_flag=CHANGE,
                                change_message="[]")
        log = self._logs("admin_change").get()
        self.assertEqual(log.username, "act_admin")
        self.assertIn(str(m), log.detail)

    def test_admin_page_and_csv(self):
        self.client.force_login(self.viewer)
        self.client.get(reverse("price_list"))
        self.client.force_login(self.admin)
        resp = self.client.get(reverse("admin:estimator_activitylog_changelist"))
        self.assertContains(resp, "act_viewer")
        from .models import ActivityLog
        ids = list(ActivityLog.objects.values_list("pk", flat=True))
        resp = self.client.post(reverse("admin:estimator_activitylog_changelist"),
                                {"action": "export_csv", "_selected_action": ids})
        self.assertEqual(resp["Content-Type"], "text/csv; charset=utf-8")
        self.assertIn("act_viewer", resp.content.decode("utf-8"))


# ---------- Ceiling Membrane（按 RHS 跨度揀 RHS、同高槽鐵、頂帽槽） ----------

class MembranePickTests(TestCase):
    """membrane.py：不依賴數據庫的揀選邏輯。"""

    @staticmethod
    def _m(code, spec, coverage="6"):
        from types import SimpleNamespace
        return SimpleNamespace(code=code, spec=spec, coverage=Decimal(coverage))

    def test_parse_box_and_reject_channel_spec(self):
        from .membrane import parse_box
        s = parse_box("101×67×3.0mm × 6m")
        self.assertEqual((s.depth, s.width, s.thickness), (Decimal("101"), Decimal("67"), Decimal("3.0")))
        self.assertIsNone(parse_box("50×101×50×0.6mm × 8尺"))     # 槽鐵的格式不當作 RHS
        self.assertIsNone(parse_box("沒有尺寸"))

    def test_rule_for_span(self):
        from .membrane import SpanRule, rule_for, span_options
        rules = [SpanRule(3500, 20500, Decimal("101"), Decimal("43"), Decimal("3")),
                 SpanRule(4000, 27400, Decimal("101"), Decimal("67"), Decimal("3"))]
        self.assertEqual(rule_for(rules, 3500).max_span_mm, 3500)
        self.assertEqual(rule_for(rules, 3600).max_span_mm, 4000)     # 跨度上限 ≥ 跨度的最小一行
        self.assertIsNone(rule_for(rules, 4500))
        self.assertEqual(span_options(rules), [3500, 4000])

    def test_pick_rhs_lightest_that_fits(self):
        from .membrane import SpanRule, pick_rhs
        rule = SpanRule(4000, 27400, Decimal("101"), Decimal("67"), Decimal("3"))
        pool = [self._m("A", "101×43×3.0mm"),          # 太窄
                self._m("B", "150×100×3.0mm"),         # 合用但較重
                self._m("C", "101×67×3.0mm"),          # 合用、最輕
                self._m("D", "101×67×2.5mm")]          # 太薄
        self.assertEqual(pick_rhs(rule, pool).code, "C")
        self.assertIsNone(pick_rhs(rule, pool[:1]))

    def test_pick_channel_same_depth_and_minimum(self):
        from .membrane import pick_channel
        from .partition import parse_channel
        minimum = parse_channel("50×101×50×0.6mm")
        pool = [self._m("CH-50", "30×50×30×0.6mm"), self._m("CH-101", "50×101×50×0.6mm"),
                self._m("CH-125", "50×125×50×0.6mm"), self._m("CH-150-thin", "50×150×50×0.5mm")]
        self.assertEqual(pick_channel(Decimal("101"), minimum, pool).code, "CH-101")
        self.assertEqual(pick_channel(Decimal("125"), minimum, pool).code, "CH-125")
        self.assertIsNone(pick_channel(Decimal("150"), minimum, pool))     # 0.5mm 比設定的 0.6mm 薄

    def test_pick_tophat(self):
        from .membrane import SpanRule, pick_tophat
        rule = SpanRule(4500, 84000, Decimal("200"), Decimal("82"), Decimal("3"))
        pool = [self._m("T1", "200×82×1.0mm"), self._m("T2", "200×82×1.2mm"), self._m("T3", "150×99×1.2mm")]
        self.assertEqual(pick_tophat(rule, Decimal("1.2"), pool).code, "T2")


@override_settings(FB_DEFAULT_LANGUAGE="zh-hant")   # 這組測試檢查中文文字
class CeilingMembraneTests(TestCase):
    """SIRIM 2023FE0315 System 1–3：seed_data 建立系統、材料（不設價錢）和 RHS 表；計價按跨度。"""

    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)
        cls.user = User.objects.create_user("cm_est", password="pw-12345-x")
        cls.user.groups.add(Group.objects.get(name="估價員"))
        cls.admin = User.objects.create_superuser("cm_boss", password="pw-12345-x")

    def _calc(self, system_type, span):
        s = FireSystem.objects.get(system_type=system_type)
        part, err = services.parse_partition(s, str(span), None)
        self.assertEqual(err, "")
        return services.calculate(s, part=part)

    @staticmethod
    def _line(r, description):
        return next(l for l in r.lines if l.description == description)

    def test_systems_and_tables_created(self):
        s1, s2, s3 = (FireSystem.objects.get(system_type=t) for t in (5, 6, 7))
        self.assertEqual((s1.fire_rating_hours, s2.fire_rating_hours, s3.fire_rating_hours), (2, 2, 4))
        self.assertTrue(all(s.is_membrane for s in (s1, s2, s3)))
        self.assertEqual(s1.span_options(), [3500, 4000, 4500, 5000, 5500, 6000])
        self.assertEqual(s3.span_rules.get(max_span_mm=6000).min_z_mm3, 175000)
        self.assertEqual(Material.objects.filter(category="RHS").count(), 12)
        self.assertFalse(MaterialPrice.objects.filter(material__category__in=["RHS", "TOPHAT"]).exists())

    def test_seed_twice_no_duplicates(self):
        n_mat, n_sys = Material.objects.count(), FireSystem.objects.count()
        call_command("seed_data", verbosity=0)
        self.assertEqual((Material.objects.count(), FireSystem.objects.count()), (n_mat, n_sys))

    def test_system_1_span_4000(self):
        r = self._calc(5, 4000)
        self.assertIn("跨度 4 m", r.label)
        self.assertIn("101×67×3.0mm", r.rhs)
        rhs = self._line(r, "RHS 方通")
        self.assertEqual(rhs.code, "RHS-101x67x3.0")
        self.assertEqual(rhs.qty, Decimal("0.1503"))                  # 1 ÷ 1.22 × 1.1 ÷ 6
        self.assertIn("Z ≥ 27400", rhs.note)
        side = self._line(r, "RHS 兩邊槽鐵")
        self.assertEqual(side.code, "CH-50x101x50x0.6")               # 與 RHS 同高
        self.assertEqual(side.qty, Decimal("0.7390"))                 # 1.6393 × 1.1 ÷ 2.44
        self.assertEqual(self._line(r, "RHS 端板").qty, Decimal("0.4098"))     # 2 ÷ 1.22 ÷ 4
        self.assertEqual(self._line(r, "M10 膨脹螺栓（端板）").qty, Decimal("0.8197"))
        self.assertEqual(self._line(r, "M12 膨脹螺栓（端板）").qty, Decimal("0"))
        self.assertIsNone(self._line(r, "周邊槽鐵").qty)               # 按現場周長：待定
        self.assertEqual(self._line(r, "蓋縫板條").qty, Decimal("0.1817"))     # 0.1652 × 1.1

    def test_system_1_long_span_uses_m12(self):
        r = self._calc(5, 5500)
        self.assertEqual(self._line(r, "RHS 方通").code, "RHS-150x93x3.0")
        self.assertEqual(self._line(r, "RHS 兩邊槽鐵").code, "CH-50x150x50x0.6")
        self.assertEqual(self._line(r, "M10 膨脹螺栓（端板）").qty, Decimal("0"))
        self.assertEqual(self._line(r, "M12 膨脹螺栓（端板）").qty, Decimal("0.5961"))

    def test_system_2_has_no_cover_strip(self):
        r = self._calc(6, 3500)
        self.assertFalse(any(l.description == "蓋縫板條" for l in r.lines))
        self.assertEqual(self._line(r, "PROMATECT-H 板").qty, Decimal("0.7390"))   # 2 層 9mm

    def test_system_3_tophat_and_m12_over_4m(self):
        r = self._calc(7, 4500)
        self.assertEqual(self._line(r, "RHS 方通").code, "RHS-200x82x3.0")
        self.assertEqual(self._line(r, "頂帽槽").code, "TH-200x82x1.2")
        self.assertEqual(self._line(r, "橫槽").code, "CH-50x200x50x1.2")          # 1.2mm（System 3）
        self.assertFalse(any(l.description == "RHS 兩邊槽鐵" for l in r.lines))
        self.assertEqual(self._line(r, "M10 膨脹螺栓（端板）").qty, Decimal("0"))
        self.assertEqual(self._line(r, "M12 膨脹螺栓（端板）").qty, Decimal("0.7286"))   # 4 ÷ 1.22 ÷ 4.5

    def test_no_suitable_rhs_is_pending(self):
        # 4.5mm 厚的 RHS 全部停用（200×143×4.5 也合用 Table 1 的 6m 跨度）
        Material.objects.filter(code__in=["RHS-150x76x4.5", "RHS-200x143x4.5"]).update(active=False)
        r = self._calc(5, 6000)
        rhs = self._line(r, "RHS 方通")
        self.assertEqual(rhs.material, "未有合用的 RHS")
        self.assertIsNone(rhs.qty)
        self.assertEqual(rhs.code, "")
        self.assertIn("報告最少要：150×76×4.5mm", rhs.note)
        self.assertEqual(r.rhs, "")

    def test_parse_span_errors(self):
        s = FireSystem.objects.get(system_type=5)
        self.assertEqual(services.parse_partition(s, "", None)[1], "請選擇跨度。")
        self.assertEqual(services.parse_partition(s, "3000", None)[1], "跨度不在這個系統的選項內，請重新選擇。")

    def test_calculator_page(self):
        self.client.force_login(self.user)
        params = {"brand": "PROMAT", "system_type": "5", "hours": "2", "height": "4000"}
        resp = self.client.get(reverse("calculator"), params)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("跨度 4 m", resp.context["result"].label)
        self.assertContains(resp, "RHS 方通 101×67×3.0mm")
        self.assertEqual(resp.context["span_choices"]["PROMAT"]["5"]["2"][0], 3500)
        resp = self.client.get(reverse("calculator"), {**params, "height": ""})
        self.assertContains(resp, "請選擇跨度。")

    def test_hidden_system_not_in_type_menu(self):
        self.client.force_login(self.user)
        FireSystem.objects.filter(system_type=6).update(active=False)
        resp = self.client.get(reverse("calculator"))
        types = [v for v, _ in resp.context["types"]]
        self.assertIn(5, types)
        self.assertNotIn(6, types)
        self.assertNotIn("6", resp.context["span_choices"].get("PROMAT", {}))

    def test_admin_hide_and_show_actions(self):
        from django.contrib.admin.models import LogEntry
        self.client.force_login(self.admin)
        s = FireSystem.objects.get(system_type=7)
        url = reverse("admin:estimator_firesystem_changelist")
        self.client.post(url, {"action": "hide_systems", "_selected_action": [s.pk]})
        s.refresh_from_db()
        self.assertFalse(s.active)
        self.assertTrue(LogEntry.objects.filter(object_id=str(s.pk)).exists())
        self.client.post(url, {"action": "show_systems", "_selected_action": [s.pk]})
        s.refresh_from_db()
        self.assertTrue(s.active)
        resp = self.client.get(reverse("admin:estimator_firesystem_change", args=[s.pk]))
        self.assertContains(resp, "RHS 表")

    def test_export_has_span_and_rhs(self):
        from io import BytesIO
        from openpyxl import load_workbook
        self.client.force_login(self.user)
        resp = self.client.get(reverse("calculator_export"),
                               {"brand": "PROMAT", "system_type": "7", "hours": "4", "height": "5000"})
        self.assertEqual(resp.status_code, 200)
        self.assertIn("-span5000-", resp["Content-Disposition"])
        ws = load_workbook(BytesIO(resp.content)).active
        values = [c for row in ws.iter_rows(values_only=True) for c in row if c]
        self.assertIn("5000 mm", values)
        self.assertTrue(any(isinstance(v, str) and "200×122×3.0mm" in v for v in values))

    def test_span_variable_only_for_membrane(self):
        from django.core.exceptions import ValidationError
        from . import formula
        self.assertEqual(formula.validate("2 / 跨度", allow_span=False), "只有 Ceiling Membrane 系統才可以用「跨度」。")
        self.assertEqual(formula.validate("2 / span"), "")
        c = FireSystem.objects.get(brand="PROMAT", system_type=1, fire_rating_hours=2).components.first()
        c.formula = "2 / 跨度"
        with self.assertRaises(ValidationError):
            c.clean()
        m = FireSystem.objects.get(system_type=5).components.get(description="RHS 端板")
        m.clean()                                         # Ceiling Membrane 可以用

    def test_history_rerun_link_keeps_span(self):
        from history.models import CalcRecord
        rec = CalcRecord(brand="PROMAT", system_type=5, fire_rating_hours=2, options={"height": 4000, "stress": None})
        self.assertIn("height=4000", rec.calculator_query())
        self.assertNotIn("stress", rec.calculator_query())


@override_settings(FB_DEFAULT_LANGUAGE="zh-hant")   # 這組測試檢查中文文字
class DurasteelTests(TestCase):
    """R22M15-1A：seed_data 建立 Durasteel Ceiling、Gas Pipe（1 / 2 / 4 小時）和所需材料（不設價錢）。"""

    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)
        cls.user = User.objects.create_user("ds_est", password="pw-12345-x")
        cls.user.groups.add(Group.objects.get(name="估價員"))

    def _calc(self, system_type, hours, area=None):
        s = FireSystem.objects.get(brand="DURASTEEL", system_type=system_type, fire_rating_hours=hours)
        return services.calculate(s, area=area)

    @staticmethod
    def _line(r, description):
        return next(l for l in r.lines if l.description == description)

    def test_systems_created(self):
        ds = FireSystem.objects.filter(brand="DURASTEEL")
        self.assertEqual(sorted(ds.values_list("system_type", "fire_rating_hours")),
                         [(1, 1), (1, 2), (1, 4), (3, 1), (3, 2), (3, 4)])
        self.assertTrue(all(s.report_no == "R22M15-1A" for s in ds))
        self.assertEqual(ds.get(system_type=1, fire_rating_hours=4).frr_label, "-/240/240")
        self.assertFalse(MaterialPrice.objects.filter(material__code__in=["AG-50x50x3.0", "FX-M5.5-SCREW"]).exists())

    def test_seed_twice_no_duplicates(self):
        n_mat, n_sys = Material.objects.count(), FireSystem.objects.count()
        call_command("seed_data", verbosity=0)
        self.assertEqual((Material.objects.count(), FireSystem.objects.count()), (n_mat, n_sys))

    def test_existing_board_kept(self):
        # 已用 Excel 匯入的 DURA-6.0 不會被覆蓋
        Material.objects.filter(code="DURA-6.0").update(name="已修改")
        call_command("seed_data", verbosity=0)
        self.assertEqual(Material.objects.get(code="DURA-6.0").name, "已修改")

    def test_gas_pipe_matches_hand_drawing(self):
        # 手稿：400×400、10m 長 = 16 m² 板，四角角鐵 40m
        r = self._calc(3, 2, area=Decimal("16"))
        corners = self._line(r, "G.I. 角鐵（四角）")
        self.assertEqual(corners.qty, Decimal("1.1270"))                      # 2.5 × 1.1 ÷ 2.44
        self.assertAlmostEqual(corners.qty_exact * 16 * Decimal("2.44") / Decimal("1.1"), Decimal("40"), places=6)
        self.assertEqual(self._line(r, "吊桿").code, "FX-M8-ROD")
        self.assertEqual(self._line(r, "吊桿").qty, Decimal("1.0417"))
        self.assertEqual(self._line(r, "岩棉").code, "RW-140-40")
        self.assertEqual(self._line(r, "岩棉").qty, Decimal("3.0556"))       # 2 層 × 1.1 ÷ 0.72
        self.assertEqual(self._line(r, "安裝人工").code, "LB-ENCL-2-G")

    def test_ceiling_one_metre_wide(self):
        r = self._calc(1, 1)
        self.assertEqual(self._line(r, "Durasteel 板").qty, Decimal("0.3819"))     # 1.1 ÷ 2.88
        self.assertEqual(self._line(r, "連牆角鐵").qty, Decimal("0.9016"))         # 2.0 × 1.1 ÷ 2.44
        self.assertEqual(self._line(r, "吊桿").qty, Decimal("0"))                  # 闊 1m 不用吊桿
        self.assertEqual(self._line(r, "吊桿").code, "FX-M10-ROD")
        self.assertEqual(self._line(r, "岩棉").qty, Decimal("1.5278"))             # 1 層 50mm
        self.assertEqual(self._line(r, "M10 膨脹螺栓").qty, Decimal("4.0"))

    def test_four_hours(self):
        r = self._calc(1, 4)
        self.assertEqual(self._line(r, "岩棉").code, "RW-140-50")
        self.assertEqual(self._line(r, "吊桿").code, "FX-M12-ROD")
        self.assertIn("請確認", self._line(r, "吊桿").note)
        self.assertEqual(self._calc(3, 4).lines[4].code, "FX-M10-ROD")

    def test_angle_length_follows_coverage(self):
        # 供應商角鐵改為 6m：每 m² 支數自動減少
        Material.objects.filter(code="AG-50x50x3.0").update(coverage=Decimal("6"))
        r = self._calc(3, 2)
        self.assertEqual(self._line(r, "G.I. 角鐵（四角）").qty, Decimal("0.4583"))   # 2.5 × 1.1 ÷ 6

    def test_calculator_page(self):
        self.client.force_login(self.user)
        resp = self.client.get(reverse("calculator"),
                               {"brand": "DURASTEEL", "system_type": "3", "hours": "2", "area": "16"})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "G.I. 角鐵 50×50×3.0mm")
        self.assertIn("DURASTEEL", resp.context["availability"])
