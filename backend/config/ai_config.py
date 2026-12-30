"""Resolve only the tasks needed at admission. Never consult deployment settings on replay."""

import os
from dataclasses import dataclass
from typing import Literal

from ai import prompts
from ai.exceptions import LLMConfigurationError
from django.conf import settings
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

# A named profile takes precedence over legacy OPENAI_*_MODEL variables, even
# when a deployment still has all the old defaults populated in its .env.
PROFILES = {
    "claude_primary": ("anthropic", "claude-haiku-5-5"),
    "openai_primary": ("openai", "gpt-6-luna"),
    "openai_mini": ("openai", "gpt-5.4-mini"),
}
DEFAULT_AI_PROFILE = "openai_primary"


@dataclass(frozen=True)
class TaskDefaults:
    prompt_version: int
    effort: Literal["low", "medium"]
    output_tokens: int
    legacy_model: str
    legacy_effort: str
    timeout_seconds: float = 60.0
    profile: str | None = None


# The prompt registry owns the corresponding schema. Legacy names are suffixes
# of OPENAI_<name>_MODEL and OPENAI_<name>_REASONING_EFFORT.
TASKS = {
    "question_generation": TaskDefaults(3, "low", 8192, "QUESTION", "QUESTION"),
    "reference_answer": TaskDefaults(3, "medium", 3072, "ARTIFACT", "REFERENCE"),
    "rubric_generation": TaskDefaults(3, "medium", 3072, "ARTIFACT", "RUBRIC"),
    "answer_mapping": TaskDefaults(3, "medium", 3072, "MAPPING", "MAPPING"),
    "submission_grading": TaskDefaults(3, "medium", 2048, "GRADING", "GRADING"),
}

# Immutable historical allowances for v1 reconstruction and v2 replay.
HISTORICAL_CAPS = {
    "question_generation": 8192,
    "reference_answer": 3072,
    "rubric_generation": 3072,
    "answer_mapping": 3072,
    "submission_grading": 2048,
}
VALID_REASONING_EFFORTS = {"none", "low", "medium", "high", "xhigh", "max"}


class TaskIdentity(BaseModel):
    """Only the settings that can change the meaning of a successful result."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid", hide_input_in_errors=True)

    provider: Literal["openai", "anthropic"]
    model: str
    prompt_version: int
    response_schema: str
    reasoning_effort: str | None

    @model_validator(mode="after")
    def supported_model(self):
        # Pre-Haiku snapshots omitted Claude effort. Never silently switch models.
        if (self.provider, self.model, self.reasoning_effort) == (
            "anthropic",
            "claude-sonnet-4-6",
            None,
        ):
            return self
        if (self.provider, self.model) not in PROFILES.values():
            raise ValueError("Unsupported model.")
        if self.provider == "anthropic":
            if self.reasoning_effort not in ("low", "medium"):
                raise ValueError("Unsupported Claude effort.")
        elif self.reasoning_effort not in VALID_REASONING_EFFORTS or (
            self.model == "gpt-5.4-mini" and self.reasoning_effort == "max"
        ):
            raise ValueError("Unsupported reasoning effort.")
        return self

    def prompt(self, operation: str) -> prompts.Prompt:
        prompt = prompts.get_prompt(operation, self.prompt_version)
        if prompt.schema_id != self.response_schema:
            raise LLMConfigurationError("Incompatible AI response schema.")
        return prompt


class TaskConfig(TaskIdentity):
    max_output_tokens: int = Field(gt=0)
    timeout_seconds: float = Field(gt=0, allow_inf_nan=False)


def read_task(operation: str, data: dict) -> TaskConfig:
    """Validate persisted values without reading a current profile, key or limit."""
    try:
        task = TaskConfig.model_validate(data)
    except ValidationError:
        raise LLMConfigurationError("Invalid AI task configuration.") from None
    task.prompt(operation)
    if task.max_output_tokens > max(
        HISTORICAL_CAPS.get(operation, 0), TASKS[operation].output_tokens
    ):
        raise LLMConfigurationError("Unsupported AI task settings.")
    return task


def resolve_identity(operation: str) -> TaskIdentity:
    """Task env > task source override > deployment env > legacy > source default.

    A named profile replaces legacy model selection. Only OpenAI uses legacy
    effort and timeout overrides. Credential checks are separate for keyless reads.
    """
    if operation not in TASKS:
        raise LLMConfigurationError("Unknown AI task.")
    task = TASKS[operation]
    prefix = f"GRAIDER_AI_{operation.upper()}_"
    profile = os.getenv(prefix + "PROFILE", task.profile or os.getenv("GRAIDER_AI_PROFILE"))
    try:
        provider, model = PROFILES[DEFAULT_AI_PROFILE if profile is None else profile]
    except KeyError:
        raise LLMConfigurationError("Unknown AI profile.") from None
    effort_name = prefix + "REASONING_EFFORT"
    if provider == "openai":
        if profile is None:
            model = os.getenv(f"OPENAI_{task.legacy_model}_MODEL", model)
        if effort_name not in os.environ:
            effort_name = f"OPENAI_{task.legacy_effort}_REASONING_EFFORT"
    effort = os.getenv(effort_name, task.effort).strip().lower()
    if effort not in VALID_REASONING_EFFORTS:
        raise LLMConfigurationError(f"Invalid {effort_name}.")
    try:
        version = int(os.getenv(prefix + "PROMPT_VERSION", task.prompt_version))
        return TaskIdentity(
            provider=provider,
            model=model,
            prompt_version=version,
            response_schema=prompts.get_prompt(operation, version).schema_id,
            reasoning_effort=effort,
        )
    except (ValueError, TypeError, KeyError):
        raise LLMConfigurationError("Invalid AI model or prompt settings.") from None


def resolve_task(operation: str) -> TaskConfig:
    identity = resolve_identity(operation)
    prefix = f"GRAIDER_AI_{operation.upper()}_"
    task = TASKS[operation]
    cap = task.output_tokens
    try:
        timeout = float(
            os.getenv(
                prefix + "TIMEOUT_SECONDS",
                os.getenv("OPENAI_TIMEOUT_SECONDS", task.timeout_seconds)
                if identity.provider == "openai"
                else task.timeout_seconds,
            )
        )
        allowance = int(os.getenv(prefix + "OUTPUT_TOKENS", cap))
    except (ValueError, TypeError, KeyError):
        raise LLMConfigurationError("Invalid AI task settings.") from None
    if allowance > cap:
        raise LLMConfigurationError("AI output limit exceeds the task allowance.")
    return read_task(
        operation,
        {
            **identity.model_dump(),
            "max_output_tokens": min(settings.GRAIDER_MAX_OUTPUT_TOKENS, allowance),
            "timeout_seconds": timeout,
        },
    )


def provider_key(provider: str) -> str:
    name = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}[provider]
    key = os.getenv(name, "").strip()
    if not key:
        raise LLMConfigurationError("AI credentials are unavailable.")
    return key


PROVIDER_LABELS = {"openai": "OpenAI", "anthropic": "Claude (Anthropic)"}


def provider_labels() -> dict[str, str]:
    labels = {}
    for operation in TASKS:
        try:
            provider = resolve_task(operation).provider
            labels[operation] = PROVIDER_LABELS[provider]
        except LLMConfigurationError:
            labels[operation] = "Unavailable"
    return labels
