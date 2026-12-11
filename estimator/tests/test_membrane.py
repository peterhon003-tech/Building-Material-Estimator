"""Ceiling Membrane。"""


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


class MembranePickTests(TestCase):
    """membrane.py：不依賴數據庫的揀選邏輯。"""

    @staticmethod
    def _m(code, spec, coverage="6"):
        from types import SimpleNamespace
        return SimpleNamespace(code=code, spec=spec, coverage=Decimal(coverage))

    def test_parse_box_and_reject_channel_spec(self):
        from ..membrane import parse_box
        s = parse_box("101×67×3.0mm × 6m")
        self.assertEqual((s.depth, s.width, s.thickness), (Decimal("101"), Decimal("67"), Decimal("3.0")))
        self.assertIsNone(parse_box("50×101×50×0.6mm × 8尺"))     # 槽鐵的格式不當作 RHS
        self.assertIsNone(parse_box("沒有尺寸"))

    def test_rule_for_span(self):
        from ..membrane import SpanRule, rule_for, span_options
        rules = [SpanRule(3500, 20500, Decimal("101"), Decimal("43"), Decimal("3")),
                 SpanRule(4000, 27400, Decimal("101"), Decimal("67"), Decimal("3"))]
        self.assertEqual(rule_for(rules, 3500).max_span_mm, 3500)
        self.assertEqual(rule_for(rules, 3600).max_span_mm, 4000)     # 跨度上限 ≥ 跨度的最小一行
        self.assertIsNone(rule_for(rules, 4500))
        self.assertEqual(span_options(rules), [3500, 4000])

    def test_pick_rhs_lightest_that_fits(self):
        from ..membrane import SpanRule, pick_rhs
        rule = SpanRule(4000, 27400, Decimal("101"), Decimal("67"), Decimal("3"))
        pool = [self._m("A", "101×43×3.0mm"),          # 太窄
                self._m("B", "150×100×3.0mm"),         # 合用但較重
                self._m("C", "101×67×3.0mm"),          # 合用、最輕
                self._m("D", "101×67×2.5mm")]          # 太薄
        self.assertEqual(pick_rhs(rule, pool).code, "C")
        self.assertIsNone(pick_rhs(rule, pool[:1]))

    def test_pick_channel_same_depth_and_minimum(self):
        from ..membrane import pick_channel
        from ..partition import parse_channel
        minimum = parse_channel("50×101×50×0.6mm")
        pool = [self._m("CH-50", "30×50×30×0.6mm"), self._m("CH-101", "50×101×50×0.6mm"),
                self._m("CH-125", "50×125×50×0.6mm"), self._m("CH-150-thin", "50×150×50×0.5mm")]
        self.assertEqual(pick_channel(Decimal("101"), minimum, pool).code, "CH-101")
        self.assertEqual(pick_channel(Decimal("125"), minimum, pool).code, "CH-125")
        self.assertIsNone(pick_channel(Decimal("150"), minimum, pool))     # 0.5mm 比設定的 0.6mm 薄

    def test_pick_tophat(self):
        from ..membrane import SpanRule, pick_tophat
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
        from .. import formula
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
