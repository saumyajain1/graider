from common.uploads import object_key
from django.conf import settings
from django.db import models

from apps.assignments.models import QuestionPart


def submission_source_upload_to(instance, filename):
    return object_key(
        f"submissions/{instance.assignment.teacher_id}/{instance.assignment_id}", filename
    )


def csv_source_upload_to(instance, filename):
    return object_key(
        f"imports/{instance.assignment.teacher_id}/{instance.assignment_id}", filename
    )


class ReferenceAnswer(models.Model):
    class Source(models.TextChoices):
        AI = "ai", "AI"
        TEACHER = "teacher", "Teacher"

    question_part = models.OneToOneField(
        QuestionPart,
        on_delete=models.CASCADE,
        related_name="reference_answer",
    )
    answer_text = models.TextField()
    version = models.PositiveIntegerField(default=1)
    source = models.CharField(
        max_length=20,
        choices=Source.choices,
        default=Source.AI,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("question_part__display_order", "id")

    def __str__(self):
        return f"Reference answer for {self.question_part.part_key}"


class RubricCriterion(models.Model):
    question_part = models.ForeignKey(
        QuestionPart,
        on_delete=models.CASCADE,
        related_name="rubric_criteria",
    )
    title = models.CharField(max_length=255)
    description = models.TextField()
    max_points = models.DecimalField(max_digits=6, decimal_places=2)
    display_order = models.PositiveIntegerField(default=0)
    created_by_ai = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("display_order", "id")

    def __str__(self):
        return f"{self.question_part.part_key}: {self.title}"


class StudentSubmission(models.Model):
    class UploadSource(models.TextChoices):
        MANUAL = "manual", "Manual"
        FILE = "file", "File"
        CSV = "csv", "CSV"

    class GradingStatus(models.TextChoices):
        PENDING = "pending", "Pending"
        GRADING = "grading", "Grading"
        GRADED = "graded", "Graded"
        REVIEWED = "reviewed", "Reviewed"
        FINALIZED = "finalized", "Finalized"
        FAILED = "failed", "Failed"

    assignment = models.ForeignKey(
        "assignments.Assignment",
        on_delete=models.CASCADE,
        related_name="submissions",
    )
    student_name = models.CharField(max_length=255)
    student_identifier = models.CharField(max_length=255, blank=True)
    raw_response_text = models.TextField(blank=True)
    response_file = models.FileField(
        upload_to=submission_source_upload_to,
        blank=True,
        null=True,
    )
    response_original_filename = models.CharField(max_length=255, blank=True)
    ingestion_notes = models.TextField(blank=True)
    upload_source = models.CharField(
        max_length=20,
        choices=UploadSource.choices,
        default=UploadSource.MANUAL,
    )
    grading_status = models.CharField(
        max_length=20,
        choices=GradingStatus.choices,
        default=GradingStatus.PENDING,
    )
    removed_questions = models.JSONField(default=dict, blank=True)
    total_score = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        blank=True,
        null=True,
    )
    last_error = models.TextField(blank=True)
    finalized_at = models.DateTimeField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("student_name", "id")

    def __str__(self):
        return f"{self.assignment_id}: {self.student_name}"


class SubmissionImport(models.Model):
    assignment = models.ForeignKey(
        "assignments.Assignment", on_delete=models.CASCADE, related_name="csv_imports"
    )
    source_file = models.FileField(upload_to=csv_source_upload_to)
    original_filename = models.CharField(max_length=255)
    row_count = models.PositiveIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at", "-id")


class SubmissionAnswerPart(models.Model):
    submission = models.ForeignKey(
        StudentSubmission,
        on_delete=models.CASCADE,
        related_name="answer_parts",
    )
    question_part = models.ForeignKey(
        QuestionPart,
        on_delete=models.CASCADE,
        related_name="submission_answer_parts",
    )

    class ExtractionStatus(models.TextChoices):
        READABLE = "readable", "Readable"
        PARTIAL = "partial", "Partly readable"
        BLANK = "blank", "Blank"
        UNREADABLE = "unreadable", "Unreadable"

    answer_text = models.TextField(blank=True)
    extraction_status = models.CharField(
        max_length=12, choices=ExtractionStatus.choices, default=ExtractionStatus.READABLE
    )
    extraction_issue = models.TextField(blank=True, null=True)
    mapping_issue = models.TextField(blank=True, null=True)
    revision = models.PositiveBigIntegerField(default=1, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("question_part__display_order", "id")
        constraints = [
            models.UniqueConstraint(
                fields=("submission", "question_part"),
                name="unique_answer_part_per_submission_question",
            )
        ]


class GradingResult(models.Model):
    submission = models.ForeignKey(
        StudentSubmission,
        on_delete=models.CASCADE,
        related_name="grading_results",
    )
    question_part = models.ForeignKey(
        QuestionPart,
        on_delete=models.CASCADE,
        related_name="grading_results",
    )
    score = models.DecimalField(max_digits=6, decimal_places=2, blank=True, null=True)
    max_score = models.DecimalField(max_digits=6, decimal_places=2)
    stale_changes = models.JSONField(default=list, blank=True)
    grading_inputs = models.JSONField(default=dict, blank=True)
    ai_provenance = models.JSONField(default=dict, blank=True, editable=False)
    teacher_edited = models.BooleanField(default=False)
    feedback = models.TextField(blank=True)
    criterion_results = models.JSONField(default=list, blank=True)
    reasoning_summary = models.TextField(blank=True)
    confidence_score = models.DecimalField(
        max_digits=4,
        decimal_places=2,
        blank=True,
        null=True,
    )
    needs_review = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("question_part__display_order", "id")
        constraints = [
            models.UniqueConstraint(
                fields=("submission", "question_part"),
                name="unique_grading_result_per_submission_question",
            )
        ]


class LLMQuotaLock(models.Model):
    """Single PostgreSQL row serializing global and per-user quota reservations."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)


class LLMUsage(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"
        UNCERTAIN = "uncertain", "Uncertain"
        UNMETERED = "unmetered", "Succeeded without usage data"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="llm_usages"
    )
    operation = models.CharField(max_length=32)
    model = models.CharField(max_length=100)
    input_tokens = models.PositiveIntegerField(default=0)
    output_tokens = models.PositiveIntegerField(default=0)
    total_tokens = models.PositiveIntegerField(default=0)
    # Nullable for older workers and historical Chat Completions requests.
    details = models.JSONField(null=True, blank=True)
    reserved_tokens = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    provider_request_id = models.CharField(max_length=100, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    completed_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        indexes = [models.Index(fields=("user", "created_at"), name="llm_usage_user_created_idx")]
