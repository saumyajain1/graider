from decimal import Decimal

from ai.operations import from_snapshot
from common.fingerprints import fingerprint

from apps.assignments.models import Assignment, QuestionPart
from apps.assignments.questions import build_part_key
from apps.grading.models import (
    GradingResult,
    ReferenceAnswer,
    RubricCriterion,
    StudentSubmission,
    SubmissionAnswerPart,
)
from apps.grading.services.review import calculate_submission_total
from apps.grading.services.saved_work import flag_rubric_change, refresh_totals, remove_work
from apps.grading.services.scoring import automatic_zero, criterion_total

from .job_inputs import capture_inputs, inputs_unchanged
from .mapping import checked_mapping, mapped_fields
from .models import AIJob
from .recipes import frozen_task, required_tasks


def inputs_match(job):
    from rest_framework.exceptions import ValidationError

    if not job.assignment_id or (job.operation == AIJob.Operation.GRADE and not job.submission_id):
        return False
    assignment = Assignment.objects.filter(pk=job.assignment_id, teacher_id=job.owner_id).first()
    if not assignment:
        return False
    submission = (
        StudentSubmission.objects.filter(pk=job.submission_id, assignment=assignment).first()
        if job.submission_id
        else None
    )
    if job.submission_id and (
        not submission or submission.grading_status in ("grading", "finalized")
    ):
        return False
    try:
        snapshot = capture_inputs(
            assignment,
            job.operation,
            job.input_snapshot["options"],
            submission,
        )
        return fingerprint(job.input_snapshot) == job.input_fingerprint and inputs_unchanged(
            job.input_snapshot, snapshot
        )
    except ValidationError:
        return False


def lock_inputs(job):
    # The caller owns the coordinator lock and transaction. Lock rows before the
    # final comparison, including parent rows that protect insertion via FK locks.
    Assignment.objects.select_for_update().get(pk=job.assignment_id)
    parts = list(QuestionPart.objects.select_for_update().filter(assignment_id=job.assignment_id))
    list(ReferenceAnswer.objects.select_for_update().filter(question_part__in=parts))
    list(RubricCriterion.objects.select_for_update().filter(question_part__in=parts))
    if job.operation in (AIJob.Operation.QUESTIONS, AIJob.Operation.RUBRIC):
        # A teacher can save a grade while the worker is waiting for a provider.
        # Lock in review-save order before comparing the impact a second time.
        list(
            StudentSubmission.objects.select_for_update()
            .filter(assignment_id=job.assignment_id)
            .order_by("pk")
            .values_list("pk", flat=True)
        )
        list(
            GradingResult.objects.select_for_update()
            .filter(question_part__in=parts)
            .order_by("pk")
            .values_list("pk", flat=True)
        )
        list(
            SubmissionAnswerPart.objects.select_for_update()
            .filter(question_part__in=parts)
            .order_by("pk")
            .values_list("pk", flat=True)
        )
    if job.submission_id:
        StudentSubmission.objects.select_for_update().get(pk=job.submission_id)
        list(GradingResult.objects.select_for_update().filter(submission_id=job.submission_id))
        list(
            SubmissionAnswerPart.objects.select_for_update().filter(submission_id=job.submission_id)
        )


def publish(job):
    """Called only inside a guarded short transaction; no provider calls here."""
    snapshot = job.input_snapshot
    tasks = {name: frozen_task(snapshot, name) for name in required_tasks(snapshot)}

    def parse(task, data):
        return tasks[task].prompt(task).response_format.model_validate(data)

    checkpoints = {step.key: step.checkpoint for step in job.steps.all()}
    if job.operation == AIJob.Operation.QUESTIONS:
        parsed = parse("question_generation", checkpoints["extract"])
        assignment = job.assignment
        if job.input_snapshot["options"]["replace_existing"]:
            affected = remove_work(assignment, list(assignment.question_parts.all()))
            refresh_totals(assignment, affected)
        ids = []
        for index, part in enumerate(parsed.parts):
            key = build_part_key(assignment)
            question = QuestionPart.objects.create(
                assignment=assignment,
                part_key=key,
                source_label=(part.source_label or key).strip(),
                parent_key=part.parent_key or "",
                part_type=part.part_type,
                text=part.text,
                max_marks=Decimal(str(part.max_marks)) if part.max_marks is not None else None,
                display_order=index,
                created_by_ai=True,
                uncertainty_reason=part.uncertainty_reason or "",
            )
            ids.append(question.id)
        return {"assignment_id": assignment.id, "question_ids": ids}
    if job.operation in (AIJob.Operation.REFERENCES, AIJob.Operation.RUBRIC):
        for key, data in checkpoints.items():
            question_id = int(key.split(":")[-1])
            if job.operation == AIJob.Operation.REFERENCES:
                parsed = parse("reference_answer", data)
                answer, created = ReferenceAnswer.objects.get_or_create(
                    question_part_id=question_id,
                    defaults={"answer_text": parsed.answer_text, "source": "ai"},
                )
                if not created:
                    answer.answer_text = parsed.answer_text
                    answer.source = "ai"
                    answer.version += 1
                    answer.save()
            else:
                parsed = parse("rubric_generation", data)
                flag_rubric_change(question_id)
                RubricCriterion.objects.filter(question_part_id=question_id).delete()
                RubricCriterion.objects.bulk_create(
                    [
                        RubricCriterion(
                            question_part_id=question_id,
                            title=row.title,
                            description=row.description,
                            max_points=Decimal(str(row.max_points)),
                            display_order=index,
                            created_by_ai=True,
                        )
                        for index, row in enumerate(parsed.criteria)
                    ]
                )
        return {"assignment_id": job.assignment_id}
    submission = job.submission
    questions = {q.id: q for q in from_snapshot(snapshot).questions}
    mapping = (
        checked_mapping(snapshot, checkpoints["map"], {q.part_key for q in questions.values()})
        if "answer_mapping" in tasks
        else None
    )
    for key, data in checkpoints.items():
        if key == "map":
            continue
        question_id = data["question_id"]
        question = questions[question_id]
        if mapping is not None:
            fields = mapped_fields(mapping[question.part_key])
            if fields["answer_text"] != data["answer_text"]:
                raise ValueError("Graded text differs from the saved mapping.")
            SubmissionAnswerPart.objects.create(
                submission=submission, question_part_id=question_id, **fields
            )
        else:
            fields = snapshot["submission"]["saved_answers"][str(question_id)]
        if snapshot["output_schema_version"] == 4 and "Grading model" not in data["grading_inputs"]:
            # Older regrade checkpoints omitted the reading status. The original
            # text and timestamp have already been checked under the row lock.
            status = (
                fields.get("extraction_status")
                or submission.answer_parts.get(question_part_id=question_id).extraction_status
            )
            data = automatic_zero(question, {"extraction_status": status})
        maximum = QuestionPart.objects.get(pk=question_id).max_marks
        result, _ = GradingResult.objects.get_or_create(
            submission=submission,
            question_part_id=question_id,
            defaults={"max_score": maximum},
        )
        result.max_score = maximum
        result.criterion_results = data["criteria"]
        result.score = criterion_total(result.criterion_results, maximum)
        result.feedback = data["feedback"]
        result.teacher_edited = False
        result.grading_inputs = data["grading_inputs"]
        # Keep a private receipt for the actual calls after checkpoint cleanup.
        # A deterministic zero never used the scoring model.
        result.ai_provenance = {
            name: config.model_dump(mode="json")
            for name, config in tasks.items()
            if name != "submission_grading" or "Grading model" in result.grading_inputs
        }
        result.stale_changes = []
        result.reasoning_summary = data["reasoning"]
        result.confidence_score = data["confidence"]
        result.needs_review = data["needs_review"]
        result.save()
    if not job.input_snapshot["options"].get("question_part_id"):
        submission.removed_questions = {}
    submission.total_score = calculate_submission_total(submission)
    submission.grading_status = "graded"
    submission.last_error = ""
    submission.save(
        update_fields=(
            "total_score",
            "grading_status",
            "last_error",
            "removed_questions",
            "updated_at",
        )
    )
    return {"submission_id": submission.id, "assignment_id": job.assignment_id}
