import django.db.models.deletion
from django.db import migrations, models


def remove_detached_jobs(apps, schema_editor):
    jobs = apps.get_model("ai_jobs", "AIJob").objects.using(schema_editor.connection.alias)
    jobs.filter(assignment_id=None).delete()


class Migration(migrations.Migration):
    dependencies = [("ai_jobs", "0001_initial")]
    operations = [
        migrations.RunPython(remove_detached_jobs, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="aijob",
            name="assignment",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE, to="assignments.assignment"
            ),
        ),
    ]
