"""One atomic usage reservation per actual request; saved responses survive worker death."""

from datetime import UTC, timedelta

from ai.providers import OpenAIChatService
from django.conf import settings
from django.db import models, transaction
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.grading.models import LLMQuotaLock, LLMUsage

from .job_management import lock_coordinator
from .models import ACTIVE_STATES, RETRYABLE_STATES, AIJob, AIJobAttempt, AIJobStep, JobState
from .recipes import frozen_task


class LLMQuotaExceeded(Exception):
    pass


RESERVED_STATUSES = (
    LLMUsage.Status.PENDING,
    LLMUsage.Status.UNCERTAIN,
    LLMUsage.Status.UNMETERED,
)


def _charged_tokens(queryset):
    charge = models.Case(
        models.When(status__in=RESERVED_STATUSES, then=models.F("reserved_tokens")),
        default=models.F("total_tokens"),
        output_field=models.IntegerField(),
    )
    return queryset.aggregate(total=Coalesce(models.Sum(charge), 0))["total"]


def reserve_usage(*, user, operation, model, estimated_tokens):
    now = timezone.now().astimezone(UTC)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    month_start = day_start.replace(day=1)

    with transaction.atomic():
        # Every reservation takes this same row lock, including requests by different users.
        LLMQuotaLock.objects.select_for_update().get(pk=1)
        recent = LLMUsage.objects.filter(user=user, created_at__gte=now - timedelta(minutes=1))
        if recent.count() >= settings.GRAIDER_USER_AI_REQUESTS_PER_MINUTE:
            raise LLMQuotaExceeded(
                "You are making AI requests too quickly. Please try again shortly."
            )

        own = LLMUsage.objects.filter(user=user)
        if (
            _charged_tokens(own.filter(created_at__gte=day_start)) + estimated_tokens
            > settings.GRAIDER_USER_DAILY_TOKENS
        ):
            raise LLMQuotaExceeded("Your daily AI allowance is used up. Please try again tomorrow.")
        if (
            _charged_tokens(own.filter(created_at__gte=month_start)) + estimated_tokens
            > settings.GRAIDER_USER_MONTHLY_TOKENS
        ):
            raise LLMQuotaExceeded(
                "Your monthly AI allowance is used up. Please try again next month."
            )
        if (
            _charged_tokens(LLMUsage.objects.filter(created_at__gte=month_start)) + estimated_tokens
            > settings.GRAIDER_GLOBAL_MONTHLY_TOKENS
        ):
            raise LLMQuotaExceeded("Graider's AI allowance is used up. Please try again later.")

        return LLMUsage.objects.create(
            user=user,
            operation=operation,
            model=model,
            reserved_tokens=estimated_tokens,
        )


def finish_usage(usage, *, status, input_tokens=0, output_tokens=0, total_tokens=0, request_id=""):
    with transaction.atomic():
        LLMQuotaLock.objects.select_for_update().get(pk=1)
        row = LLMUsage.objects.select_for_update().get(pk=usage.pk)
        row.status = status
        row.input_tokens = input_tokens
        row.output_tokens = output_tokens
        row.total_tokens = total_tokens
        row.reserved_tokens = row.reserved_tokens if status in RESERVED_STATUSES else 0
        row.provider_request_id = request_id or ""
        row.completed_at = timezone.now()
        row.save(
            update_fields=(
                "status",
                "input_tokens",
                "output_tokens",
                "total_tokens",
                "reserved_tokens",
                "provider_request_id",
                "completed_at",
            )
        )
        return row


class ClaimLost(Exception):
    pass


def assert_claim(step_id, token):
    step = AIJobStep.objects.select_related("job").filter(pk=step_id).first()
    if step is None:
        raise ClaimLost()
    if (
        step.claim_token != token
        or step.state != JobState.RUNNING
        or step.lease_expires_at <= timezone.now()
    ):
        raise ClaimLost()
    if step.job.cancel_requested:
        raise ClaimLost()
    return step


class AttemptAccounting:
    def __init__(self, step, token):
        self.step_id = step.id
        self.token = token
        self.attempt_id = None

    def reserve(self, **kwargs):
        with transaction.atomic():
            lock_coordinator()
            step = assert_claim(self.step_id, self.token)
            usage = reserve_usage(**kwargs)
            attempt = AIJobAttempt.objects.create(
                step=step,
                number=step.attempts.count() + 1,
                claim_token=self.token,
                usage=usage,
                state=AIJobAttempt.State.DISPATCHED,
            )
            self.attempt_id = attempt.id
            return usage

    def finish(self, usage, *, output=None, **kwargs):
        with transaction.atomic():
            lock_coordinator()
            try:
                finish_usage(usage, **kwargs)
            except LLMUsage.DoesNotExist as exc:
                raise ClaimLost() from exc
            state = (
                AIJobAttempt.State.SUCCEEDED
                if output
                else (
                    AIJobAttempt.State.UNCERTAIN
                    if kwargs["status"] == LLMUsage.Status.UNCERTAIN
                    else AIJobAttempt.State.FAILED
                )
            )
            # Always settle usage, but a lost lease may have already published or
            # superseded this job. Never repopulate a cleared provider response.
            AIJobAttempt.objects.filter(
                pk=self.attempt_id, step__job__state__in=(*ACTIVE_STATES, *RETRYABLE_STATES)
            ).update(
                state=state,
                output=output or {},
                provider_request_id=kwargs.get("request_id") or "",
                finished_at=timezone.now(),
            )
            # A late response can resolve a lost-lease pause without repeating the charge.
            if output:
                step = AIJobStep.objects.select_related("job").filter(pk=self.step_id).first()
                if step and (
                    step.job.state == JobState.NEEDS_ATTENTION
                    and step.job.error_code == "uncertain_charge"
                    and not step.job.cancel_requested
                ):
                    step.state = JobState.QUEUED
                    step.save(update_fields=("state",))
                    AIJob.objects.filter(pk=step.job_id).update(
                        state=JobState.QUEUED,
                        error_code="",
                        error_message="",
                        updated_at=timezone.now(),
                    )


class RecipeService:
    def __init__(self, step, token, client=None):
        self.step, self.token, self.client = step, token, client

    def parse(self, **kwargs):
        operation = kwargs["operation"]
        config = frozen_task(self.step.job.input_snapshot, operation)
        response_format = config.prompt(operation).response_format
        if kwargs["response_format"] is not response_format:
            raise ValueError("Unexpected response schema for this job.")
        # Revalidate domain constraints on replay; never repeat a saved provider response.
        cached = (
            self.step.attempts.filter(
                state=AIJobAttempt.State.SUCCEEDED, usage__operation=operation
            )
            .order_by("-number")
            .first()
        )
        if cached and cached.output:
            return response_format.model_validate(cached.output)
        kwargs.update(
            user=self.step.job.owner,
            model=config.model,
            reasoning_effort=config.reasoning_effort,
            max_output_tokens=config.max_output_tokens,
            accounting=AttemptAccounting(self.step, self.token),
        )
        provider = OpenAIChatService(client=self.client, timeout_seconds=config.timeout_seconds)
        try:
            return provider.parse(**kwargs)
        finally:
            if self.client is None:
                provider.client.close()
