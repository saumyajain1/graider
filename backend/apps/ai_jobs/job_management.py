"""Durable admission/control only. Execution and provider calls belong to the worker."""

from typing import TypedDict

from ai.exceptions import LLMConfigurationError
from common.confirmation import ConfirmationRequired, check_impact
from common.fingerprints import fingerprint
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import APIException, NotFound, ValidationError

from apps.assignments.models import Assignment
from apps.grading.models import GradingResult, StudentSubmission

from .job_inputs import (
    capture_inputs,
    execution_plan,
    inputs_unchanged,
    setup_parts,
)
from .models import (
    ACTIVE_STATES,
    RETRYABLE_STATES,
    AIJob,
    AIJobAttempt,
    AIJobCoordinator,
    AIJobStep,
    AIJobTarget,
    JobState,
)
from .notifications import notify_worker
from .recipes import freeze, supported


class JobOptions(TypedDict, total=False):
    replace_existing: bool
    use_pdf: bool
    regrade: bool
    question_part_id: int | None
    answer_updated_at: str


class JobConflict(APIException):
    status_code = 409
    default_detail = "Another AI job already covers this target."

    def __init__(self, detail=None, code="job_conflict"):
        super().__init__({"code": code, "detail": detail or self.default_detail}, code=code)


class QueueFull(APIException):
    status_code = 429
    default_detail = "The AI job queue is full. Wait for existing jobs to finish."


class WorkerUnavailable(APIException):
    status_code = 503
    default_detail = "The background AI worker is unavailable. Please try again shortly."


def lock_coordinator():
    # Created by the migration, not lazily inserted during competing admissions.
    AIJobCoordinator.objects.select_for_update().get(pk=1)


def clear_job_content(job):
    """Under the coordinator lock, discard recipes once replay is no longer possible."""
    options = job.input_snapshot.get("options", {})
    receipt = {
        "options": {
            key: options[key] for key in ("question_part_id", "replace_existing") if key in options
        }
    }
    # The only permitted replacement of an immutable recipe is this one-way reduction.
    AIJob.objects.filter(pk=job.pk).update(input_snapshot=receipt)
    job.input_snapshot = receipt
    job.steps.exclude(checkpoint={}).update(checkpoint={})
    AIJobAttempt.objects.filter(step__job=job).exclude(output={}).update(output={})


def check_capacity(owner, additional):
    executable = AIJob.objects.filter(state__in=ACTIVE_STATES).exclude(
        operation=AIJob.Operation.BATCH
    )
    if (
        executable.count() + additional > settings.GRAIDER_AI_GLOBAL_QUEUE_LIMIT
        or executable.filter(owner=owner).count() + additional
        > settings.GRAIDER_AI_USER_QUEUE_LIMIT
    ):
        raise QueueFull()


def validate_targets(keys, *, exclude_jobs=()):
    if (
        AIJobTarget.objects.filter(key__in=keys, active=True)
        .exclude(job_id__in=exclude_jobs)
        .exists()
    ):
        raise JobConflict()


def create_job(
    owner, assignment, operation, snapshot, *, submission=None, parent=None, key=None, intent=""
):
    steps, targets = execution_plan(snapshot)
    job = AIJob.objects.create(
        owner=owner,
        assignment=assignment,
        submission=submission,
        parent=parent,
        operation=operation,
        priority=20 if operation in (AIJob.Operation.GRADE, AIJob.Operation.BATCH) else 10,
        request_key=key,
        request_fingerprint=intent,
        input_snapshot=snapshot,
        version=snapshot["snapshot_version"],
        input_fingerprint=fingerprint(snapshot),
        total_steps=len(steps),
    )
    AIJobStep.objects.bulk_create(
        [AIJobStep(job=job, key=step, position=index) for index, step in enumerate(steps)]
    )
    AIJobTarget.objects.bulk_create([AIJobTarget(job=job, key=target) for target in targets])
    return job


def confirm_regrade(intent, recipes, received, question_id):
    """Assignment and students are locked. Bind approval to inputs and grade versions."""
    students = [student for student, _, _ in recipes]
    grades = GradingResult.objects.filter(submission__in=students)
    if question_id:
        grades = grades.filter(question_part_id=question_id)
    edits = list(grades.order_by("pk").values_list("teacher_edited", flat=True))
    version = fingerprint(
        [
            intent,
            edits,
            [
                (student.pk, student.updated_at.isoformat(), snapshot)
                for student, snapshot, _ in recipes
            ],
        ]
    )
    if received == version:
        return
    label = students[0].student_name if len(students) == 1 else "Class"
    if question_id:
        part = next(p for p in recipes[0][1]["parts"] if p["id"] == question_id)
        label += " · " + (part["source_label"] or part["part_key"])
    warning = ConfirmationRequired()
    warning.detail = {
        "code": "confirmation_required",
        "action": "regrade",
        "detail": "Review the scope before replacing saved grades.",
        "version": version,
        "student_count": len(students),
        "grade_count": len(edits),
        "teacher_count": sum(edits),
        "target_label": label,
    }
    raise warning


def replay(owner, key, intent):
    if key:
        job = AIJob.objects.filter(owner=owner, request_key=key).first()
        if job and job.request_fingerprint != intent:
            raise JobConflict(
                "This idempotency key was used for a different request.", "key_reused"
            )
        return job
    return None


def enqueue_job(
    *,
    owner,
    operation,
    assignment_id,
    submission_id=None,
    options: JobOptions | None = None,
    request_key=None,
    confirmation_version="",
    check_worker=None,
):
    """Return (job, created). An entire batch is admitted or nothing is written.

    Called by AI endpoints only after worker readiness is established. Admission neither contacts AI nor consumes a token reservation.
    """
    if operation not in AIJob.Operation.values:
        raise ValidationError("Unknown AI operation.")
    options = dict(options or {})
    allowed = (
        {"question_part_id", "replace_existing"}
        if operation in (AIJob.Operation.REFERENCES, AIJob.Operation.RUBRIC)
        else {"replace_existing", "use_pdf"}
        if operation == AIJob.Operation.QUESTIONS
        else {"regrade", "question_part_id", "answer_updated_at"}
        if operation == AIJob.Operation.GRADE
        else {"regrade"}
        if operation == AIJob.Operation.BATCH
        else set()
    )
    if set(options) - allowed:
        raise ValidationError("Unsupported options for this AI operation.")
    if any(
        type(value) is not bool
        for name, value in options.items()
        if name not in ("question_part_id", "answer_updated_at")
    ):
        raise ValidationError("Replacement and regrading options must be booleans.")
    if options.get("question_part_id") is not None and (
        type(options["question_part_id"]) is not int or options["question_part_id"] <= 0
    ):
        raise ValidationError("Question ID must be a positive integer.")
    if request_key is not None and (
        not isinstance(request_key, str) or not request_key.strip() or len(request_key) > 128
    ):
        raise ValidationError("Idempotency key must contain between 1 and 128 characters.")
    if (operation == AIJob.Operation.GRADE) != (submission_id is not None):
        raise ValidationError("A submission ID is required only for single-submission grading.")
    # Normalize explicit defaults so semantically identical requests replay the same job.
    if operation in (AIJob.Operation.REFERENCES, AIJob.Operation.RUBRIC):
        options = {
            "replace_existing": options.get("replace_existing", False),
            "question_part_id": options.get("question_part_id"),
        }
    elif operation == AIJob.Operation.QUESTIONS:
        options = {
            "replace_existing": options.get("replace_existing", False),
            "use_pdf": options.get("use_pdf", False),
        }
    elif operation in (AIJob.Operation.GRADE, AIJob.Operation.BATCH):
        if options.get("question_part_id") is not None:
            if not options.get("regrade") or not isinstance(options.get("answer_updated_at"), str):
                raise ValidationError("Explicitly regrade the saved answer version.")
        elif "answer_updated_at" in options:
            raise ValidationError("Choose a question to regrade.")
        else:
            options = {"regrade": options.get("regrade", False)}
    intent = fingerprint(
        {
            "operation": operation,
            "assignment_id": assignment_id,
            "submission_id": submission_id,
            "options": options,
        }
    )
    # Check before the wake socket, and again under the coordinator for a concurrent retry.
    if previous := replay(owner, request_key, intent):
        return previous, False
    if check_worker:
        check_worker()
    with transaction.atomic():
        lock_coordinator()
        if previous := replay(owner, request_key, intent):
            return previous, False
        transaction.on_commit(notify_worker)
        assignment = (
            Assignment.objects.select_for_update().filter(pk=assignment_id, teacher=owner).first()
        )
        if assignment is None:
            raise NotFound()
        submissions = []
        if operation in (AIJob.Operation.GRADE, AIJob.Operation.BATCH):
            queryset = (
                StudentSubmission.objects.select_for_update(of=("self",))
                .filter(assignment=assignment)
                .order_by("id")
            )
            if operation == AIJob.Operation.GRADE:
                submission = queryset.filter(pk=submission_id).first()
                if submission is None:
                    raise NotFound()
                submissions = [submission]
            else:
                if options["regrade"]:
                    queryset = queryset.exclude(grading_status="finalized").filter(
                        finalized_at__isnull=True
                    )
                else:
                    queryset = queryset.filter(
                        grading_status__in=("pending", "failed"), grading_results__isnull=True
                    )
                # Inspect only limit+1 rows before rejecting an oversized batch.
                submissions = list(queryset[: settings.GRAIDER_AI_MAX_BATCH_SUBMISSIONS + 1])
                if len(submissions) > settings.GRAIDER_AI_MAX_BATCH_SUBMISSIONS:
                    limit = settings.GRAIDER_AI_MAX_BATCH_SUBMISSIONS
                    raise ValidationError(
                        "Too many eligible submissions for one grading batch. "
                        f"The limit is {limit}. Grade students individually using the actions in Submissions."
                    )
                if not submissions:
                    raise ValidationError("There are no eligible submissions to grade.")
            if (
                not options.get("question_part_id")
                and assignment.question_parts.filter(part_type="question").count()
                > settings.GRAIDER_AI_MAX_GRADING_QUESTIONS
            ):
                raise ValidationError("Too many questions for background grading.")
            for submission in submissions:
                if submission.grading_status == "grading":
                    raise JobConflict("This submission is already being graded.", "active_job")
                if (
                    submission.grading_status not in ("pending", "failed")
                    and not options["regrade"]
                ):
                    raise JobConflict("Choose explicit regrading to replace existing grades.")
                if submission.finalized_at is not None or submission.grading_status == "finalized":
                    raise JobConflict("Reopen this finalized submission before regrading.")
            if (
                not options["regrade"]
                and GradingResult.objects.filter(submission__in=submissions).exists()
            ):
                raise JobConflict("Choose explicit regrading to replace saved grades.")
        configuration = {}
        # The locked assignment has one marking guide for every child in this batch.
        parts = setup_parts(assignment)
        recipes = []
        for submission in submissions or [None]:
            if submission is not None:
                submission.assignment = assignment
            child_operation = AIJob.Operation.GRADE if submissions else operation
            recipe = capture_inputs(assignment, child_operation, options, submission, parts=parts)
            try:
                freeze(recipe, configuration)
            except LLMConfigurationError:
                raise WorkerUnavailable(
                    "AI is temporarily unavailable. Check the deployment configuration."
                ) from None
            _, targets = execution_plan(recipe)
            if "impact" in recipe:
                action = "replace" if operation == AIJob.Operation.QUESTIONS else "regenerate"
                check_impact(confirmation_version, recipe["impact"], action)
            recipes.append((submission, recipe, targets))
        check_capacity(owner, len(recipes))
        validate_targets([key for _, _, keys in recipes for key in keys])
        if options.get("regrade"):
            confirm_regrade(intent, recipes, confirmation_version, options.get("question_part_id"))
        if operation == AIJob.Operation.BATCH:
            batch_snapshot = capture_inputs(assignment, operation, options, parts=parts)
            freeze(batch_snapshot, configuration)
            batch_snapshot["submission_ids"] = [submission.id for submission in submissions]
            parent = create_job(
                owner, assignment, operation, batch_snapshot, key=request_key, intent=intent
            )
            children = [
                create_job(
                    owner,
                    assignment,
                    AIJob.Operation.GRADE,
                    recipe,
                    submission=submission,
                    parent=parent,
                )
                for submission, recipe, _ in recipes
            ]
            parent.total_steps = sum(child.total_steps for child in children)
            parent.save(update_fields=("total_steps", "updated_at"))
            return parent, True
        submission, recipe, _ = recipes[0]
        return create_job(
            owner,
            assignment,
            operation,
            recipe,
            submission=submission,
            key=request_key,
            intent=intent,
        ), True


def owned_job(owner, job_id):
    job = AIJob.objects.filter(owner=owner, pk=job_id).first()
    if job is None:
        raise NotFound()
    return job


def cancel_job(*, owner, job_id):
    with transaction.atomic():
        lock_coordinator()

        transaction.on_commit(notify_worker)
        job = owned_job(owner, job_id)
        if job.state == JobState.CANCELLED:
            return job
        if job.state not in ACTIVE_STATES:
            raise JobConflict("This job has finished; its published results are preserved.")
        work = list(job.children.all()) if job.operation == AIJob.Operation.BATCH else [job]
        now = timezone.now()
        for child in work:
            if child.state not in ACTIVE_STATES:
                continue
            child.cancel_requested = True
            # Hold target claims until the worker acknowledges an in-flight request.
            if child.state != JobState.RUNNING:
                child.state = JobState.CANCELLED
                child.finished_at = now
                child.targets.update(active=False)
                child.steps.exclude(state=JobState.SUCCEEDED).update(state=JobState.CANCELLED)
            child.save(update_fields=("cancel_requested", "state", "finished_at", "updated_at"))
        if job.operation == AIJob.Operation.BATCH:
            job.cancel_requested = True
            if not job.children.filter(state__in=ACTIVE_STATES).exists():
                job.state = JobState.CANCELLED
                job.finished_at = now
            job.save(update_fields=("cancel_requested", "state", "finished_at", "updated_at"))
        return job


def retry_job(*, owner, job_id, confirm_possible_charge=False):
    """Explicit resume retains checkpoints, attempts, and all previous usage records."""
    stale = []
    with transaction.atomic():
        lock_coordinator()

        transaction.on_commit(notify_worker)
        job = owned_job(owner, job_id)
        if job.state not in RETRYABLE_STATES or job.cancel_requested:
            raise JobConflict("Only failed, quota-paused or attention-required jobs can resume.")
        work = (
            list(job.children.filter(state__in=RETRYABLE_STATES))
            if job.operation == AIJob.Operation.BATCH
            else [job]
        )
        if not work:
            raise JobConflict("There are no unfinished child jobs to resume.")
        if not supported(job) or any(not supported(child) for child in work if child != job):
            raise JobConflict("This job version is unsupported. Start a new request.")
        if (
            AIJobAttempt.objects.filter(
                step__job__in=work,
                state__in=(AIJobAttempt.State.DISPATCHED, AIJobAttempt.State.UNCERTAIN),
            )
            .exclude(step__state=JobState.SUCCEEDED)
            .exists()
            and not confirm_possible_charge
        ):
            raise JobConflict(
                "A previous request may have been charged. Confirm possible additional charges to retry.",
                "possible_charge",
            )
        for child in work:
            snapshot = child.input_snapshot
            if child.assignment_id is None or (
                child.operation == AIJob.Operation.GRADE and child.submission_id is None
            ):
                stale.append(child)
                continue
            try:
                current = capture_inputs(
                    child.assignment,
                    child.operation,
                    snapshot["options"],
                    child.submission,
                )
                if fingerprint(snapshot) != child.input_fingerprint or not inputs_unchanged(
                    snapshot, current
                ):
                    stale.append(child)
            except ValidationError:
                stale.append(child)
        if stale:
            for child in stale:
                child.state = JobState.SUPERSEDED
                child.finished_at = timezone.now()
                child.targets.update(active=False)
                child.save(update_fields=("state", "finished_at", "updated_at"))
                clear_job_content(child)
            if job.operation == AIJob.Operation.BATCH:
                # One stale student must not strand other paused/failed students.
                remaining = (
                    job.children.exclude(pk__in=[child.id for child in stale])
                    .filter(state__in=(*ACTIVE_STATES, *RETRYABLE_STATES))
                    .exists()
                )
                job.state = JobState.NEEDS_ATTENTION if remaining else JobState.SUPERSEDED
                job.finished_at = None if remaining else timezone.now()
                job.save(update_fields=("state", "finished_at", "updated_at"))
        else:
            check_capacity(owner, sum(child.state not in ACTIVE_STATES for child in work))
            keys = list(AIJobTarget.objects.filter(job__in=work).values_list("key", flat=True))
            validate_targets(keys, exclude_jobs=[child.id for child in work])
            for child in work:
                child.targets.update(active=True)
                child.steps.exclude(state=JobState.SUCCEEDED).update(
                    state=JobState.QUEUED,
                    claim_token=None,
                    lease_expires_at=None,
                    heartbeat_at=None,
                    finished_at=None,
                )
                child.state = JobState.QUEUED
                child.finished_at = None
                child.retry_after = None
                child.error_code = ""
                child.error_message = ""
                child.save(
                    update_fields=(
                        "state",
                        "finished_at",
                        "retry_after",
                        "error_code",
                        "error_message",
                        "updated_at",
                    )
                )
            if job.operation == AIJob.Operation.BATCH:
                job.state = JobState.QUEUED
                job.finished_at = None
                job.error_code = ""
                job.error_message = ""
                job.save(
                    update_fields=(
                        "state",
                        "finished_at",
                        "error_code",
                        "error_message",
                        "updated_at",
                    )
                )
            elif job.parent_id:
                AIJob.objects.filter(pk=job.parent_id).update(
                    state=JobState.QUEUED, finished_at=None, updated_at=timezone.now()
                )
    if stale:
        raise JobConflict(
            "Job inputs changed or were deleted. Start a new request using current inputs."
        )
    return job
