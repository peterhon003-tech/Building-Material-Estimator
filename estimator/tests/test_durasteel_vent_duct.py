"""Durasteel 自承式風管（FSRG 2025/004/001）：尺寸範圍、火向 Duct A / B、配方公式。"""
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import translation

from .. import duct_supports, services, vent_duct
from ..models import FireSystem, Material, MaterialPrice
from ..seeds.durasteel_vent_duct import WOOL, quantities, rates

DS = vent_duct.DURASTEEL
SIZES = [(w, h) for w in vent_duct.widths(DS) for h in vent_duct.heights(DS)]

# 組件項目 → quantities() 的鍵；岩棉按火向
NAMES = {"鋼角鐵（四角）": "corner_angle", "鋼角鐵法蘭（風管段接口）": "flange_angle",
         "鋼扁鐵（風管段接口）": "joint_flat", "鋼扁鐵（縱向板接口）": "long_flat", "M5.5 自攻螺絲": "screws",
         "M8 螺栓連螺母（法蘭）": "bolts", "岩棉釘連墊圈": "pins", "吊桿": "rods", "膨脹螺栓（吊桿）": "anchors",
         "承托角鐵（吊架）": "bearer", "加固鋼槽（特大風管）": "channels"}


class DurasteelDuctGeometryTests(SimpleTestCase):
    def test_ranges(self):
        self.assertEqual(vent_duct.widths(DS), (1200, 1500, 2400, 3000, 4500, 6000, 9000, 12000, 15000))
        self.assertEqual(vent_duct.heights(DS), (1200, 2400, 3000))
        self.assertTrue(vent_duct.needs_side(DS))
        self.assertFalse(vent_duct.needs_side(vent_duct.PROMAT))
        self.assertEqual(vent_duct.widths(vent_duct.PROMAT), vent_duct.WIDTHS)       # Promat 不變

    def test_internal_rods(self):
        # §4.4：闊 >1500 中間加一支；>3000 兩支或以上，相距 ≤1500
        self.assertEqual([vent_duct.internal_rods(w) for w in (1200, 1500, 2400, 3000, 4500, 6000, 15000)],
                         [0, 0, 1, 1, 2, 3, 9])

    def test_channels(self):
        # 闊 ≤1500 不用；4500 闊：橫向 2 面 × 4.5 ÷ 1.5 = 6 m + 縱向 2 面 × 2 條 = 4 m（每 m 風管）
        self.assertEqual(quantities(1.5, 3.0, 4, "B")["channels"], 0)
        self.assertAlmostEqual(quantities(4.5, 2.4, 4, "B")["channels"], 10.0)
        self.assertAlmostEqual(quantities(2.4, 1.2, 1, "A")["channels"], 2 * 2.4 / 1.5 + 2)

    def test_rod_check_example(self):
        r = duct_supports.rod_check(4.5, 2.4, 4, "B")
        self.assertEqual((r["rods"], r["limit"], r["size"]), (4, 6, 27))
        self.assertAlmostEqual(r["parts"]["board"], 13.8 * 22.53, places=6)
        self.assertAlmostEqual(r["parts"]["channels"], 100.0, places=6)
        self.assertAlmostEqual(r["tension_n"], r["kg_per_m"] * 1.5 * 9.81 / 4, places=6)
        self.assertGreaterEqual(duct_supports.STRESS_AREA[27], r["need_mm2"])
        self.assertLess(duct_supports.STRESS_AREA[24], r["need_mm2"])
        self.assertEqual(duct_supports.rod_check(1.2, 1.2, 1, "A")["size"], 10)
        self.assertIsNone(duct_supports.rod_size("PROMAT", 2, "", 1220, 1220))
        self.assertIsNone(duct_supports.rod_size("DURASTEEL", 2, "", 1200, 1200))
        # 所有尺寸都揀得到（不超過 M36）
        for hours in (1, 2, 4):
            for side in ("A", "B"):
                for w, h in SIZES:
                    self.assertIsNotNone(duct_supports.rod_check(w / 1000, h / 1000, hours, side)["size"])

    def test_small_duct_flats(self):
        self.assertTrue(vent_duct.is_small(2400, 1200))
        self.assertFalse(vent_duct.is_small(3000, 1200))
        self.assertFalse(vent_duct.is_small(2400, 2400))
        q = quantities(2.4, 1.2, 2, "A")
        self.assertEqual(q["flange_angle"], 0)
        self.assertAlmostEqual(q["joint_flat"], 7.2 / 2.4)                     # 周長 7.2 每 2.4m
        self.assertEqual(q["bolts"], 0)
        q = quantities(3.0, 1.2, 2, "A")
        self.assertAlmostEqual(q["flange_angle"], 2 * 8.4 / 2.4)               # 兩段各一圈
        self.assertAlmostEqual(q["bolts"], 8.4 / 0.3 / 2.4)

    def test_long_joints_use_1200_board(self):
        self.assertEqual(vent_duct.long_joints(2400, 1200, 1200), 2)
        self.assertEqual(vent_duct.long_joints(2440, 1220), 2)                 # Promat 1220
        self.assertEqual(quantities(15.0, 3.0, 4, "B")["long_lines"], 2 * 12 + 2 * 2)

    def test_wool_by_side(self):
        a, b = quantities(1.2, 1.2, 4, "A"), quantities(1.2, 1.2, 4, "B")
        self.assertGreater(b["wool"], a["wool"])                               # 3 層 > 2 層
        self.assertEqual(WOOL[(4, "B")][1], 3)                                 # 3 × 40mm（決定 2026-12-28）
        self.assertEqual(a["rods"], b["rods"])                                 # 其他項目相同


@override_settings(FB_DEFAULT_LANGUAGE="zh-hant")
class DurasteelDuctSeedTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)
        cls.user = User.objects.create_user("dd_est", password="pw-12345-x")
        cls.user.groups.add(Group.objects.get(name="估價員"))

    def setUp(self):
        lang = translation.override("zh-hant")
        lang.__enter__()
        self.addCleanup(lang.__exit__, None, None, None)

    @staticmethod
    def _system(hours):
        return FireSystem.objects.get(brand=DS, system_type=8, fire_rating_hours=hours)

    def _calc(self, hours, width, height, side, area=None):
        part, error = services.parse_partition(self._system(hours), str(height), str(width), side)
        self.assertEqual(error, "")
        return services.calculate(self._system(hours), area=area, part=part)

    @staticmethod
    def _line(r, description):
        return next(l for l in r.lines if l.description == description)

    def test_three_systems(self):
        ducts = FireSystem.objects.filter(brand=DS, system_type=8)
        self.assertEqual(sorted(ducts.values_list("fire_rating_hours", flat=True)), [1, 2, 4])
        self.assertEqual({s.frr_label for s in ducts}, {"120/120/60", "120/120/120", "240/240/240"})
        self.assertTrue(all(s.report_no == "FSRG 2025/004/001" and s.has_duct_sides() for s in ducts))
        self.assertFalse(FireSystem.objects.get(brand="PROMAT", system_type=8, fire_rating_hours=2).has_duct_sides())
        self.assertFalse(MaterialPrice.objects.filter(
            material__code__in=["FL-100x3.0", "RW-60-30", "FX-M8-BOLT", "LB-DDUCT-4"]).exists())

    def test_formulas_match_calculation_sheet(self):
        # 每個尺寸、時數、火向：系統的每 m² 用量 = 計算的每 m² 數量 × (1 + 損耗) ÷ 涵蓋量
        for hours in (1, 2, 4):
            system = self._system(hours)
            comps = {c.description: c for c in system.components.select_related("material")}
            for side in ("A", "B"):
                names = {**NAMES, f"岩棉（Duct {side}）": "wool", f"岩棉蓋縫條（Duct {side}）": "wool_strips"}
                for w, h in SIZES:
                    r = self._calc(hours, w, h, side)
                    expected = rates(w / 1000, h / 1000, hours, side)
                    for name, key in names.items():
                        c = comps[name]
                        cov = c.material.coverage if key not in ("screws", "bolts", "pins", "rods", "anchors") \
                            else Decimal(1)
                        want = Decimal(str(expected[key])) * (1 + c.wastage_pct / 100) / cov
                        got = self._line(r, name).qty_exact
                        self.assertAlmostEqual(got, want, places=6, msg=f"{hours}h {side} {w}×{h} {name}")

    def test_only_chosen_side_is_counted(self):
        a = self._calc(4, 1200, 1200, "A")
        b = self._calc(4, 1200, 1200, "B")
        names_a = {l.description for l in a.lines}
        self.assertIn("岩棉（Duct A）", names_a)
        self.assertNotIn("岩棉（Duct B）", names_a)
        self.assertIn("岩棉（Duct B）", {l.description for l in b.lines})
        self.assertEqual(len(a.lines), len(b.lines))
        self.assertIn("3 × 40mm", self._line(b, "岩棉（Duct B）").note)

    def test_side_required_and_sizes_limited(self):
        s = self._system(2)
        self.assertIn("火向", services.parse_partition(s, "1200", "1200", "")[1])
        self.assertIn("火向", services.parse_partition(s, "1200", "1200", "C")[1])
        self.assertIn("超出", services.parse_partition(s, "3660", "1200", "A")[1])      # 高 3660 > 3000
        self.assertIn("超出", services.parse_partition(s, "1200", "1220", "A")[1])      # Promat 闊度
        part, error = services.parse_partition(s, "3000", "15000", "b")
        self.assertEqual(error, "")
        self.assertEqual(part.side, "B")
        self.assertEqual(part.label(), "闊 12001–15000 mm × 高 2401–3000 mm · Duct B（火在內）")
        # Promat 不用火向，送來的也忽略
        promat = FireSystem.objects.get(brand="PROMAT", system_type=8, fire_rating_hours=2)
        part, error = services.parse_partition(promat, "1220", "1220", "B")
        self.assertEqual((error, part.side), ("", ""))

    def test_materials_and_hours(self):
        r = self._calc(4, 15000, 3000, "B")
        self.assertEqual(self._line(r, "Durasteel 板").code, "DURA-9.5")
        self.assertEqual(self._line(r, "吊桿").code, "FX-M27-ROD")              # 按重量揀
        self.assertEqual(self._line(r, "膨脹螺栓（吊桿）").code, "FX-M27-ANCHOR")
        self.assertEqual(self._line(r, "安裝人工").code, "LB-DDUCT-4")
        r = self._calc(1, 1200, 1200, "A")
        self.assertEqual(self._line(r, "Durasteel 板").code, "DURA-6.0")
        self.assertEqual(self._line(r, "岩棉（Duct A）").code, "RW-60-30")
        self.assertEqual(self._line(r, "吊桿").code, "FX-M10-ROD")
        self.assertEqual(self._line(r, "加固鋼槽（特大風管）").qty_exact, 0)      # 闊 ≤1500 不用鋼槽

    def test_rod_size_by_weight(self):
        r = self._calc(4, 4500, 2400, "B")
        rod = self._line(r, "吊桿")
        self.assertEqual(rod.code, "FX-M27-ROD")
        self.assertIn("→ M27", rod.note)
        self.assertIn("4 支吊桿", rod.note)
        self.assertEqual(self._line(r, "膨脹螺栓（吊桿）").code, "FX-M27-ANCHOR")
        self.assertFalse(MaterialPrice.objects.filter(material__code__startswith="FX-M27").exists())
        # 材料停用：用配方的預設材料，備註說明
        Material.objects.filter(code="FX-M27-ROD").update(active=False)
        rod = self._line(self._calc(4, 4500, 2400, "B"), "吊桿")
        self.assertEqual(rod.code, "FX-M12-ROD")
        self.assertIn("暫用配方材料", rod.note)

    def test_promat_rods_unchanged(self):
        promat = FireSystem.objects.get(brand="PROMAT", system_type=8, fire_rating_hours=2)
        self.assertFalse(promat.components.exclude(auto_size="").exists())
        part, _ = services.parse_partition(promat, "1220", "1220", "")
        codes = {l.code for l in services.calculate(promat, part=part).lines}
        self.assertFalse(any(c.startswith("FX-M27") for c in codes))

    def test_calculator_page_history_and_export(self):
        self.client.force_login(self.user)
        params = {"brand": DS, "system_type": "8", "hours": "2", "stress": "3000", "height": "1200",
                  "side": "B", "area": "50"}
        resp = self.client.get(reverse("calculator"), params)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Duct B（火在內）")
        self.assertContains(resp, "岩棉（Duct B）")
        self.assertNotContains(resp, "岩棉（Duct A）")
        self.assertEqual(resp.context["adjust_data"]["side"], "B")
        self.assertIn(DS, resp.context["duct_choices"])
        self.assertEqual(len(resp.context["duct_choices"][DS]["sides"]), 2)
        from history.models import CalcRecord
        rec = CalcRecord.objects.filter(user=self.user).order_by("-created_at").first()
        if rec is not None:                           # 計價紀錄功能有開啟時
            self.assertEqual(rec.options.get("side"), "B")
            self.assertIn("side=B", rec.calculator_query())
            self.assertIn("Duct B", rec.system_label)
        self.assertEqual(resp.context["duct_choices"]["PROMAT"]["sides"], [])
        # 沒有揀火向：不計
        no_side = {k: v for k, v in params.items() if k != "side"}
        resp = self.client.get(reverse("calculator"), no_side)
        self.assertIsNone(resp.context["result"])
        self.assertIn("火向", resp.context["partition_error"])
        # Excel 檔名和內容
        resp = self.client.get(reverse("calculator_export"), params)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("-W3000-H1200-B-", resp["Content-Disposition"])
