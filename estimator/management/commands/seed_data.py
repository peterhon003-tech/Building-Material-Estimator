"""載入初始材料、價錢和系統配方，並建立「估價員」「價錢管理員」「報告管理員」群組。

只會新增缺少的資料，不會覆蓋已修改的內容，所以每次啟動執行也安全。
"""
from decimal import Decimal

from django.apps import apps
from django.contrib.auth.models import Group, Permission
from django.core.management.base import BaseCommand
from django.db import transaction

from estimator.audit import log_created
from estimator.models import (FireSystem, Material, MaterialLog, MaterialPrice, SpanRule, StudRule,
                              SystemComponent, SystemTypeName)
from estimator.seeds.promat_enclosure import COMPONENTS_EN, DRAWING, MATERIALS, MATERIALS_EN, NOTES_EN, SYSTEMS, UNITS_EN
from estimator.seeds.durasteel import DURASTEEL, MATERIALS as DURASTEEL_MATERIALS
from estimator.seeds.durasteel import required_codes as durasteel_codes
from estimator.seeds.membrane import MATERIALS as MEMBRANE_MATERIALS, MEMBRANES
from estimator.seeds.membrane import required_codes as membrane_codes
from estimator.seeds.partition import PARTITIONS, required_codes
from estimator.seeds.vent_duct import MATERIALS as VENT_DUCT_MATERIALS, VENT_DUCTS
from estimator.seeds.vent_duct import required_codes as vent_duct_codes
from estimator.seeds.durasteel_vent_duct import DURASTEEL_VENT_DUCTS, MATERIALS as DURASTEEL_DUCT_MATERIALS
from estimator.seeds.durasteel_vent_duct import required_codes as durasteel_duct_codes

ESTIMATOR_GROUP = "估價員"
ESTIMATOR_PERMS = ["view_material", "view_materialprice"]
PRICE_MANAGER_GROUP = "價錢管理員"
PRICE_MANAGER_PERMS = ["view_material", "add_material", "change_material", "view_materialprice", "add_materialprice"]
# 測試報告庫（reports app）：估價員可以搜尋和開啟；報告管理員可以上載和管理
ESTIMATOR_REPORT_PERMS = ["view_report"]
REPORT_MANAGER_GROUP = "報告管理員"
REPORT_MANAGER_PERMS = ["view_report", "add_report", "change_report", "delete_report"]


def _dec(v):
    return None if v is None else Decimal(v)


class Command(BaseCommand):
    help = "載入初始材料、價錢、系統配方（只新增，不覆蓋）"

    def _seed_partitions(self, verbosity=1):
        """Partition 系統：只建立未有的系統；所需材料未齊就略過（請先匯入材料，下次啟動再建立）。"""
        created_n = 0
        for spec in PARTITIONS:
            exists = FireSystem.objects.filter(brand=spec["brand"], system_type=spec["system_type"],
                                               fire_rating_hours=spec["fire_rating_hours"]).exists()
            if exists:
                continue
            codes = required_codes(spec)
            found = {m.code: m for m in Material.objects.filter(code__in=codes)}
            missing = [c for c in codes if c not in found]
            label = f"{dict(FireSystem.TYPE_CHOICES)[spec['system_type']]} {spec['fire_rating_hours']}hr"
            if missing:
                if verbosity > 0:
                    self.stdout.write(self.style.WARNING(
                        f"未建立 {label}：缺少材料 {', '.join(missing)}（匯入後重新啟動即會建立）"))
                continue
            system = FireSystem.objects.create(
                brand=spec["brand"], system_type=spec["system_type"],
                fire_rating_hours=spec["fire_rating_hours"], frr_label=spec["frr_label"],
                report_no=spec["report_no"], drawing_ref=spec["drawing_ref"], notes=spec["notes"],
                partition_heights=spec["heights"],
            )
            for stress, web, flange, t, h in spec["rules"]:
                StudRule.objects.create(system=system, yield_stress=stress, web_mm=Decimal(web),
                                        flange_mm=Decimal(flange), thickness_mm=Decimal(t), max_height_mm=h)
            for item, desc, desc_en, mcode, method, layers, spacing, fixed, waste, note, note_en \
                    in spec["components"]:
                SystemComponent.objects.create(
                    system=system, item_no=item, description=desc, description_en=desc_en,
                    material=found[mcode], method=method, layers=layers, spacing_m=_dec(spacing),
                    fixed_qty_per_sqm=_dec(fixed), wastage_pct=Decimal(waste), note=note, note_en=note_en,
                )
            created_n += 1
        return created_n

    def _seed_membranes(self, verbosity=1):
        """Ceiling Membrane：先建立未有的材料（不設價錢），再建立未有的系統。已有的一律不覆蓋。"""
        return self._seed_recipes(MEMBRANE_MATERIALS, MEMBRANES, membrane_codes, "Ceiling Membrane", verbosity)

    def _seed_durasteel(self, verbosity=1):
        """Durasteel Enclosure（Ceiling、Gas Pipe）：同上，只新增，不覆蓋。"""
        return self._seed_recipes(DURASTEEL_MATERIALS, DURASTEEL, durasteel_codes, "Durasteel", verbosity)

    def _seed_vent_ducts(self, verbosity=1):
        """PROMATECT-H 風管（FSRG 2024/004/001）：同上，只新增，不覆蓋。"""
        return self._seed_recipes(VENT_DUCT_MATERIALS, VENT_DUCTS, vent_duct_codes, "Vent Duct", verbosity)

    def _seed_durasteel_vent_ducts(self, verbosity=1):
        """Durasteel 風管（FSRG 2025/004/001）：同上，只新增，不覆蓋。"""
        return self._seed_recipes(DURASTEEL_DUCT_MATERIALS, DURASTEEL_VENT_DUCTS, durasteel_duct_codes,
                                  "Durasteel Vent Duct", verbosity)

    def _seed_recipes(self, material_rows, specs, codes_for, label, verbosity=1):
        """先建立未有的材料（不設價錢），再建立未有的系統（連 RHS 表，如有）。已有的一律不覆蓋。"""
        new_m = 0
        for code, name, spec, cat, unit, coverage, name_en, spec_en in material_rows:
            m, created = Material.objects.get_or_create(
                code=code,
                defaults={"name": name, "spec": spec, "category": cat, "unit": unit,
                          "coverage": Decimal(coverage), "name_en": name_en, "spec_en": spec_en},
            )
            if created:
                log_created(m, None, MaterialLog.SYSTEM, note=f"seed_data（{label}）")
                new_m += 1
        new_s = 0
        for spec in specs:
            if FireSystem.objects.filter(brand=spec["brand"], system_type=spec["system_type"],
                                         fire_rating_hours=spec["fire_rating_hours"]).exists():
                continue
            codes = codes_for(spec)
            found = {m.code: m for m in Material.objects.filter(code__in=codes)}
            missing = [c for c in codes if c not in found]
            if missing:
                if verbosity > 0:
                    name = f"{spec['brand']} {dict(FireSystem.TYPE_CHOICES)[spec['system_type']]} " \
                           f"{spec['fire_rating_hours']}hr"
                    self.stdout.write(self.style.WARNING(
                        f"未建立 {name}：缺少材料 {', '.join(missing)}（匯入後重新啟動即會建立）"))
                continue
            system = FireSystem.objects.create(
                brand=spec["brand"], system_type=spec["system_type"],
                fire_rating_hours=spec["fire_rating_hours"], frr_label=spec["frr_label"],
                report_no=spec["report_no"], drawing_ref=spec["drawing_ref"], notes=spec["notes"],
                overall_thickness_mm=spec.get("overall_thickness_mm"),
            )
            for span, z, d, w, t in spec.get("rules", []):
                SpanRule.objects.create(system=system, max_span_mm=span, min_z_mm3=z, depth_mm=Decimal(d),
                                        width_mm=Decimal(w), thickness_mm=Decimal(t))
            for row in spec["components"]:
                # 第 13 項（可選）：風管火向 "" / "A" / "B"；第 14 項（可選）：按重量揀尺寸 "" / "ROD" / "ANCHOR"
                item, desc, desc_en, mcode, method, layers, spacing, fixed, waste, note, note_en, formula = row[:12]
                SystemComponent.objects.create(
                    system=system, item_no=item, description=desc, description_en=desc_en,
                    material=found[mcode], method=method, layers=layers, spacing_m=_dec(spacing),
                    fixed_qty_per_sqm=_dec(fixed), wastage_pct=Decimal(waste), note=note, note_en=note_en,
                    formula=formula, duct_side=row[12] if len(row) > 12 else "",
                    auto_size=row[13] if len(row) > 13 else "",
                )
            new_s += 1
        return new_m, new_s

    @transaction.atomic
    def handle(self, *args, **options):
        materials = {}
        new_m = new_p = 0
        for code, name, spec, cat, unit, coverage, source, price in MATERIALS:
            m, created = Material.objects.get_or_create(
                code=code,
                defaults={"name": name, "spec": spec, "category": cat, "unit": unit,
                          "coverage": Decimal(coverage)},
            )
            new_m += created
            if created:
                log_created(m, None, MaterialLog.SYSTEM, note="seed_data")
            materials[code] = m
            if source and price and not m.prices.exists():
                supplier, eff, note = source
                MaterialPrice.objects.create(
                    material=m, supplier=supplier, unit_price=Decimal(price),
                    effective_date=eff, note=note, updated_by="seed_data",
                )
                new_p += 1

        new_s = 0
        for spec in SYSTEMS:
            system, created = FireSystem.objects.get_or_create(
                brand=spec["brand"], system_type=spec["system_type"],
                fire_rating_hours=spec["fire_rating_hours"],
                defaults={"frr_label": spec["frr_label"], "report_no": spec["report_no"],
                          "overall_thickness_mm": spec["overall_thickness_mm"],
                          "drawing_ref": DRAWING},
            )
            if not created:
                continue
            new_s += 1
            for item, desc, mcode, method, layers, spacing, fixed, waste, note in spec["components"]:
                SystemComponent.objects.create(
                    system=system, item_no=item, description=desc, material=materials[mcode],
                    method=method, layers=layers, spacing_m=_dec(spacing),
                    fixed_qty_per_sqm=_dec(fixed), wastage_pct=Decimal(waste), note=note,
                )

        new_s += self._seed_partitions(options.get("verbosity", 1))
        cm_m, cm_s = self._seed_membranes(options.get("verbosity", 1))
        new_m += cm_m
        new_s += cm_s
        ds_m, ds_s = self._seed_durasteel(options.get("verbosity", 1))
        new_m += ds_m
        new_s += ds_s
        vd_m, vd_s = self._seed_vent_ducts(options.get("verbosity", 1))
        new_m += vd_m
        new_s += vd_s
        dd_m, dd_s = self._seed_durasteel_vent_ducts(options.get("verbosity", 1))
        new_m += dd_m
        new_s += dd_s

        # 英文名稱：只填空白的欄位，不覆蓋管理員已修改的內容
        new_en = 0
        for code, (name_en, spec_en) in MATERIALS_EN.items():
            m = Material.objects.filter(code=code).first()
            if not m:
                continue
            changed = []
            if name_en and not m.name_en:
                m.name_en = name_en
                changed.append("name_en")
            if spec_en and not m.spec_en:
                m.spec_en = spec_en
                changed.append("spec_en")
            if changed:
                m.save(update_fields=changed)
                new_en += 1
        for m in Material.objects.filter(unit_en="", unit__in=list(UNITS_EN)):
            m.unit_en = UNITS_EN[m.unit]
            m.save(update_fields=["unit_en"])
            new_en += 1
        for c in SystemComponent.objects.all():
            changed = []
            if not c.description_en and c.description in COMPONENTS_EN:
                c.description_en = COMPONENTS_EN[c.description]
                changed.append("description_en")
            if not c.note_en and c.note in NOTES_EN:
                c.note_en = NOTES_EN[c.note]
                changed.append("note_en")
            if changed:
                c.save(update_fields=changed)
                new_en += 1

        # 系統名稱：每個類型確保有一行（名稱留空 = 用預設名稱）；日後新增類型會自動出現，已有的不覆蓋
        for value, _ in FireSystem.TYPE_CHOICES:
            SystemTypeName.objects.get_or_create(system_type=value)

        for name, perms in [(ESTIMATOR_GROUP, ESTIMATOR_PERMS),
                            (PRICE_MANAGER_GROUP, PRICE_MANAGER_PERMS)]:
            group, _ = Group.objects.get_or_create(name=name)
            group.permissions.add(*Permission.objects.filter(
                content_type__app_label="estimator", codename__in=perms))
        if apps.is_installed("reports"):
            for name, perms in [(ESTIMATOR_GROUP, ESTIMATOR_REPORT_PERMS),
                                (REPORT_MANAGER_GROUP, REPORT_MANAGER_PERMS)]:
                group, _ = Group.objects.get_or_create(name=name)
                group.permissions.add(*Permission.objects.filter(
                    content_type__app_label="reports", codename__in=perms))

        if options.get("verbosity", 1) > 0:
            self.stdout.write(self.style.SUCCESS(
                f"seed_data 完成：新增材料 {new_m}、價錢 {new_p}、系統 {new_s}、補上英文 {new_en} 項"))
