"""Read the teacher's submission list without loading student work or feedback."""

from django.db.models import Count, Q

from ..models import GradingResult


def current_inputs(assignment):
    from apps.ai_jobs import snapshots
    from apps.ai_jobs.recipes import FrozenRows, grade_fingerprints

    configuration = snapshots.ai_configuration()["submission_grading"]
    parts = FrozenRows(
        assignment.question_parts.select_related("reference_answer").prefetch_related(
            "rubric_criteria"
        )
    )
    for part in parts:
        if part.part_type == part.PartType.QUESTION:
            yield (
                part.pk,
                grade_fingerprints(part, configuration, snapshots.PROMPT_VERSION, parts=parts),
            )


def current_grades(assignment):
    # Manual grades have no AI inputs. An empty answer gets a zero without a
    # grading call, so its snapshot omits model and prompt settings.
    current = Q(grading_inputs={})
    for question_id, inputs in current_inputs(assignment):
        blank = {
            label: value
            for label, value in inputs.items()
            if label not in ("Grading model", "Grading prompt")
        }
        current |= Q(question_part_id=question_id, grading_inputs__in=[inputs, blank])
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
        extraction_count=Count("answer_parts", filter=~Q(answer_parts__extraction_reason=""))
    )
    for submission in students:
        row = counts.get(submission.pk, {})
        submission.has_grades = bool(row.get("grade_count"))
        submission.grading_count = row.get("grading_count", 0)
        submission.stale_count = row.get("stale_count", 0) + len(submission.removed_questions)
    return students
