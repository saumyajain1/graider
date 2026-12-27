"""Protect the work a teacher has seen before approving a destructive edit."""

import json
from decimal import Decimal

from django.core.serializers.json import DjangoJSONEncoder
from django.utils.crypto import constant_time_compare, salted_hmac
from rest_framework.exceptions import APIException, ValidationError

from apps.assignments.models import Assignment, QuestionPart

from ..models import (
    GradingResult,
    ReferenceAnswer,
    RubricCriterion,
    SubmissionAnswerPart,
)
from .mark_scaling import scale_criteria, scale_marks
from .submission_workflow import calculate_submission_total

RUBRIC = "Rubric changed"
MARKS = "Maximum marks changed"


class ConfirmationRequired(APIException):
    status_code = 409


def lock_assignment(assignment_id):
    # Serialize edits with worker publication, always taking the parent first.
    return Assignment.objects.select_for_update().get(pk=assignment_id)


def impact_version(parts, action, intent, *, lock=False):
    ids = sorted(part.pk for part in parts)
    work = {}
    if lock and ids and action in ("delete", "replace", "context", "marks"):
        # Review saves take the submission lock before touching a grade.
        list(
            parts[0]
            .assignment.submissions.select_for_update()
            .order_by("pk")
            .values_list("pk", flat=True)
        )
    models = (RubricCriterion, GradingResult)
    if action in ("replace", "delete", "context"):
        models = (ReferenceAnswer, RubricCriterion, SubmissionAnswerPart, GradingResult)
    for model in models:
        rows = model.objects.filter(question_part_id__in=ids).order_by("pk")
        if lock:
            rows = rows.select_for_update()
        work[model.__name__] = [
            (pk, question, timestamp.isoformat())
            for pk, question, timestamp in rows.values_list("pk", "question_part_id", "updated_at")
        ]
    if not any(work.values()) and not (action == "replace" and ids):
        return ""
    payload = [
        action,
        intent,
        [
            (part.pk, part.updated_at.isoformat())
            for part in sorted(parts, key=lambda part: part.pk)
        ],
        work,
    ]
    encoded = json.dumps(payload, cls=DjangoJSONEncoder, sort_keys=True)
    return salted_hmac("saved-work", encoded, algorithm="sha256").hexdigest()


def confirm_change(request, parts, action, intent=None):
    version = impact_version(parts, action, intent, lock=True)
    check_impact(request.headers.get("X-Confirm-Impact", ""), version, action)


def check_impact(received, version, action):
    if not constant_time_compare(received.encode(), version.encode()):
        raise ConfirmationRequired(
            {
                "detail": "Saved work is affected. Review the change and confirm again."
                if version
                else "Saved work changed. Reload before trying again.",
                "action": action,
                "version": version,
            }
        )


def refresh_totals(assignment, affected):
    for submission in assignment.submissions.select_for_update().order_by("pk"):
        submission.total_score = calculate_submission_total(submission)
        for question_id, label in affected.get(submission.id, {}).items():
            submission.removed_questions[str(question_id)] = label
        submission.save(update_fields=("total_score", "removed_questions", "updated_at"))


def remove_work(assignment, parts, *, keep_question=False):
    labels = {part.pk: part.display_label for part in parts}
    affected = {}
    for model in (GradingResult, SubmissionAnswerPart):
        rows = model.objects.filter(question_part_id__in=labels)
        for student, question in rows.values_list("submission_id", "question_part_id"):
            affected.setdefault(student, {})[question] = labels[question]
        if keep_question:
            rows.delete()
    if keep_question:
        ReferenceAnswer.objects.filter(question_part_id__in=labels).delete()
        RubricCriterion.objects.filter(question_part_id__in=labels).delete()
    else:
        assignment.question_parts.filter(pk__in=labels).delete()
    return affected


def flag_rubric_change(question_id):
    for result in GradingResult.objects.select_for_update().filter(question_part_id=question_id):
        if RUBRIC not in result.stale_changes:
            result.stale_changes.append(RUBRIC)
        result.save(update_fields=("stale_changes", "updated_at"))


def change_marks(question, maximum):
    criteria = list(question.rubric_criteria.all())
    rows = [{"max_points": row.max_points} for row in criteria]
    try:
        scaled = scale_criteria(rows, question.max_marks, maximum)
        for criterion, row in zip(criteria, scaled):
            criterion.max_points = Decimal(row["max_points"])
            criterion.save(update_fields=("max_points", "updated_at"))

        for result in question.grading_results.all():
            if result.criterion_results:
                result.criterion_results = scale_criteria(
                    result.criterion_results, result.max_score, maximum
                )
                marks = [row["score"] for row in result.criterion_results]
                result.score = sum(map(Decimal, marks)) if None not in marks else None
            elif result.score is not None:
                if result.max_score <= 0:
                    raise ValueError("Set a positive original maximum before changing marks.")
                result.score = scale_marks(result.score, result.max_score, maximum)
            result.max_score = maximum
            if MARKS not in result.stale_changes:
                result.stale_changes.append(MARKS)
            result.save()
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc


def protect_question(request, question, changes):
    if question.part_type != QuestionPart.PartType.QUESTION:
        return
    if changes.get("part_type") == QuestionPart.PartType.CONTEXT:
        confirm_change(request, [question], "context", changes)
        return remove_work(question.assignment, [question], keep_question=True)
    if "max_marks" in changes and question.max_marks != changes["max_marks"]:
        confirm_change(request, [question], "marks", changes)
        change_marks(question, changes["max_marks"])
        return {}


def protect_rubric(request, question, changes, criterion=None):
    if (
        criterion
        and changes is not None
        and all(
            getattr(criterion, key) == value
            for key, value in changes.items()
            if key != "display_order"
        )
    ):
        return
    if criterion is None and not question.grading_results.exists():
        return
    action = "criterion" if changes is None else "rubric"
    confirm_change(request, [question], action, [criterion.pk if criterion else None, changes])
    flag_rubric_change(question.pk)
