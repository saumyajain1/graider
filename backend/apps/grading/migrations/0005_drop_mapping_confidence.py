from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("grading", "0004_answer_issues")]

    # 0004 removed the field from Django's state but left the column in storage.
    operations = [
        migrations.RunSQL(
            "ALTER TABLE grading_submissionanswerpart DROP COLUMN mapping_confidence",
            reverse_sql="ALTER TABLE grading_submissionanswerpart ADD COLUMN mapping_confidence numeric(4, 2)",
        ),
    ]
