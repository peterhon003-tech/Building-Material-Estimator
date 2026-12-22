# 人手編寫：系統名稱（每個系統類型一行，名稱留空 = 用 TYPE_CHOICES 的預設名稱）

from django.db import migrations, models

# 寫死當時的 TYPE_CHOICES（歷史 migration 不引用現時的 model）
TYPE_CHOICES = [
    (1, "Enclosure for Ceiling"),
    (3, "Enclosure for Gas Pipe"),
    (4, "Partition Promina"),
    (2, "Partition Promat-H"),
    (5, "Ceiling Membrane System 1"),
    (6, "Ceiling Membrane System 2"),
    (7, "Ceiling Membrane System 3"),
    (8, "Vent Duct"),
]


def create_rows(apps, schema_editor):
    """為現有每個類型建立一行（名稱留空）；已有的不改。"""
    SystemTypeName = apps.get_model("estimator", "SystemTypeName")
    for value, _ in TYPE_CHOICES:
        SystemTypeName.objects.get_or_create(system_type=value)


class Migration(migrations.Migration):

    dependencies = [
        ("estimator", "0013_vent_duct"),
    ]

    operations = [
        migrations.CreateModel(
            name="SystemTypeName",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("system_type", models.PositiveSmallIntegerField(
                    choices=TYPE_CHOICES, unique=True, verbose_name="類型編號")),
                ("name_zh", models.CharField(blank=True, help_text="留空就用預設名稱", max_length=100,
                                             verbose_name="中文名稱")),
                ("name_en", models.CharField(blank=True, help_text="英文介面使用；留空就用中文名稱",
                                             max_length=100, verbose_name="英文名稱")),
            ],
            options={
                "verbose_name": "系統名稱",
                "verbose_name_plural": "系統名稱",
                "ordering": ["system_type"],
            },
        ),
        migrations.RunPython(create_rows, migrations.RunPython.noop),
    ]
