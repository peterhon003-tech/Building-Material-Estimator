"""Durasteel Enclosure。"""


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
class DurasteelTests(TestCase):
    """R22M15-1A：seed_data 建立 Durasteel Ceiling、Gas Pipe（1 / 2 / 4 小時）和所需材料（不設價錢）。"""

    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)
        cls.user = User.objects.create_user("ds_est", password="pw-12345-x")
        cls.user.groups.add(Group.objects.get(name="估價員"))

    def setUp(self):
        # 項目名稱用中文比對：其他測試可能留下英文，所以每個測試都切回中文
        lang = translation.override("zh-hant")
        lang.__enter__()
        self.addCleanup(lang.__exit__, None, None, None)

    def _calc(self, system_type, hours, area=None):
        s = FireSystem.objects.get(brand="DURASTEEL", system_type=system_type, fire_rating_hours=hours)
        return services.calculate(s, area=area)

    @staticmethod
    def _line(r, description):
        return next(l for l in r.lines if l.description == description)

    def test_systems_created(self):
        ds = FireSystem.objects.filter(brand="DURASTEEL").exclude(system_type=8)   # 風管見 test_durasteel_vent_duct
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
