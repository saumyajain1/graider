"""Read the teacher's submission list without loading student work or feedback."""

from django.db.models import Count, Q

from ..models import GradingResult
from .freshness import current_inputs


def current_grades(assignment):
    # Manual grades have no AI inputs. An empty answer gets a zero without a
    # grading call, so its snapshot omits model and prompt settings.
    current = Q(grading_inputs={})
    for question_id, inputs in current_inputs(assignment):
        # Legacy automatic zeros also stored an irrelevant instructions hash.
        # Compare the common question inputs, ignoring all policy/model keys.
        blank = {
            f"grading_inputs__{label}": value
            for label, value in inputs.items()
            if label in ("Question", "Shared context", "Reference answer", "Rubric")
        }
        current |= Q(question_part_id=question_id) & (
            Q(grading_inputs=inputs) | (~Q(grading_inputs__has_key="Grading model") & Q(**blank))
        )
    return current & Q(stale_changes=[])


def submission_summaries(assignment):
    # Aggregate answers and results separately to avoid multiplying each
    # student's answers by their grades when both relations are joined.
    grades = (
        GradingResult.objects.filter(submission__assignment=assignment)
        .order_by()
        .values("submission_id")
        .annotate(
            grade_count=Count("pk"),
            grading_count=Count("pk", filter=Q(needs_review=True)),
            stale_count=Count("pk", filter=~current_grades(assignment)),
        )
    )
    counts = {row["submission_id"]: row for row in grades}
    students = assignment.submissions.only(
        "id",
        "assignment_id",
        "student_name",
        "student_identifier",
        "grading_status",
        "total_score",
        "upload_source",
        "created_at",
        "finalized_at",
        "removed_questions",
    ).annotate(
        extraction_count=Count(
            "answer_parts",
            filter=Q(answer_parts__extraction_issue__isnull=False)
            | Q(answer_parts__mapping_issue__isnull=False),
        )
    )
    for submission in students:
        row = counts.get(submission.pk, {})
        submission.has_grades = bool(row.get("grade_count"))
        submission.grading_count = row.get("grading_count", 0)
        submission.stale_count = row.get("stale_count", 0) + len(submission.removed_questions)
    return students
