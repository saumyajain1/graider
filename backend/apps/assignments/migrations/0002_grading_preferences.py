import ai.preferences
from django.db import migrations, models


def initial_preferences(text):
    # Freeze the migration's defaults independently of future prompt changes.
    return {
        "mode": "balanced",
        "grading_instructions": text,
        "feedback_tone": "supportive_professional",
        "feedback_detail": "concise",
        "improvement_suggestions": True,
        "feedback_instructions": "",
        "policies": [],
    }


def copy_descriptions(apps, schema_editor):
    assignments = apps.get_model("assignments", "Assignment").objects.using(
        schema_editor.connection.alias
    )
    pending = assignments.filter(grading_preferences__isnull=True)
    while rows := list(pending.only("id", "description").order_by("pk")[:500]):
        for row in rows:
            row.grading_preferences = initial_preferences(row.description)
        pending.bulk_update(rows, ["grading_preferences"], batch_size=500)


class Migration(migrations.Migration):
    dependencies = [("assignments", "0001_initial")]
    operations = [
        migrations.AddField(
            model_name="assignment",
            name="grading_preferences",
            field=models.JSONField(null=True, editable=False),
        ),
        migrations.AddField(
            model_name="assignment",
            name="preferences_version",
            field=models.PositiveBigIntegerField(default=1, editable=False),
        ),
        migrations.RunPython(copy_descriptions, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="assignment",
            name="grading_preferences",
            field=models.JSONField(default=ai.preferences.default_preferences, editable=False),
        ),
    ]
