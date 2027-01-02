"""PROMATECT-H 風管（FSRG 2024/004/001）。"""
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import translation

from .. import formula, services, vent_duct
from ..models import FireSystem, Material, MaterialPrice, SystemComponent
from ..seeds.vent_duct import quantities, rates

SIZES = [(w, h) for w in vent_duct.WIDTHS for h in vent_duct.HEIGHTS]


class VentDuctGeometryTests(SimpleTestCase):
    """手稿 10m 長的計算（修正後）。"""

    def assertNear(self, a, b):
        self.assertAlmostEqual(a, b, places=2)

    def test_range_a_1220(self):
        q = quantities(1.22, 1.22, 2)
        self.assertNear(q["board"], 48.8)
        self.assertNear(q["angle"], 40)
        self.assertNear(q["channel"], 40.0)          # 鋼槽框每 1220：10 ÷ 1.22 × 4.88
        self.assertNear(q["cover_strip"], 4.0)        # 接口每 1220（不是 2440）
        self.assertNear(q["sealant"], 89.76)          # 40 + 2 × 4.88 + 40
        self.assertNear(q["wool"], 52.8)              # 板外尺寸
        self.assertNear(q["corner_screws"], 400)
        self.assertNear(q["mesh"], 54.8)
        self.assertEqual(q["long_lines"], 0)

    def test_range_b_and_c_long_joints(self):
        b = quantities(2.44, 1.22, 2)
        self.assertEqual(b["long_lines"], 2)          # 頂、底各一條
        self.assertNear(b["channel"], 80.0)           # 60 + 20
        self.assertNear(b["cover_strip"], 8.0)
        self.assertNear(b["sealant"], 134.64)
        self.assertNear(quantities(3.66, 1.22, 2)["channel"], 120.0)

    def test_taller_duct_adds_side_joints(self):
        self.assertEqual(vent_duct.long_joints(2440, 2440), 4)       # 頂底 2 + 兩側 2
        self.assertEqual(vent_duct.long_joints(1220, 2440), 2)
        self.assertEqual(vent_duct.long_joints(3660, 2440), 6)

    def test_four_hours_only_wool_mesh_bearer_change(self):
        two, four = quantities(2.44, 1.22, 2), quantities(2.44, 1.22, 4)
        self.assertNear(four["wool"], 158.4)
        self.assertNear(four["mesh"], 83.2)
        for key in ("board", "channel", "cover_strip", "sealant", "steel_screws", "rods"):
            self.assertEqual(two[key], four[key])

    def test_range_text(self):
        self.assertEqual([vent_duct.range_text(w, vent_duct.WIDTHS) for w in vent_duct.WIDTHS],
                         ["≤1220", "1221–2440", "2441–3660"])

    def test_duct_variables_only_for_vent_duct(self):
        self.assertEqual(formula.validate("4 / 周長", allow_duct=False), "只有 Vent Duct 系統才可以用「周長」。")
        self.assertEqual(formula.validate("4 / perimeter + duct_width"), "")
        self.assertEqual(formula.validate("风管高 * 2"), "")                       # 簡體


@override_settings(FB_DEFAULT_LANGUAGE="zh-hant")
class VentDuctSeedTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)
        cls.user = User.objects.create_user("vd_est", password="pw-12345-x")
        cls.user.groups.add(Group.objects.get(name="估價員"))

    def setUp(self):
        lang = translation.override("zh-hant")
        lang.__enter__()
        self.addCleanup(lang.__exit__, None, None, None)

    @staticmethod
    def _system(hours):
        return FireSystem.objects.get(brand="PROMAT", system_type=8, fire_rating_hours=hours)

    def _calc(self, hours, width, height, area=None):
        part, error = services.parse_partition(self._system(hours), str(height), str(width))
        self.assertEqual(error, "")
        return services.calculate(self._system(hours), area=area, part=part)

    @staticmethod
    def _line(r, description):
        return next(l for l in r.lines if l.description == description)

    def test_two_systems_created(self):
        ducts = FireSystem.objects.filter(brand="PROMAT", system_type=8)
        self.assertEqual(sorted(ducts.values_list("fire_rating_hours", flat=True)), [2, 4])
        self.assertTrue(all(s.report_no == "FSRG 2024/004/001" for s in ducts))
        self.assertFalse(MaterialPrice.objects.filter(
            material__code__in=["CH-50x30x1.2", "MESH-WIRE", "SL-PROMASEAL-AC"]).exists())

    def test_seed_twice_no_duplicates(self):
        n_mat, n_sys = Material.objects.count(), FireSystem.objects.count()
        call_command("seed_data", verbosity=0)
        self.assertEqual((Material.objects.count(), FireSystem.objects.count()), (n_mat, n_sys))

    def test_formulas_match_calculation_sheet(self):
        # 每個尺寸、每個耐火時間：系統的每 m² 用量 = 計算書的每 m² 數量 × (1 + 損耗) ÷ 涵蓋量
        names = {"封口條": "cover_strip", "G.I. 角鐵（四角）": "angle", "G.I. 鋼槽（框及格網）": "channel",
                 "M4 × 45mm 角位螺絲": "corner_screws", "M4 自攻螺絲（板鎖鋼槽）": "steel_screws",
                 "M4 自攻螺絲（封口條）": "strip_screws", "PROMASEAL 防火膠": "sealant", "岩棉": "wool",
                 "岩棉釘連墊圈": "wool_pins", "鐵絲網": "mesh", "吊桿": "rods", "吊架承托角鐵": "bearer",
                 "膨脹螺栓（吊桿）": "anchors"}
        for hours in (2, 4):
            comps = {c.description: c for c in self._system(hours).components.select_related("material")}
            for w, h in SIZES:
                r = self._calc(hours, w, h)
                expected = rates(w / 1000, h / 1000, hours)
                for name, key in names.items():
                    c = comps[name]
                    want = Decimal(str(expected[key])) * (1 + c.wastage_pct / 100) / c.material.coverage
                    got = self._line(r, name).qty_exact
                    self.assertAlmostEqual(got, want, places=6, msg=f"{hours}h {w}×{h} {name}")

    def test_hours_and_materials(self):
        r = self._calc(4, 3660, 2440)
        self.assertEqual(self._line(r, "吊桿").code, "FX-M12-ROD")
        self.assertIn("2 層", self._line(r, "岩棉").note)
        self.assertEqual(self._line(r, "安裝人工").code, "LB-DUCT-4")
        self.assertEqual(self._line(self._calc(2, 1220, 1220), "PROMATECT-H 板").code, "PTH-25")

    def test_size_required_and_limited(self):
        s = self._system(2)
        part, error = services.parse_partition(s, "", "")
        self.assertIsNone(part)
        self.assertIn("請選擇", error)
        self.assertIn("超出", services.parse_partition(s, "3000", "1220")[1])    # 高 3000
        self.assertIn("超出", services.parse_partition(s, "1220", "4880")[1])    # 闊 4880
        part, _ = services.parse_partition(s, "1220", "2440")
        self.assertEqual(part.label(), "闊 1221–2440 mm × 高 ≤1220 mm")

    def test_duct_variables_rejected_in_other_systems(self):
        other = FireSystem.objects.filter(brand="DURASTEEL").exclude(system_type=8).first()
        c = SystemComponent(system=other, item_no=99, description="x", material=Material.objects.first(),
                            method="FIXED", formula="4 / 周長")
        with self.assertRaises(ValidationError):
            c.clean()

    def test_calculator_page(self):
        self.client.force_login(self.user)
        url = reverse("calculator")
        resp = self.client.get(url, {"brand": "PROMAT", "system_type": "8", "hours": "2",
                                     "stress": "2440", "height": "1220", "area": "73.2"})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "闊 1221–2440 mm × 高 ≤1220 mm")
        self.assertContains(resp, "G.I. 槽鐵 50×30×1.2mm")
        resp = self.client.get(url, {"brand": "PROMAT", "system_type": "8", "hours": "2"})
        self.assertIsNone(resp.context["result"])
        self.assertTrue(resp.context["partition_error"])
