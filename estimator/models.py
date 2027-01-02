from datetime import date

from django.conf import settings
from django.db import models

from . import calc
from .i18n import EN_CODE, LANGUAGES, ZH_HANS, current_language, localized, tl, to_simplified, tr


class Material(models.Model):
    # (代碼, 中文名稱)；中文名稱同時是翻譯的 key（Excel 匯入時辨認任何語言的類別）
    CATEGORIES = [
        ("BOARD", "板"),
        ("CHANNEL", "槽鐵"),
        ("RHS", "RHS 方通"),
        ("TOPHAT", "頂帽槽"),
        ("ANGLE", "角鐵"),
        ("ROCKWOOL", "岩棉"),
        ("FIXING", "螺絲及螺栓"),
        ("SEALANT", "膠"),
        ("LABOUR", "人工"),
    ]
    CATEGORY_CHOICES = [(code, tl(zh)) for code, zh in CATEGORIES]

    code = models.CharField(tl("編號"), max_length=40, unique=True)
    name = models.CharField(tl("名稱"), max_length=100)
    spec = models.CharField(tl("規格"), max_length=100, blank=True)
    name_en = models.CharField(tl("英文名稱"), max_length=100, blank=True,
                               help_text=tl("英文介面使用；留空就顯示中文名稱"))
    spec_en = models.CharField(tl("英文規格"), max_length=100, blank=True,
                               help_text=tl("英文介面使用；留空就顯示中文規格"))
    category = models.CharField(tl("類別"), max_length=20, choices=CATEGORY_CHOICES)
    unit = models.CharField(tl("計價單位"), max_length=20, help_text=tl("例如：張、支、件、粒、m²"))
    unit_en = models.CharField(tl("英文計價單位"), max_length=20, blank=True,
                               help_text=tl("英文介面使用，例如 sheet、pc、nos；留空就按系統翻譯顯示"))
    coverage = models.DecimalField(
        tl("每單位涵蓋量"), max_digits=10, decimal_places=4, default=1,
        help_text=tl("板／岩棉填每單位面積 (m²)，鐵料填每支長度 (m)，其他填 1"),
    )
    active = models.BooleanField(tl("使用中"), default=True)

    class Meta:
        ordering = ["category", "code"]
        verbose_name = tl("材料")
        verbose_name_plural = tl("材料")

    def __str__(self):
        return self.display_name()

    def display_name(self, lang=None):
        """按語言顯示的「名稱 規格」：英文用英文欄（未填用中文），簡體自動轉換。"""
        name = localized(self.name, self.name_en, lang)
        spec = localized(self.spec, self.spec_en, lang)
        return f"{name} {spec}".strip()

    def display_unit(self, lang=None):
        """英文介面優先用英文計價單位；未填就按翻譯表（沒有翻譯就顯示中文）。"""
        lang = lang or current_language()
        if lang == EN_CODE and self.unit_en:
            return self.unit_en
        return tr(self.unit, lang)

    def local_name(self):
        return localized(self.name, self.name_en)

    def local_spec(self):
        return localized(self.spec, self.spec_en)

    def current_price(self, on=None):
        """在指定日期（預設今日）已生效的最新價錢。"""
        on = on or date.today()
        return (
            self.prices.filter(effective_date__lte=on)
            .order_by("-effective_date", "-created_at")
            .first()
        )


class MaterialPrice(models.Model):
    """價錢只會新增，不會覆蓋，保留完整價錢紀錄。"""

    material = models.ForeignKey(
        Material, on_delete=models.PROTECT, related_name="prices", verbose_name=tl("材料")
    )
    supplier = models.CharField(tl("供應商"), max_length=100, blank=True)
    unit_price = models.DecimalField(tl("單價 (HK$)"), max_digits=12, decimal_places=2)
    effective_date = models.DateField(tl("生效日期"))
    note = models.CharField(tl("備註"), max_length=200, blank=True)
    updated_by = models.CharField(tl("修改人"), max_length=150, blank=True)
    created_at = models.DateTimeField(tl("建立時間"), auto_now_add=True)

    class Meta:
        ordering = ["-effective_date", "-created_at"]
        verbose_name = tl("材料價錢")
        verbose_name_plural = tl("材料價錢")

    def __str__(self):
        return f"{self.material} ${self.unit_price} ({self.effective_date})"


class FireSystem(models.Model):
    BRAND_CHOICES = [("PROMAT", "Promat"), ("DURASTEEL", "Durasteel")]
    # 編號不變（舊的 1 = Enclosure 現在是 Enclosure for Ceiling；2 = Partition 現在是 Partition Promat-H），
    # 下拉選單按這個次序
    TYPE_CHOICES = [(1, "Enclosure for Ceiling"), (3, "Enclosure for Gas Pipe"),
                    (4, "Partition Promina"), (2, "Partition Promat-H"),
                    (5, "Ceiling Membrane System 1"), (6, "Ceiling Membrane System 2"),
                    (7, "Ceiling Membrane System 3"), (8, "Vent Duct")]
    PARTITION_TYPES = (2, 4)          # 要選牆高和 stud 屈服強度
    MEMBRANE_TYPES = (5, 6, 7)        # 要選 RHS 跨度（見 membrane.py）
    VENT_DUCT_TYPES = (8,)            # 要選風管闊度和高度範圍（見 vent_duct.py）
    HOURS_CHOICES = [(1, tl("1 小時")), (2, tl("2 小時")), (4, tl("4 小時"))]

    brand = models.CharField(tl("品牌"), max_length=20, choices=BRAND_CHOICES)
    system_type = models.PositiveSmallIntegerField(tl("系統"), choices=TYPE_CHOICES)
    fire_rating_hours = models.PositiveSmallIntegerField(tl("耐火時間"), choices=HOURS_CHOICES)
    frr_label = models.CharField("F.R.R.", max_length=30, blank=True)
    report_no = models.CharField(tl("測試報告編號"), max_length=50, blank=True)
    drawing_ref = models.CharField(tl("圖則"), max_length=200, blank=True)
    overall_thickness_mm = models.PositiveIntegerField(tl("系統總厚度 (mm)"), null=True, blank=True)
    active = models.BooleanField(tl("啟用"), default=True)
    notes = models.TextField(tl("備註"), blank=True)
    partition_heights = models.JSONField(
        tl("牆高選項 (mm)"), default=dict, blank=True,
        help_text=tl('只用於 Partition：每個屈服強度的牆高選項，例如 {"350": [3300, 4000], "200": [3100, 4000]}；'
                     '留空就用 stud 表的高度'),
    )

    class Meta:
        ordering = ["brand", "system_type", "fire_rating_hours"]
        verbose_name = tl("系統")
        verbose_name_plural = tl("系統")
        constraints = [
            models.UniqueConstraint(
                fields=["brand", "system_type", "fire_rating_hours"], name="unique_fire_system"
            )
        ]

    def __str__(self):
        return f"{self.get_brand_display()} · {self.type_name()} · {self.get_fire_rating_hours_display()}"

    def type_name(self, lang=None):
        """系統類型名稱：用「系統名稱」頁設定的名稱；未設定就用 TYPE_CHOICES 的預設名稱。"""
        return SystemTypeName.name_for(self.system_type, lang)

    @classmethod
    def default_type_name(cls, system_type):
        """TYPE_CHOICES 的預設（英文）名稱，例如 Excel 檔案名稱用。"""
        return dict(cls.TYPE_CHOICES).get(system_type, str(system_type))

    @property
    def is_partition(self):
        return self.system_type in self.PARTITION_TYPES

    @property
    def is_membrane(self):
        return self.system_type in self.MEMBRANE_TYPES

    @property
    def is_vent_duct(self):
        return self.system_type in self.VENT_DUCT_TYPES

    def has_duct_sides(self):
        """風管配方有分 Duct A（火在外）/ B（火在內）的組件時，計價要揀火向。"""
        return self.is_vent_duct and self.components.exclude(duct_side="").exists()

    def span_table(self):
        """RHS 跨度表（membrane.SpanRule 清單）。"""
        from .membrane import SpanRule as Rule
        return [Rule(r.max_span_mm, r.min_z_mm3, r.depth_mm, r.width_mm, r.thickness_mm)
                for r in self.span_rules.all()]

    def span_options(self):
        """跨度選項 (mm)：RHS 表內的跨度上限。"""
        return sorted({r.max_span_mm for r in self.span_rules.all()})

    def stud_table(self):
        """stud 表（partition.StudRule 清單）。"""
        from .partition import StudRule
        return [StudRule(r.yield_stress, r.web_mm, r.flange_mm, r.thickness_mm, r.max_height_mm)
                for r in self.stud_rules.all()]

    def height_options(self, stress):
        """牆高選項 (mm)：有設定就用設定，否則用 stud 表內的高度。"""
        raw = (self.partition_heights or {}).get(str(stress))
        if raw:
            return sorted({int(h) for h in raw})
        return sorted({r.max_height_mm for r in self.stud_rules.all() if r.yield_stress == stress})


def pick_type_name(default, name_zh="", name_en="", lang=None):
    """系統類型名稱的顯示規則。

    - 兩個名稱都空 → 預設名稱（TYPE_CHOICES）
    - 繁體：中文名稱，空就用英文名稱
    - 簡體：同繁體，再自動轉成簡體
    - 英文：英文名稱，空就用中文名稱
    """
    name_zh = (name_zh or "").strip()
    name_en = (name_en or "").strip()
    if not name_zh and not name_en:
        return default
    lang = lang or current_language()
    if lang == EN_CODE:
        return name_en or name_zh
    name = name_zh or name_en
    return to_simplified(name) if lang == ZH_HANS else name


class SystemTypeName(models.Model):
    """系統類型的名稱：每個類型一行，改一次，所有品牌和耐火時間的這個類型都一齊改名。

    名稱留空就用 TYPE_CHOICES 的預設名稱。不可刪除（清空名稱就會用回預設）。
    已儲存的計價紀錄和報價保留當時的名稱，不受影響。
    """

    system_type = models.PositiveSmallIntegerField(tl("類型編號"), choices=FireSystem.TYPE_CHOICES, unique=True)
    name_zh = models.CharField(tl("中文名稱"), max_length=100, blank=True,
                               help_text=tl("留空就用預設名稱"))
    name_en = models.CharField(tl("英文名稱"), max_length=100, blank=True,
                               help_text=tl("英文介面使用；留空就用中文名稱"))

    class Meta:
        ordering = ["system_type"]
        verbose_name = tl("系統名稱")
        verbose_name_plural = tl("系統名稱")

    def __str__(self):
        return self.display_name()

    def default_name(self):
        return FireSystem.default_type_name(self.system_type)

    def display_name(self, lang=None):
        return pick_type_name(self.default_name(), self.name_zh, self.name_en, lang)

    @classmethod
    def name_for(cls, system_type, lang=None):
        """一個類型的顯示名稱（查一次資料庫）。"""
        row = cls.objects.filter(system_type=system_type).values_list("name_zh", "name_en").first()
        return pick_type_name(FireSystem.default_type_name(system_type), *(row or ("", "")), lang=lang)

    @classmethod
    def choices(cls, lang=None):
        """所有類型的 (編號, 顯示名稱)，次序跟 TYPE_CHOICES；只查一次資料庫。"""
        rows = {t: (zh, en) for t, zh, en in cls.objects.values_list("system_type", "name_zh", "name_en")}
        return [(value, pick_type_name(label, *rows.get(value, ("", "")), lang=lang))
                for value, label in FireSystem.TYPE_CHOICES]


class StudRule(models.Model):
    """Partition 測試報告的 stud 表：每種 stud（web × flange × 厚度）在某屈服強度下可做的最高牆高。"""
    STRESS_CHOICES = [(350, "350 N/mm²"), (200, "200 N/mm²")]

    system = models.ForeignKey(FireSystem, on_delete=models.CASCADE, related_name="stud_rules",
                               verbose_name=tl("系統"))
    yield_stress = models.PositiveSmallIntegerField(tl("屈服強度 (N/mm²)"), choices=STRESS_CHOICES)
    web_mm = models.DecimalField("Web (mm)", max_digits=6, decimal_places=1)
    flange_mm = models.DecimalField("Flange (mm)", max_digits=6, decimal_places=1)
    thickness_mm = models.DecimalField(tl("厚度 (mm)"), max_digits=4, decimal_places=2)
    max_height_mm = models.PositiveIntegerField(tl("最高牆高 (mm)"))

    class Meta:
        ordering = ["system", "-yield_stress", "web_mm", "thickness_mm"]
        verbose_name = tl("Stud 表")
        verbose_name_plural = tl("Stud 表")

    def __str__(self):
        return f"{self.yield_stress} N/mm² · {self.web_mm.normalize():f}×{self.flange_mm.normalize():f}×" \
               f"{self.thickness_mm.normalize():f}mm ≤ {self.max_height_mm}mm"


class SpanRule(models.Model):
    """Ceiling Membrane 測試報告的 RHS 表：每個跨度上限所需 RHS 的最少截面模數和建議尺寸。"""

    system = models.ForeignKey(FireSystem, on_delete=models.CASCADE, related_name="span_rules",
                               verbose_name=tl("系統"))
    max_span_mm = models.PositiveIntegerField(tl("跨度上限 (mm)"))
    min_z_mm3 = models.PositiveIntegerField(tl("最少截面模數 Z (mm³)"), null=True, blank=True)
    depth_mm = models.DecimalField(tl("深 (mm)"), max_digits=6, decimal_places=1)
    width_mm = models.DecimalField(tl("闊 (mm)"), max_digits=6, decimal_places=1)
    thickness_mm = models.DecimalField(tl("厚度 (mm)"), max_digits=4, decimal_places=2)

    class Meta:
        ordering = ["system", "max_span_mm"]
        verbose_name = tl("RHS 表")
        verbose_name_plural = tl("RHS 表")
        constraints = [
            models.UniqueConstraint(fields=["system", "max_span_mm"], name="unique_span_rule"),
        ]

    def __str__(self):
        return f"≤ {self.max_span_mm}mm · {self.depth_mm.normalize():f}×{self.width_mm.normalize():f}×" \
               f"{self.thickness_mm.normalize():f}mm"


class SystemComponent(models.Model):
    METHOD_CHOICES = [
        (calc.AREA, tl("按面積")),
        (calc.SPACING, tl("按間距")),
        (calc.FIXED, tl("固定數量")),
        (calc.STUD, tl("Stud（按牆高揀）")),
        (calc.TRACK, tl("頂底槽（按牆高）")),
        (calc.ANCHOR, tl("頂底槽螺栓（按牆高）")),
        (calc.RHS, tl("RHS（按跨度揀）")),
        (calc.MCHANNEL, tl("槽鐵（與 RHS 同高）")),
        (calc.TOPHAT, tl("頂帽槽（按跨度揀）")),
    ]

    system = models.ForeignKey(
        FireSystem, on_delete=models.CASCADE, related_name="components", verbose_name=tl("系統")
    )
    item_no = models.PositiveSmallIntegerField(tl("圖例編號"))
    description = models.CharField(tl("項目"), max_length=100)
    description_en = models.CharField(tl("英文項目"), max_length=100, blank=True)
    material = models.ForeignKey(Material, on_delete=models.PROTECT, verbose_name=tl("材料"))
    method = models.CharField(tl("計算方式"), max_length=10, choices=METHOD_CHOICES)
    layers = models.PositiveSmallIntegerField(tl("層數"), default=1)
    spacing_m = models.DecimalField(
        tl("間距 c/c (m)"), max_digits=6, decimal_places=3, null=True, blank=True
    )
    fixed_qty_per_sqm = models.DecimalField(
        tl("每 m² 固定數量"), max_digits=10, decimal_places=4, null=True, blank=True,
        help_text=tl("留空 = 待定（不計入總價）"),
    )
    wastage_pct = models.DecimalField(tl("損耗 %"), max_digits=5, decimal_places=2, default=0)
    DUCT_SIDE_CHOICES = [("", tl("兩者")), ("A", tl("Duct A（火在外）")), ("B", tl("Duct B（火在內）"))]
    duct_side = models.CharField(
        tl("風管火向"), max_length=1, blank=True, default="", choices=DUCT_SIDE_CHOICES,
        help_text=tl("只用於要揀 Duct A / B 的風管（例如 Durasteel）：留空 = 兩者都用；"
                     "A = 只在火在外時用；B = 只在火在內時用"))
    AUTO_SIZE_CHOICES = [("", tl("不用")), ("ROD", tl("吊桿")), ("ANCHOR", tl("膨脹螺栓"))]
    auto_size = models.CharField(
        tl("按重量揀尺寸"), max_length=10, blank=True, default="", choices=AUTO_SIZE_CHOICES,
        help_text=tl("只用於 Durasteel 風管：計價時按風管重量和報告的吊桿應力上限，自動改用合適尺寸的吊桿 / "
                     "膨脹螺栓（材料編號 FX-M尺寸-ROD / FX-M尺寸-ANCHOR）；找不到時用上面的材料"))
    formula = models.CharField(
        tl("自訂公式"), max_length=200, blank=True,
        help_text=tl("留空 = 用預設公式。計出每 m² 用量（材料單位）。可用變數：層數、涵蓋量、間距、每平方米數量、"
                     "損耗（%）、牆高（m，只限 Partition）、跨度（m，只限 Ceiling Membrane），"
                     "也可用英文 layers、coverage、spacing、qty_per_m2、wastage、height、span；"
                     "可用 + - * / ^ % ( )（* 乘、/ 除、^ 次方、% 百分比，例如 3^2 = 9、10% = 0.1；空格可有可無）、"
                     "最大(a, b)、最小(a, b)（或 max、min）"),
    )
    note = models.CharField(tl("備註"), max_length=200, blank=True)
    note_en = models.CharField(tl("英文備註"), max_length=200, blank=True)

    class Meta:
        ordering = ["item_no", "id"]
        verbose_name = tl("系統組件")
        verbose_name_plural = tl("系統組件")

    def __str__(self):
        return f"{self.item_no}. {self.display_description()}"

    def display_description(self, lang=None):
        return localized(self.description, self.description_en, lang)

    def display_note(self, lang=None):
        return localized(self.note, self.note_en, lang)

    def default_formula(self):
        from .formula import default_for
        return default_for(self.method)

    def active_formula(self):
        """實際使用的公式：有自訂公式就用自訂，否則用預設。"""
        return self.formula.strip() or self.default_formula()

    def clean(self):
        from django.core.exceptions import ValidationError
        from .formula import check
        if self.formula.strip():
            system = getattr(self, "system", None) if self.system_id else None
            allow_height = system.is_partition if system else True
            allow_span = system.is_membrane if system else True
            allow_duct = system.is_vent_duct if system else True
            problem = check(self.formula, allow_height=allow_height, allow_span=allow_span,
                            allow_duct=allow_duct)
            if problem:
                template, kwargs = problem
                raise ValidationError({"formula": tr(template, **kwargs)})


class UserProfile(models.Model):
    """每個用戶的設定。預設語言 = 每次登入時使用的語言。"""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="profile",
        verbose_name=tl("用戶"),
    )
    language = models.CharField(
        tl("預設語言"), max_length=10, choices=LANGUAGES, default=EN_CODE,
        help_text=tl("每次登入時使用的語言。登入後在右上角切換，只維持到登出。"),
    )

    class Meta:
        verbose_name = tl("用戶設定")
        verbose_name_plural = tl("用戶設定")

    def __str__(self):
        return f"{self.user} · {self.get_language_display()}"


class ImportBatch(models.Model):
    """一次 Excel 批量更新：誰、甚麼時候、哪個檔案（保存原檔）、改了多少。

    上載後先建立「預覽」狀態，按「確認儲存」才變成「已確認」；未確認的預覽一日後自動清除。
    """
    PREVIEW, CONFIRMED = "preview", "confirmed"
    STATUS_CHOICES = [(PREVIEW, tl("預覽")), (CONFIRMED, tl("已確認"))]

    created_at = models.DateTimeField(tl("上載時間"), auto_now_add=True)
    confirmed_at = models.DateTimeField(tl("確認時間"), null=True, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                             related_name="+", verbose_name=tl("帳戶"))
    username = models.CharField(tl("帳戶名稱"), max_length=150, blank=True)
    status = models.CharField(tl("狀態"), max_length=10, choices=STATUS_CHOICES, default=PREVIEW)
    filename = models.CharField(tl("檔案名稱"), max_length=255, blank=True)
    file_data = models.BinaryField(tl("原檔"), null=True, blank=True)
    file_size = models.PositiveIntegerField(tl("檔案大小"), default=0)
    default_supplier = models.CharField(tl("預設供應商"), max_length=100, blank=True)
    default_date = models.DateField(tl("預設生效日期"), null=True, blank=True)
    counts = models.JSONField(tl("數量"), default=dict, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = tl("Excel 匯入紀錄")
        verbose_name_plural = tl("Excel 匯入紀錄")

    def __str__(self):
        return f"{self.created_at:%Y-%m-%d %H:%M} · {self.username} · {self.filename}"


class MaterialLog(models.Model):
    """材料修改紀錄：無論從哪裡改，都記錄帳戶、時間、來源、改之前 → 改之後。"""
    EXCEL, ADMIN, FORM, PRICE_FORM, SYSTEM = "excel", "admin", "form", "price_form", "system"
    SOURCE_CHOICES = [
        (EXCEL, tl("Excel 匯入")), (ADMIN, tl("系統管理")), (FORM, tl("新增材料頁")),
        (PRICE_FORM, tl("更新價錢頁")), (SYSTEM, tl("系統建立")),
    ]
    CREATED, CHANGED, DEACTIVATED, REACTIVATED, PRICE, DELETED = (
        "created", "changed", "deactivated", "reactivated", "price", "deleted")
    ACTION_CHOICES = [
        (CREATED, tl("新增")), (CHANGED, tl("修改")), (DEACTIVATED, tl("停用")),
        (REACTIVATED, tl("重新啟用")), (PRICE, tl("價錢")), (DELETED, tl("刪除")),
    ]

    created_at = models.DateTimeField(tl("時間"), auto_now_add=True, db_index=True)
    material = models.ForeignKey(Material, on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name="logs", verbose_name=tl("材料"))
    code = models.CharField(tl("編號"), max_length=40)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                             related_name="+", verbose_name=tl("帳戶"))
    username = models.CharField(tl("帳戶名稱"), max_length=150, blank=True)
    source = models.CharField(tl("來源"), max_length=12, choices=SOURCE_CHOICES)
    action = models.CharField(tl("動作"), max_length=12, choices=ACTION_CHOICES)
    changes = models.JSONField(tl("改動"), default=list, blank=True)   # [{"field", "old", "new"}]
    batch = models.ForeignKey(ImportBatch, on_delete=models.SET_NULL, null=True, blank=True,
                              related_name="logs", verbose_name=tl("Excel 匯入紀錄"))
    note = models.CharField(tl("備註"), max_length=200, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        verbose_name = tl("材料修改紀錄")
        verbose_name_plural = tl("材料修改紀錄")
        indexes = [models.Index(fields=["material", "-created_at"], name="materiallog_material_time")]

    def __str__(self):
        return f"{self.created_at:%Y-%m-%d %H:%M} · {self.code} · {self.get_action_display()}"


class LoginFailure(models.Model):
    """登入失敗紀錄：同一帳戶名稱短時間內錯太多次就暫時鎖定（見 login_guard.py）。
    刪除某帳戶的紀錄 = 立即解除鎖定。"""

    username = models.CharField(tl("帳戶名稱"), max_length=150, db_index=True)
    ip = models.CharField(tl("IP 位址"), max_length=45, blank=True)
    created_at = models.DateTimeField(tl("時間"), db_index=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        verbose_name = tl("登入失敗紀錄")
        verbose_name_plural = tl("登入失敗紀錄")

    def __str__(self):
        return f"{self.created_at:%Y-%m-%d %H:%M} · {self.username}"


class SecurityEvent(models.Model):
    """安全事件紀錄：被拒絕的可疑操作（見 security_log.py）。只可查看，不可修改。"""

    CSRF, HOST, DENIED, LOCKED, LOCKED_TRY = "csrf", "host", "denied", "locked", "locked_try"
    KIND_CHOICES = [
        (CSRF, tl("CSRF 驗證失敗")),
        (HOST, tl("不容許的網址")),
        (DENIED, tl("權限不足")),
        (LOCKED, tl("帳戶被鎖定")),
        (LOCKED_TRY, tl("鎖定期間嘗試登入")),
    ]

    created_at = models.DateTimeField(tl("時間"), db_index=True)
    kind = models.CharField(tl("類別"), max_length=12, choices=KIND_CHOICES, db_index=True)
    username = models.CharField(tl("帳戶名稱"), max_length=150, blank=True, db_index=True)
    ip = models.CharField(tl("IP 位址"), max_length=45, blank=True)
    method = models.CharField(tl("方式"), max_length=10, blank=True)
    path = models.CharField(tl("網址"), max_length=500, blank=True)
    origin = models.CharField("Origin", max_length=300, blank=True)
    referer = models.CharField("Referer", max_length=500, blank=True)
    user_agent = models.CharField(tl("瀏覽器"), max_length=300, blank=True)
    detail = models.CharField(tl("原因"), max_length=500, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        verbose_name = tl("安全事件紀錄")
        verbose_name_plural = tl("安全事件紀錄")

    def __str__(self):
        return f"{self.created_at:%Y-%m-%d %H:%M} · {self.get_kind_display()}"


class ActivityLog(models.Model):
    """使用紀錄：誰（帳戶、IP）在甚麼時間做了甚麼重要操作（見 activity_log.py）。只可查看，不可修改。"""

    LOGIN, LOGOUT, LOGIN_FAILED = "login", "logout", "login_failed"
    CALC, EXPORT, VIEW_PRICE, PRICE, IMPORT, MATERIAL, QUOTE = (
        "calc", "export", "view_price", "price", "import", "material", "quote")
    ADMIN_ADD, ADMIN_CHANGE, ADMIN_DELETE, OTHER = "admin_add", "admin_change", "admin_delete", "other"
    REPORT_SEARCH, REPORT_VIEW, REPORT_UPLOAD = "report_search", "report_view", "report_upload"
    REPORT_ANSWER = "report_answer"
    MCP_TOOL = "mcp_tool"
    ACTION_CHOICES = [
        (LOGIN, tl("登入")), (LOGOUT, tl("登出")), (LOGIN_FAILED, tl("登入失敗")),
        (CALC, tl("計算")), (EXPORT, tl("匯出／下載")), (VIEW_PRICE, tl("查看價錢")),
        (PRICE, tl("更新價錢")), (IMPORT, tl("Excel 匯入")), (MATERIAL, tl("新增材料")),
        (QUOTE, tl("報價")), (ADMIN_ADD, tl("系統管理：新增")), (ADMIN_CHANGE, tl("系統管理：修改")),
        (ADMIN_DELETE, tl("系統管理：刪除")),
        (REPORT_SEARCH, tl("搜尋測試報告")), (REPORT_VIEW, tl("開啟測試報告")), (REPORT_UPLOAD, tl("上載測試報告")),
        (REPORT_ANSWER, tl("AI 回答測試報告問題")),
        (MCP_TOOL, tl("MCP 工具")),
        (OTHER, tl("其他操作")),
    ]

    created_at = models.DateTimeField(tl("時間"), db_index=True)
    username = models.CharField(tl("帳戶名稱"), max_length=150, blank=True, db_index=True)
    ip = models.CharField(tl("IP 位址"), max_length=45, blank=True, db_index=True)
    action = models.CharField(tl("動作"), max_length=14, choices=ACTION_CHOICES, db_index=True)
    method = models.CharField(tl("方式"), max_length=10, blank=True)
    path = models.CharField(tl("網址"), max_length=500, blank=True)
    status = models.PositiveSmallIntegerField(tl("結果"), null=True, blank=True)
    detail = models.CharField(tl("內容"), max_length=1000, blank=True)
    user_agent = models.CharField(tl("瀏覽器"), max_length=300, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        verbose_name = tl("使用紀錄")
        verbose_name_plural = tl("使用紀錄")

    def __str__(self):
        return f"{self.created_at:%Y-%m-%d %H:%M} · {self.username} · {self.get_action_display()}"


class FeatureSettings(models.Model):
    """功能開關（系統管理 → 功能開關）：按一下即時生效，不用重新啟動。只有一行資料。

    每個功能要「這裏開啟」而且「伺服器容許」（.env 沒有寫 0）才會開啟。
    """

    calc_history_enabled = models.BooleanField(tl("計價紀錄"), default=True,
                                               help_text=tl("自動記錄每次計價，選單顯示「計價紀錄」"))
    quotes_enabled = models.BooleanField(tl("報價"), default=True,
                                         help_text=tl("選單「報價」及「另存為報價／轉為報價」按鈕"))
    reports_enabled = models.BooleanField(tl("測試報告"), default=True,
                                          help_text=tl("報告搜尋、上載、計價頁「查看報告」；停用時背景處理也暫停"))
    ai_enabled = models.BooleanField(tl("AI 回答及 AI 對話"), default=True,
                                     help_text=tl("測試報告的 AI 回答和 AI 對話（要先開啟「測試報告」）"))
    updated_at = models.DateTimeField(tl("最後更新"), auto_now=True)

    class Meta:
        verbose_name = tl("功能開關")
        verbose_name_plural = tl("功能開關")

    def __str__(self):
        return str(self._meta.verbose_name)

    def save(self, *args, **kwargs):
        self.pk = 1                      # 永遠只有一行
        super().save(*args, **kwargs)
        from .features import clear_cache
        clear_cache()
