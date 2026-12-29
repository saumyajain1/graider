from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from apps.assignments.models import QuestionPart
from apps.assignments.readiness import assignment_readiness

from ..models import StudentSubmission


class SubmissionNotReadyError(ValueError):
    pass


class SubmissionGradingInProgressError(Exception):
    pass


def question_queryset_for_assignment(assignment):
    return assignment.question_parts.filter(part_type=QuestionPart.PartType.QUESTION).order_by(
        "display_order", "id"
    )


def calculate_submission_total(submission):
    total = Decimal("0")
    results = list(submission.grading_results.all())
    if (
        not results
        or len(results) != question_queryset_for_assignment(submission.assignment).count()
    ):
        return None
    for result in results:
        if result.criterion_results and any(
            row["score"] is None for row in result.criterion_results
        ):
            return None
        if result.score is None:
            return None
        total += result.score
    return total


def validate_submission_ready_for_grading(submission, parts=None):
    ready = assignment_readiness(submission.assignment, parts)
    if not ready.can_grade:
        raise SubmissionNotReadyError(" ".join(issue.message for issue in ready.issues))


@transaction.atomic
def save_grading_review(grading_result, *, score, feedback, needs_review, criterion_results=None):
    submission = StudentSubmission.objects.select_for_update().get(pk=grading_result.submission_id)
    if submission.grading_status == StudentSubmission.GradingStatus.GRADING:
        raise SubmissionGradingInProgressError("Wait for grading to finish before editing results.")
    if (
        grading_result.pk
        and not submission.grading_results.filter(
            pk=grading_result.pk, updated_at=grading_result.updated_at
        ).exists()
    ):
        raise SubmissionGradingInProgressError("Grade changed. Reload before saving.")
    if grading_result.pk is None:
        existing = submission.grading_results.filter(
            question_part_id=grading_result.question_part_id
        ).first()
        if existing is not None:
            raise SubmissionGradingInProgressError(
                "Results changed while saving. Reload and try again."
            )
    if criterion_results is not None:
        grading_result.criterion_results = criterion_results
    grading_result.score = score
    grading_result.feedback = feedback
    grading_result.needs_review = needs_review
    grading_result.teacher_edited = True
    grading_result.save()

    submission.total_score = calculate_submission_total(submission)
    submission.grading_status = (
        StudentSubmission.GradingStatus.REVIEWED
        if submission.total_score is not None
        else StudentSubmission.GradingStatus.PENDING
    )
    submission.finalized_at = None
    submission.save(update_fields=("total_score", "grading_status", "finalized_at", "updated_at"))

    return grading_result


@transaction.atomic
def finalize_submission(submission):
    submission = StudentSubmission.objects.select_for_update().get(pk=submission.pk)
    if submission.grading_status == StudentSubmission.GradingStatus.GRADING:
        raise SubmissionGradingInProgressError("Wait for grading to finish before finalizing.")
    ready = assignment_readiness(submission.assignment)
    questions = question_queryset_for_assignment(submission.assignment)
    results = {r.question_part_id: r for r in submission.grading_results.select_for_update()}
    if not ready.questions_ready or set(results) != {q.pk for q in questions}:
        raise SubmissionNotReadyError("Enter valid grades for every question before finalizing.")
    for question in questions:
        result = results[question.pk]
        if result.needs_review:
            raise SubmissionNotReadyError("Clear all review flags before finalizing.")
        score = result.score
        if (
            score is None
            or result.max_score != question.max_marks
            or not 0 <= score <= question.max_marks
        ):
            raise SubmissionNotReadyError(
                "Every question needs a valid score within its total marks."
            )
        if result.criterion_results:
            rows = result.criterion_results
            try:
                totals = [Decimal(str(row["score"])) for row in rows]
                maxima = [Decimal(str(row["max_points"])) for row in rows]
                valid = all(
                    v.is_finite() and m.is_finite() and m > 0 and 0 <= v <= m
                    for v, m in zip(totals, maxima)
                )
                valid = valid and len({row["criterion_id"] for row in rows}) == len(rows)
                valid = valid and sum(maxima) == question.max_marks and sum(totals) == score
            except (KeyError, ValueError, ArithmeticError, TypeError):
                valid = False
            if not valid:
                raise SubmissionNotReadyError("Complete every rubric score before finalizing.")
    submission.total_score = calculate_submission_total(submission)
    if submission.total_score is None:
        raise SubmissionNotReadyError("Complete every question before finalizing.")
    if submission.grading_status != StudentSubmission.GradingStatus.FINALIZED:
        submission.grading_status = StudentSubmission.GradingStatus.FINALIZED
        submission.finalized_at = timezone.now()
        submission.save(
            update_fields=("grading_status", "finalized_at", "total_score", "updated_at")
        )
    return submission
