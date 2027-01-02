"""合併 AI 分支（0017_merge_vent_duct）和 production（0016_component_auto_size）兩條 migration。
沒有改動資料庫，只告訴 Django 兩條線已經合併。"""
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("estimator", "0016_component_auto_size"),
        ("estimator", "0017_merge_vent_duct"),
    ]

    operations = []