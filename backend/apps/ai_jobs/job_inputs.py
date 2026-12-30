"""Capture JSON-only execution recipes. Never create a provider client here."""

from copy import deepcopy
from decimal import Decimal
from pathlib import Path

from ai.preferences import GradingPreferences
from common.fingerprints import fingerprint
from django.conf import settings
from rest_framework.exceptions import ValidationError

from apps.assignments.models import QuestionPart
from apps.assignments.readiness import REVIEW_REQUIRED
from apps.grading.services.review import (
    SubmissionNotReadyError,
    validate_submission_ready_for_grading,
)
from apps.grading.services.saved_work import impact_version

from .mapping import saved_answer
from .models import AIJob


def inputs_unchanged(original, current):
    """Independent artifact jobs guard their own targets and all question context."""
    # Rebuild only teacher-owned inputs. The complete immutable envelope is
    # checked separately against its admission fingerprint.
    metadata = {"snapshot_version", "prompt_version", "output_schema_version", "configuration"}

    def comparable(snapshot):
        value = {key: item for key, item in snapshot.items() if key not in metadata}
        source = snapshot["assignment"]
        assignment = dict(source)
        if snapshot["operation"] == AIJob.Operation.GRADE:
            # Pre-policy snapshots used the description. A saved blank needs no policy.
            answers = snapshot["submission"].get("saved_answers")
            if answers and original.get("output_schema_version") == 4:
                # Pre-upgrade regrades only bound text and the row timestamp.
                value["submission"] = {
                    **snapshot["submission"],
                    "saved_answers": {
                        key: {"text": row["text"], "updated_at": row["updated_at"]}
                        for key, row in answers.items()
                    },
                }
            if not answers or any(row["text"].strip() for row in answers.values()):
                if "grading_preferences" not in source:
                    assignment["grading_preferences"] = GradingPreferences.stored(
                        {"grading_instructions": source["description"]}
                    ).model_dump()
            else:
                assignment.pop("grading_preferences", None)
            assignment.pop("description", None)
            assignment.pop("updated_at", None)
        return {**value, "assignment": assignment}

    original, current = comparable(original), comparable(current)
    if original["operation"] not in (AIJob.Operation.REFERENCES, AIJob.Operation.RUBRIC):
        return fingerprint(original) == fingerprint(current)
    # Freeze admission's targets: a missing-only job must not gain new work later.
    targets = {int(key.rsplit(":", 1)[-1]) for key in execution_plan(original)[0]}
    projected = []
    for snapshot in (original, current):
        value = deepcopy(snapshot)
        for part in value["parts"]:
            if part["id"] not in targets:
                part["reference"] = None
                part["rubric"] = []
        projected.append(value)
    return fingerprint(projected[0]) == fingerprint(projected[1])


def pdf_input(field, enabled, label):
    if not field or not field.name.lower().endswith(".pdf"):
        raise ValidationError(f"Add {label} text before continuing.")
    if not enabled:
        raise ValidationError(f"PDF processing is disabled. Add {label} text before continuing.")
    # Uploads receive unique, immutable keys, even when the original names match.
    return field.name


def setup_parts(assignment):
    return list(
        assignment.question_parts.select_related("reference_answer")
        .prefetch_related("rubric_criteria")
        .order_by("display_order", "id")
    )


def capture_inputs(assignment, operation, options, submission=None, *, parts=None):
    if parts is None:
        parts = setup_parts(assignment)
    if operation != AIJob.Operation.QUESTIONS and any(part.approval_pending for part in parts):
        raise ValidationError(REVIEW_REQUIRED)
    questions = [part for part in parts if part.part_type == QuestionPart.PartType.QUESTION]
    pdf_key = None
    if operation == AIJob.Operation.QUESTIONS and not assignment.raw_assignment_text.strip():
        if assignment.source_file and not options.get("use_pdf"):
            raise ValidationError("Choose Extract from PDF to process the original file.")
        pdf_key = pdf_input(
            assignment.source_file, settings.GRAIDER_ASSIGNMENT_PDF_ENABLED, "assignment"
        )
    elif operation == AIJob.Operation.QUESTIONS and options.get("use_pdf"):
        raise ValidationError(
            "The assignment has edited text. Review the source before extracting."
        )
    if (
        operation == AIJob.Operation.QUESTIONS
        and parts
        and not options.get("replace_existing", False)
    ):
        raise ValidationError(
            "Explicitly choose replacement before extracting over existing questions."
        )
    if operation in (AIJob.Operation.REFERENCES, AIJob.Operation.RUBRIC) and not questions:
        raise ValidationError("Add scored questions before generating answers or rubrics.")
    question_id = options.get("question_part_id")
    if question_id and not any(part.id == question_id for part in questions):
        raise ValidationError(
            {"code": "invalid_scope", "detail": "Choose a scored question from this assignment."}
        )
    saved_answers = {}
    if operation == AIJob.Operation.GRADE:
        try:
            validate_submission_ready_for_grading(submission, parts)
        except SubmissionNotReadyError as exc:
            raise ValidationError(str(exc)) from exc
        answers = submission.answer_parts.all()
        if question_id:
            answers = answers.filter(question_part_id=question_id)
        saved_answers = {str(row.question_part_id): saved_answer(row) for row in answers}
        if question_id:
            target = saved_answers.get(str(question_id))
            if not target or target["updated_at"] != options.get("answer_updated_at"):
                raise ValidationError(
                    {
                        "code": "stale_answer" if target else "missing_mapping",
                        "detail": "Reload and review the current answer before regrading.",
                    }
                )
            if not submission.grading_results.filter(question_part_id=question_id).exists():
                raise ValidationError("Grade the submission before regrading a question.")
        elif saved_answers:
            if set(saved_answers) != {str(q.id) for q in questions}:
                raise ValidationError(
                    {
                        "code": "missing_mapping",
                        "detail": "The saved answers no longer match all questions. Review the assignment before regrading.",
                    }
                )
        elif submission.grading_results.exists() and options.get("regrade"):
            raise ValidationError(
                {
                    "code": "missing_mapping",
                    "detail": "This submission has no saved mapping. Review the existing grades before proceeding.",
                }
            )
        elif submission.response_file and submission.response_file.name.lower().endswith(".pdf"):
            pdf_key = pdf_input(
                submission.response_file, settings.GRAIDER_SUBMISSION_PDF_ENABLED, "submission"
            )
        elif not submission.raw_response_text.strip():
            raise ValidationError("Provide a student response before grading.")
    snapshot = {
        "operation": operation,
        "options": options,
        "assignment": {
            "id": assignment.id,
            "title": assignment.title,
            "course_name": assignment.course_name,
            "updated_at": assignment.updated_at.isoformat(),
            "source_name": Path(assignment.source_file.name).name if assignment.source_file else "",
            "description": assignment.description,
            "text": assignment.raw_assignment_text,
            "source_filename": assignment.source_original_filename,
        },
        "parts": [
            {
                "id": part.id,
                "part_key": part.part_key,
                "source_label": part.source_label,
                "parent_key": part.parent_key,
                "part_type": part.part_type,
                "text": part.text,
                "max_marks": str(part.max_marks) if part.max_marks is not None else None,
                "display_order": part.display_order,
                "updated_at": part.updated_at.isoformat(),
                "reference": (
                    {
                        "id": part.reference_answer.id,
                        "text": part.reference_answer.answer_text,
                        "version": part.reference_answer.version,
                        "source": part.reference_answer.source,
                        "updated_at": part.reference_answer.updated_at.isoformat(),
                    }
                    if hasattr(part, "reference_answer")
                    else None
                ),
                "rubric": [
                    {
                        "id": criterion.id,
                        "title": criterion.title,
                        "description": criterion.description,
                        "max_points": str(criterion.max_points),
                        "display_order": criterion.display_order,
                        "updated_at": criterion.updated_at.isoformat(),
                    }
                    for criterion in part.rubric_criteria.all()
                ],
            }
            for part in parts
        ],
    }
    if operation == AIJob.Operation.GRADE:
        snapshot["assignment"]["grading_preferences"] = GradingPreferences.stored(
            assignment.grading_preferences
        ).model_dump()
        del snapshot["assignment"]["description"]
    if operation == AIJob.Operation.QUESTIONS and options.get("replace_existing"):
        snapshot["impact"] = impact_version(parts, "replace", options)
    elif operation == AIJob.Operation.RUBRIC:
        # Freeze the same affected set for confirmation and background publication.
        targets = [
            part
            for part in questions
            if (not question_id or part.id == question_id)
            and (options.get("replace_existing") or not part.rubric_criteria.all())
        ]
        snapshot["impact"] = impact_version(targets, "rubric", options)
    if submission is not None:
        snapshot["submission"] = {
            "id": submission.id,
            "text": "" if saved_answers or pdf_key else submission.raw_response_text,
            "finalized_at": submission.finalized_at.isoformat()
            if submission.finalized_at
            else None,
            # A publication guard for edits to prior grades while regrading is in progress.
            "published_results": [
                {"id": row.id, "updated_at": row.updated_at.isoformat()}
                for row in submission.grading_results.order_by("id")
                if not question_id or row.question_part_id == question_id
            ],
        }
        if saved_answers:
            snapshot["submission"]["saved_answers"] = saved_answers
    if pdf_key:
        snapshot["pdf_key"] = pdf_key
    return snapshot


def execution_plan(snapshot):
    operation = snapshot["operation"]
    questions = [p for p in snapshot["parts"] if p["part_type"] == "question"]
    options = snapshot["options"]
    if options.get("question_part_id"):
        questions = [p for p in questions if p["id"] == options["question_part_id"]]
    if operation == AIJob.Operation.QUESTIONS:
        return ["extract"], [f"questions:{snapshot['assignment']['id']}"]
    if operation == AIJob.Operation.GRADE:
        mapping = [] if "saved_answers" in snapshot["submission"] else ["map"]
        return mapping + [f"grade:{p['id']}" for p in questions], [
            f"grade:{snapshot['submission']['id']}"
        ]
    if operation == AIJob.Operation.BATCH:
        return [], []
    if not options.get("replace_existing", False):
        if operation == AIJob.Operation.REFERENCES:
            questions = [
                p for p in questions if not p["reference"] or not p["reference"]["text"].strip()
            ]
        else:
            questions = [p for p in questions if not p["rubric"]]
    if not questions:
        raise ValidationError("Nothing to generate. Explicitly choose replacement to regenerate.")
    if any(
        not p["text"].strip() or not p["max_marks"] or Decimal(p["max_marks"]) <= 0
        for p in questions
    ):
        raise ValidationError("Set question text and positive total marks before generating.")
    if operation == AIJob.Operation.RUBRIC and any(
        not p["reference"] or not p["reference"]["text"].strip() for p in questions
    ):
        raise ValidationError(
            "Generate or create a reference answer before generating rubric criteria."
        )
    return [f"{operation}:{p['id']}" for p in questions], [
        f"{operation}:{p['id']}" for p in questions
    ]
