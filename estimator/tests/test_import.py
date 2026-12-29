"""系統管理、Excel 匯入、材料修改紀錄。"""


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
        # 用 seed_data 沒有的編號（DURA-9.5 現已由 Durasteel 風管建立）
        self._set_row(ws, r + 1, 動作="新增", 編號="DURA-12.5", 中文名稱="Durasteel Panel", 類別="板",
                      中文計價單位="張", 英文計價單位="panel", 每單位涵蓋量=2.88)
        result = self._upload(wb).context["result"]
        self.assertEqual([(row, "每單位涵蓋量" in msg) for row, msg in result.errors], [(r, True)])
        self.assertEqual([(c.code, c.values) for c in result.changes], [("PTH-09", {"unit_en": "pc"})])
        self.client.post(reverse("price_import_confirm"))
        pth = Material.objects.get(code="PTH-09")
        self.assertEqual((pth.unit, pth.unit_en), ("張", "pc"))
        self.assertEqual(Material.objects.get(code="AG-50x50x1.0").coverage, Decimal("2.4400"))
        dura = Material.objects.get(code="DURA-12.5")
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
        self._set_row(ws, rows["PTH-15"], 動作="停用")                          # 沒有系統使用
        self._set_row(ws, rows["PTH-09"], 動作="停用")                          # 2hr 系統使用中
        result = self._upload(wb).context["result"]
        self.assertEqual([d.code for d in result.deactivate], ["PTH-15"])
        self.assertEqual([row for row, _ in result.errors], [rows["PTH-09"]])
        self.client.post(reverse("price_import_confirm"))
        self.assertFalse(Material.objects.get(code="PTH-15").active)
        self.assertTrue(Material.objects.get(code="PTH-09").active)
        self.assertNotIn("PTH-15", self._rows(self._sheet()[1]))               # 範本不再列出
        self.assertTrue(Material.objects.get(code="PTH-15").prices.exists())   # 紀錄保留

    def test_price_only_user_cannot_change_materials(self):
        from django.contrib.auth.models import Permission
        user = User.objects.create_user("price_only", password="pw-12345-x")
        user.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="estimator", codename__in=["view_materialprice", "add_materialprice"]))
        wb, ws = self._sheet(user)
        rows = self._rows(ws)
        self._set_row(ws, rows["AG-50x50x1.0"], 中文名稱="改名")
        self._set_row(ws, rows["PTH-15"], 動作="停用")
        self._set_row(ws, rows["PTH-09"], 新單價=380)
        r = self._blank_row(ws)
        self._set_row(ws, r, 動作="新增", 編號="NEW-9", 中文名稱="x", 類別="板", 中文計價單位="張", 每單位涵蓋量=1)
        result = self._upload(wb).context["result"]
        self.assertEqual((result.new, result.changes, result.deactivate), ([], [], []))
        self.assertEqual([p.code for p in result.valid], ["PTH-09"])
        self.assertEqual(len(result.errors), 3)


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
        ws.cell(rows["PTH-15"], C["動作"]).value = "停用"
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
        self.assertEqual(self._logs("PTH-15", source=MaterialLog.EXCEL)[0].action, MaterialLog.DEACTIVATED)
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
