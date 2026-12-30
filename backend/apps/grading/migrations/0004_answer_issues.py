from django.db import migrations, models


def migrate_answers(apps, schema_editor):
    answers = apps.get_model("grading", "SubmissionAnswerPart").objects.using(
        schema_editor.connection.alias
    )
    answers.filter(extraction_issue="").update(extraction_issue=None)
    # Earlier corrections changed text alone. Repair incompatible statuses
    # without dropping the original concern or inferring placement from a number.
    for row in answers.only("pk", "answer_text", "extraction_issue", "extraction_status").iterator(
        chunk_size=500
    ):
        status = row.extraction_status
        if status in ("unreadable", "partial") and not (row.extraction_issue or "").strip():
            row.extraction_issue = (
                "Reading difficulty recorded before upgrade. Check the original submission."
            )
            answers.filter(pk=row.pk).update(extraction_issue=row.extraction_issue)
        if row.answer_text.strip():
            if status not in ("readable", "partial") or (
                status == "partial" and not row.extraction_issue
            ):
                status = "readable"
        elif status != "unreadable" or not row.extraction_issue:
            status = "unreadable" if row.extraction_issue else "blank"
        if status != row.extraction_status:
            answers.filter(pk=row.pk).update(extraction_status=status)


def restore_empty_strings(apps, schema_editor):
    apps.get_model("grading", "SubmissionAnswerPart").objects.using(
        schema_editor.connection.alias
    ).filter(extraction_issue__isnull=True).update(extraction_issue="")


class Migration(migrations.Migration):
    dependencies = [("grading", "0003_llmusage_details")]
    operations = [
        migrations.RenameField("submissionanswerpart", "extraction_reason", "extraction_issue"),
        migrations.AlterField(
            "submissionanswerpart", "extraction_issue", models.TextField(blank=True, null=True)
        ),
        migrations.AddField(
            "submissionanswerpart", "mapping_issue", models.TextField(blank=True, null=True)
        ),
        migrations.AddField(
            "submissionanswerpart",
            "revision",
            models.PositiveBigIntegerField(default=1, editable=False),
        ),
        migrations.AlterField(
            "submissionanswerpart",
            "extraction_status",
            models.CharField(
                max_length=12,
                choices=[
                    ("readable", "Readable"),
                    ("partial", "Partly readable"),
                    ("blank", "Blank"),
                    ("unreadable", "Unreadable"),
                ],
                default="readable",
            ),
        ),
        migrations.RunPython(migrate_answers, restore_empty_strings),
        # Retain the nullable old column for rollback without exposing it to
        # the ORM, API, new writes or clients.
        migrations.SeparateDatabaseAndState(
            state_operations=[migrations.RemoveField("submissionanswerpart", "mapping_confidence")]
        ),
    ]
