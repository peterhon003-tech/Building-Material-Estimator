"""Django admin：只給系統管理員（開發者 / IT）設定系統配方和材料。

價錢紀錄在後台是唯讀的：不能新增、修改或刪除。
新增價錢一律經網站的「原料價錢」頁（逐項更新或 Excel 匯入），
確保每個價錢都有修改人和時間，舊價錢永遠保留。
"""
from decimal import Decimal

from django.apps import apps as django_apps
from django.contrib import admin
from django.shortcuts import redirect
from django.db.models import Case, IntegerField, Value, When
from django.utils import timezone
from django.utils.html import format_html_join
from django.utils.safestring import mark_safe
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib.auth.models import User

from . import audit
from .i18n import tl, tr
from .models import (ActivityLog, FeatureSettings, FireSystem, ImportBatch, LoginFailure, Material, SecurityEvent, MaterialLog, MaterialPrice, SpanRule, StudRule, SystemComponent,
                     SystemTypeName, UserProfile)

PRICE_FIELDS = ["unit_price", "supplier", "effective_date", "note", "updated_by", "created_at"]


class MaterialPriceInline(admin.TabularInline):
    model = MaterialPrice
    extra = 0
    fields = PRICE_FIELDS
    readonly_fields = PRICE_FIELDS
    can_delete = False
    verbose_name_plural = "價錢紀錄（唯讀，請在「原料價錢」頁更新）"

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(Material)
class MaterialAdmin(admin.ModelAdmin):
    list_display = ["code", "name", "spec", "name_en", "category", "unit", "unit_en", "coverage", "active"]
    list_filter = ["category", "active"]
    search_fields = ["code", "name", "spec", "name_en"]
    inlines = [MaterialPriceInline]

    # 材料修改紀錄：記錄在系統管理的新增、修改、刪除（改之前 → 改之後）
    def save_model(self, request, obj, form, change):
        before = audit.snapshot(Material.objects.get(pk=obj.pk)) if change and obj.pk else None
        super().save_model(request, obj, form, change)
        if before is None:
            audit.log_created(obj, request.user, MaterialLog.ADMIN)
        else:
            audit.log_changed(obj, before, request.user, MaterialLog.ADMIN)

    def delete_model(self, request, obj):
        audit.log(obj, request.user, MaterialLog.ADMIN, MaterialLog.DELETED)
        super().delete_model(request, obj)

    def delete_queryset(self, request, queryset):
        for obj in queryset:
            audit.log(obj, request.user, MaterialLog.ADMIN, MaterialLog.DELETED)
        super().delete_queryset(request, queryset)


@admin.register(MaterialLog)
class MaterialLogAdmin(admin.ModelAdmin):
    """唯讀：材料修改紀錄。"""
    list_display = ["created_at", "code", "action", "source", "username", "batch"]
    list_filter = ["source", "action"]
    search_fields = ["code", "username"]
    date_hierarchy = "created_at"
    readonly_fields = ["created_at", "material", "code", "user", "username", "source", "action", "changes",
                       "batch", "note"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(LoginFailure)
class LoginFailureAdmin(admin.ModelAdmin):
    """登入失敗紀錄：只可查看和刪除。刪除某帳戶的紀錄 = 立即解除鎖定。"""
    list_display = ["created_at", "username", "ip"]
    list_filter = ["created_at"]
    search_fields = ["username"]
    readonly_fields = ["created_at", "username", "ip"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(ActivityLog)
class ActivityLogAdmin(admin.ModelAdmin):
    """使用紀錄：只可查看；可匯出 CSV；只有超級用戶可以刪除。"""
    list_display = ["created_at", "username", "ip", "action", "short_detail", "status"]
    list_filter = ["action", "created_at", "username"]
    search_fields = ["username", "ip", "path", "detail"]
    date_hierarchy = "created_at"
    readonly_fields = ["created_at", "username", "ip", "action", "method", "path", "status", "detail",
                       "user_agent"]
    actions = ["export_csv"]

    @admin.display(description=tl("內容"))
    def short_detail(self, obj):
        return obj.detail if len(obj.detail) <= 80 else obj.detail[:80] + "…"

    @admin.action(description=tl("匯出所選紀錄（CSV）"))
    def export_csv(self, request, queryset):
        import csv
        from django.http import HttpResponse
        response = HttpResponse(content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = 'attachment; filename="activity_log.csv"'
        response.write("\ufeff")                        # Excel 正確顯示中文
        writer = csv.writer(response)
        writer.writerow([tr("時間"), tr("帳戶名稱"), tr("IP 位址"), tr("動作"), tr("方式"), tr("網址"),
                         tr("結果"), tr("內容"), tr("瀏覽器")])
        for row in queryset.order_by("created_at"):
            writer.writerow([timezone.localtime(row.created_at).strftime("%Y-%m-%d %H:%M:%S"), row.username,
                             row.ip, row.get_action_display(), row.method, row.path, row.status or "",
                             row.detail, row.user_agent])
        return response

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser


@admin.register(SecurityEvent)
class SecurityEventAdmin(admin.ModelAdmin):
    """安全事件紀錄：只可查看；只有超級用戶可以刪除。"""
    list_display = ["created_at", "kind", "username", "ip", "method", "path", "origin"]
    list_filter = ["kind", "created_at"]
    search_fields = ["username", "ip", "path", "origin", "referer", "detail"]
    date_hierarchy = "created_at"
    readonly_fields = ["created_at", "kind", "username", "ip", "method", "path", "origin", "referer",
                       "user_agent", "detail"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser


@admin.register(ImportBatch)
class ImportBatchAdmin(admin.ModelAdmin):
    """唯讀：Excel 匯入紀錄（原檔可在網站「原料價錢 → 匯入紀錄」下載）。"""
    list_display = ["created_at", "username", "filename", "status", "confirmed_at"]
    list_filter = ["status"]
    exclude = ["file_data"]
    readonly_fields = ["created_at", "confirmed_at", "user", "username", "status", "filename", "file_size",
                       "default_supplier", "default_date", "counts"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(MaterialPrice)
class MaterialPriceAdmin(admin.ModelAdmin):
    """唯讀：只可查看和搜尋。"""
    list_display = ["material", "unit_price", "supplier", "effective_date", "updated_by", "created_at"]
    list_filter = ["material__category", "supplier"]
    search_fields = ["material__name", "material__code"]
    date_hierarchy = "effective_date"
    readonly_fields = ["material"] + PRICE_FIELDS

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class SystemComponentInline(admin.TabularInline):
    model = SystemComponent
    extra = 0
    autocomplete_fields = ["material"]
    fields = ["item_no", "description", "description_en", "material", "material_data", "method", "layers",
              "spacing_m", "fixed_qty_per_sqm", "wastage_pct", "duct_side", "auto_size", "default_formula_display", "formula",
              "formula_values", "qty_preview", "note", "note_en"]
    readonly_fields = ["material_data", "default_formula_display", "formula_values", "qty_preview"]

    def get_formset(self, request, obj=None, **kwargs):
        self._preview_cache = {}            # 同一系統只揀一次 stud
        return super().get_formset(request, obj, **kwargs)

    def _preview(self, obj):
        from . import services
        cache = getattr(self, "_preview_cache", None)
        key = ("row", obj.pk)
        if cache is not None and key in cache:
            return cache[key]
        result = services.formula_preview(obj, cache)
        if cache is not None:
            cache[key] = result
        return result

    @staticmethod
    def _num(d):
        return "—" if d is None else f"{Decimal(str(d)).normalize():f}"

    @admin.display(description=tl("材料數據"))
    def material_data(self, obj):
        """所選材料的計價單位和每單位涵蓋量（公式的「涵蓋量」）。"""
        if obj is None or not obj.pk:
            return "—"
        m = obj.material
        per = "m²" if m.category in ("BOARD", "ROCKWOOL") else "m"
        return tr("每{unit} {cov} {per}", unit=m.display_unit(), cov=self._num(m.coverage), per=per)

    @admin.display(description=tl("公式用到的數值"))
    def formula_values(self, obj):
        """實際公式用到的變數 = 數值（Partition 以第一個牆高試算）。"""
        if obj is None or not obj.pk:
            return "—"
        from . import services
        p = self._preview(obj)
        if not p["used"]:
            return "—"
        units = {"涵蓋量": "", "間距": " m", "損耗": "%", "牆高": " m", "跨度": " m"}
        parts = [f"{services.variable_label(k)} = {self._num(p['values'][k])}{units.get(k, '') if p['values'][k] is not None else ''}"
                 for k in p["used"]]
        return "，".join(parts)

    @admin.display(description=tl("試算每 m² 用量"))
    def qty_preview(self, obj):
        """用現時資料試算的每 m² 用量；Partition 註明試算用的牆高和 stud。"""
        if obj is None or not obj.pk:
            return "—"
        p = self._preview(obj)
        unit = p["material"].display_unit()
        text = tr("待定") if p["qty"] is None else f"{p['qty'].quantize(Decimal('0.0001'))} {unit}"
        if p["part"] is not None and obj.system.is_membrane:
            text += tr("（跨度 {s} m）", s=self._num(p["part"].span_m))
            if obj.method in ("RHS", "MCHANNEL", "TOPHAT"):
                text += f" · {p['material'].code}"
        elif p["part"] is not None and obj.system.is_vent_duct:
            text += f"（{p['part'].label()}）"
        elif p["part"] is not None:
            text += tr("（牆高 {h} m、{s} N/mm²）", h=self._num(p["part"].height_m), s=p["part"].stress)
            if obj.method in ("STUD", "TRACK"):
                text += f" · {p['material'].code}"
        return text

    @admin.display(description=tl("預設公式"))
    def default_formula_display(self, obj):
        """按計算方式的預設公式（填了自訂公式就不會用）。"""
        if obj is None or not obj.pk:
            return "—"
        from . import services
        text = services.show_formula(obj.default_formula())
        return f"{text}（{tr('不使用')}）" if obj.formula.strip() else text


class StudRuleInline(admin.TabularInline):
    """Partition：測試報告的 stud 表（每種 stud 可做的最高牆高）。"""
    model = StudRule
    extra = 0


class SpanRuleInline(admin.TabularInline):
    """Ceiling Membrane：測試報告的 RHS 表（每個跨度上限所需的 RHS）。"""
    model = SpanRule
    extra = 0


@admin.register(FireSystem)
class FireSystemAdmin(admin.ModelAdmin):
    list_display = ["__str__", "frr_label", "report_no", "overall_thickness_mm", "active"]
    list_filter = ["brand", "system_type", "fire_rating_hours", "active"]
    # 在列表直接勾選「啟用」並按「儲存」，即可在計價頁顯示或隱藏個別系統
    list_editable = ["active"]
    actions = ["show_systems", "hide_systems"]
    inlines = [SystemComponentInline, StudRuleInline, SpanRuleInline]

    def get_inlines(self, request, obj):
        """Partition 才顯示 stud 表；Ceiling Membrane 才顯示 RHS 表。"""
        if obj is not None and obj.is_partition:
            return [SystemComponentInline, StudRuleInline]
        if obj is not None and obj.is_membrane:
            return [SystemComponentInline, SpanRuleInline]
        if obj is None:                      # 新增系統：未知類型，全部顯示
            return [SystemComponentInline, StudRuleInline, SpanRuleInline]
        return [SystemComponentInline]

    def _set_active(self, request, queryset, value, done):
        changed = 0
        for system in queryset:
            if system.active != value:
                system.active = value
                system.save(update_fields=["active"])
                self.log_change(request, system, [{"changed": {"fields": ["active"]}}])
                changed += 1
        self.message_user(request, tr(done, n=changed))

    @admin.action(description=tl("在計價頁顯示選取的系統"), permissions=["change"])
    def show_systems(self, request, queryset):
        self._set_active(request, queryset, True, "已顯示 {n} 個系統。")

    @admin.action(description=tl("在計價頁隱藏選取的系統"), permissions=["change"])
    def hide_systems(self, request, queryset):
        self._set_active(request, queryset, False, "已隱藏 {n} 個系統。")


@admin.register(SystemTypeName)
class SystemTypeNameAdmin(admin.ModelAdmin):
    """系統名稱：在列表直接修改中文 / 英文名稱，所有品牌和耐火時間的這個類型都一齊改名。

    留空 = 用預設名稱。不可刪除（清空名稱就會用回預設）；已建立的行不可改類型編號。
    """
    list_display = ["system_type", "default_name", "name_zh", "name_en"]
    list_display_links = ["system_type"]
    list_editable = ["name_zh", "name_en"]
    fields = ["system_type", "default_name", "name_zh", "name_en"]

    @admin.display(description=tl("預設名稱"))
    def default_name(self, obj):
        return obj.default_name() if obj and obj.system_type is not None else "—"

    def get_ordering(self, request):
        """次序跟 TYPE_CHOICES（和計價頁下拉選單一樣）。"""
        order = Case(*[When(system_type=v, then=Value(i)) for i, (v, _) in enumerate(FireSystem.TYPE_CHOICES)],
                     default=Value(len(FireSystem.TYPE_CHOICES)), output_field=IntegerField())
        return [order.asc(), "system_type"]

    def get_readonly_fields(self, request, obj=None):
        if obj is not None and obj.pk:
            return ["system_type", "default_name"]
        return ["default_name"]

    def has_delete_permission(self, request, obj=None):
        return False


class UserProfileInline(admin.StackedInline):
    """在用戶頁可設定介面語言。"""
    model = UserProfile
    can_delete = False
    extra = 1
    max_num = 1


admin.site.unregister(User)


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    inlines = [UserProfileInline]



@admin.register(FeatureSettings)
class FeatureSettingsAdmin(admin.ModelAdmin):
    """功能開關：只有一頁，按「儲存」即時生效。伺服器（.env）停用了的功能不能在這裏開啟。"""
    fields = ["calc_history_enabled", "quotes_enabled", "reports_enabled", "ai_enabled", "server_status", "updated_at"]

    SERVER_NOTES = {
        "calc_history_enabled": ("calc_history", "FB_CALC_HISTORY_ENABLED=0"),
        "quotes_enabled": ("quotes", "FB_QUOTES_ENABLED=0"),
        "reports_enabled": ("reports", "FB_REPORTS_ENABLED=0"),
    }

    APPS = {"calc_history_enabled": "history", "quotes_enabled": "quotes",
            "reports_enabled": "reports", "ai_enabled": "reports"}

    def _blocked(self):
        """伺服器停用了的欄位 → 原因。"""
        from .features import server_allows
        blocked = {f: tr("伺服器已停用（.env 寫了 {setting}），這裏不能開啟。", setting=s)
                   for f, (name, s) in self.SERVER_NOTES.items() if not server_allows(name)}
        if django_apps.is_installed("reports"):
            from reports.answer import server_ready
            if not server_ready():
                blocked["ai_enabled"] = tr("伺服器未設定 AI（.env 的 FB_OLLAMA_URL 或 FB_CHAT_MODEL 是空的），這裏不能開啟。")
        for field, app in self.APPS.items():
            if not django_apps.is_installed(app):
                blocked[field] = tr("這個功能已從系統移除。")
        return blocked

    def get_fields(self, request, obj=None):
        # 伺服器停用了的功能：顯示「停用（伺服器）」，不顯示剔選框
        blocked = self._blocked()
        return [f"{f}_blocked" if f in blocked else f for f in self.fields]

    def get_readonly_fields(self, request, obj=None):
        return ["server_status", "updated_at", *(f"{f}_blocked" for f in self._blocked())]

    def _blocked_display(self, obj):
        return tr("✗ 停用（伺服器）")

    @admin.display(description=tl("計價紀錄"))
    def calc_history_enabled_blocked(self, obj):
        return self._blocked_display(obj)

    @admin.display(description=tl("報價"))
    def quotes_enabled_blocked(self, obj):
        return self._blocked_display(obj)

    @admin.display(description=tl("測試報告"))
    def reports_enabled_blocked(self, obj):
        return self._blocked_display(obj)

    @admin.display(description=tl("AI 回答及 AI 對話"))
    def ai_enabled_blocked(self, obj):
        return self._blocked_display(obj)

    @admin.display(description=tl("伺服器狀態"))
    def server_status(self, obj):
        blocked = self._blocked()
        if not blocked:
            return tr("伺服器容許全部功能；上面勾選即開啟。")
        labels = {f.name: f.verbose_name for f in FeatureSettings._meta.fields}
        return format_html_join(mark_safe("<br>"), "{}：{}", ((str(labels[f]), msg) for f, msg in blocked.items()))

    def changelist_view(self, request, extra_context=None):
        # 只有一頁：直接打開設定
        obj, _ = FeatureSettings.objects.get_or_create(pk=1)
        return redirect("admin:estimator_featuresettings_change", obj.pk)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
