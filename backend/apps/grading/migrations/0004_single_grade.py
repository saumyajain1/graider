from django.db import migrations, models


def migrate_grades(apps, schema_editor):
    Result = apps.get_model("grading", "GradingResult")
    results = Result.objects.using(schema_editor.connection.alias)
    for grade in results.order_by("pk").iterator(chunk_size=500):
        edited = grade.feedback != grade.ai_feedback or grade.score != grade.ai_score
        for row in grade.criterion_results:
            for field in ("score", "feedback"):
                row[field] = row.pop("final_" + field)
                if row.pop("ai_" + field, None) != row[field]:
                    edited = True
        results.filter(pk=grade.pk).update(
            criterion_results=grade.criterion_results,
            teacher_edited=edited,
        )


class Migration(migrations.Migration):
    dependencies = [("grading", "0003_submission_extraction_review")]

    operations = [
        migrations.RenameField("gradingresult", "final_score", "score"),
        migrations.RenameField("gradingresult", "final_feedback", "feedback"),
        migrations.AddField("gradingresult", "teacher_edited", models.BooleanField(default=False)),
        migrations.RunPython(migrate_grades),
        migrations.RemoveField("gradingresult", "ai_score"),
        migrations.RemoveField("gradingresult", "ai_feedback"),
    ]
