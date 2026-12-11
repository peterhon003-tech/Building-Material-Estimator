"""計算、面積、單位、排序。"""


from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.conf import settings
from django.test import TestCase, override_settings
from django.urls import reverse

from .. import calc, services
from .. import price_import as importer
from ..models import FireSystem, ImportBatch, Material, MaterialLog, MaterialPrice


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


class NoRoundUnitTests(TestCase):
    """面積、長度、重量的單位不進位，例如人工的「平方米」。"""

    def test_area_units_not_rounded(self):
        for unit in ("m²", "m2", "sqm", "平方米"):
            self.assertEqual(calc.order_qty(Decimal("100.5"), unit), Decimal("100.5"), unit)

    def test_count_units_rounded_up(self):
        for unit in ("張", "支", "件", "粒", "pc"):
            self.assertEqual(calc.order_qty(Decimal("100.5"), unit), Decimal("101"), unit)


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
        from .. import sorting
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
