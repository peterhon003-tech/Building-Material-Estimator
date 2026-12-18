from django.db import migrations


class Migration(migrations.Migration):
    """Joins production's vent duct migration with the AI branch migrations. No database changes."""

    dependencies = [
        ("estimator", "0013_vent_duct"),
        ("estimator", "0016_activity_mcp_tool"),
    ]

    operations = []