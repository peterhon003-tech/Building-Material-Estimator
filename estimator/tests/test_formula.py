"""自訂公式。"""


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


class FormulaTests(TestCase):
    """formula.py：預設公式要和原本的計法一樣；不安全或錯誤的公式要拒絕。"""

    def test_defaults_match_calc(self):
        from .. import formula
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
        from .. import formula
        for bad in ["__import__('os')", "層數 ** 2", "abc + 1", "(層數", "最大 + 1", ""]:
            self.assertTrue(formula.validate(bad), bad)
        self.assertEqual(formula.validate("2 ÷ 牆高", allow_height=False), "只有 Partition 系統才可以用「牆高」。")
        self.assertEqual(formula.validate("最大(層數, 2) × 1.5 ÷ 涵蓋量"), "")

    def test_normal_maths(self):
        """和一般數學一樣：先括號，再 * /，最後 + -；空格可有可無；× ÷ 仍然接受。"""
        from .. import formula
        v = {"層數": 2, "涵蓋量": Decimal("4")}
        cases = {"1+2*3": 7, "(1+2)*3": 9, "10/4-1": Decimal("1.5"), "8/2/2": 2, "-層數+5": 3, "2*-3": -6,
                 "層數+層數": 4, "層數*2/涵蓋量": 1, "層數 * 2 / 涵蓋量": 1, "層數×2÷涵蓋量": 1,
                 "（1+2）＊3": 9, "最大(層數,3)*2": 6, "最小( 層數 , 1 )": 1, "层数*2": 4}
        for text, expected in cases.items():
            self.assertEqual(formula.evaluate(text, v), Decimal(expected), text)
        self.assertEqual(formula.variables_used("涵蓋量*層數+層數"), ["層數", "涵蓋量"])

    def test_english_and_simplified_names(self):
        """英文變數（不分大小寫）、簡體、繁體都可以，計法一樣。"""
        from .. import formula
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
        from .. import formula
        self.assertEqual(formula.localize("最大(層數, 2) * 1.5 / 涵蓋量", True), "max(layers, 2) * 1.5 / coverage")
        self.assertEqual(formula.localize("Layers*2 + max(1, 2)", False), "層數*2 + 最大(1, 2)")
        for text in formula.DEFAULT.values():                 # 換成英文後計法不變
            self.assertEqual(formula.localize(formula.localize(text, True), False), text)

    def test_power_and_percent(self):
        """^ 次方、% 百分比：先括號，再 %，再 ^，再 * /，最後 + -。"""
        from .. import formula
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
        from .. import formula
        for bad in ["層數x2 / 涵蓋量", "層數 x 2"]:
            msg = formula.validate(bad)
            self.assertIn("乘號請用 *", msg)
            self.assertNotIn("layers", msg)

    def test_error_messages(self):
        from .. import formula
        self.assertEqual(formula.validate("(層數"), "括號不配對：缺少「)」。")
        self.assertEqual(formula.validate("層數)"), "括號不配對：多了「)」。")
        self.assertEqual(formula.validate("層數 2"), "公式中間缺少運算符號（+ - * /）。")
        self.assertEqual(formula.validate("層數 +"), "公式不完整：最後缺少數字或變數。")
        self.assertEqual(formula.validate("1/0"), "公式計算時出錯（例如除以 0），請檢查。")

    def test_missing_value_is_pending(self):
        from .. import formula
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
