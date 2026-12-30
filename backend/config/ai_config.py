"""Resolve only the tasks needed at admission. Never consult deployment settings on replay."""

import os
from typing import Literal

from ai import prompts
from ai.exceptions import LLMConfigurationError
from django.conf import settings
from pydantic import BaseModel, ConfigDict, Field, ValidationError

# A named profile takes precedence over legacy OPENAI_*_MODEL variables, even
# when a deployment still has all the old defaults populated in its .env.
PROFILES = {
    "openai_primary": ("openai", "gpt-6-luna"),
    "openai_mini": ("openai", "gpt-5.4-mini"),
}
DEFAULT_AI_PROFILE: str | None = None
TASK_PROFILE_OVERRIDES: dict[str, str] = {}
TASK_PROMPT_VERSIONS = {
    "question_generation": 3,
    "reference_answer": 3,
    "rubric_generation": 3,
    "answer_mapping": 3,
    "submission_grading": 3,
}

OPERATION_OUTPUT_CAPS = {
    "question_generation": 8192,
    "reference_answer": 3072,
    "rubric_generation": 3072,
    "answer_mapping": 3072,
    "submission_grading": 2048,
}
LEGACY_MODELS = {
    "question_generation": "OPENAI_QUESTION_MODEL",
    "reference_answer": "OPENAI_ARTIFACT_MODEL",
    "rubric_generation": "OPENAI_ARTIFACT_MODEL",
    "answer_mapping": "OPENAI_MAPPING_MODEL",
    "submission_grading": "OPENAI_GRADING_MODEL",
}
OPERATION_REASONING_SETTINGS = {
    "question_generation": ("OPENAI_QUESTION_REASONING_EFFORT", "medium"),
    "reference_answer": ("OPENAI_REFERENCE_REASONING_EFFORT", "medium"),
    "rubric_generation": ("OPENAI_RUBRIC_REASONING_EFFORT", "medium"),
    "answer_mapping": ("OPENAI_MAPPING_REASONING_EFFORT", "low"),
    "submission_grading": ("OPENAI_GRADING_REASONING_EFFORT", "medium"),
}
VALID_REASONING_EFFORTS = {"none", "low", "medium", "high", "xhigh", "max"}


class TaskIdentity(BaseModel):
    """Only the settings that can change the meaning of a successful result."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid", hide_input_in_errors=True)

    provider: Literal["openai"]
    model: str = Field(max_length=100, pattern=r"^(?:ft:)?(?:gpt-[0-9]|o[0-9])[a-zA-Z0-9._:-]*$")
    prompt_version: int
    response_schema: str
    reasoning_effort: str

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
    if (
        task.reasoning_effort not in VALID_REASONING_EFFORTS
        or task.max_output_tokens > OPERATION_OUTPUT_CAPS[operation]
    ):
        raise LLMConfigurationError("Unsupported AI task settings.")
    return task


def get_reasoning_effort(operation: str) -> str:
    name, default = OPERATION_REASONING_SETTINGS[operation]
    value = os.getenv(name, default).strip().lower()
    if value not in VALID_REASONING_EFFORTS:
        raise LLMConfigurationError(f"Invalid {name}.")
    return value


def resolve_identity(operation: str) -> TaskIdentity:
    """Task env > task source override > deployment env/default > legacy OpenAI.

    GRAIDER_AI_<OPERATION>_{PROFILE,PROMPT_VERSION,OUTPUT_TOKENS,TIMEOUT_SECONDS}
    override the corresponding settings independently. OpenAI effort and timeout
    only apply to OpenAI. Credential checks are separate so reads stay keyless.
    """
    if operation not in OPERATION_OUTPUT_CAPS:
        raise LLMConfigurationError("Unknown AI task.")
    prefix = f"GRAIDER_AI_{operation.upper()}_"
    default = os.getenv("GRAIDER_AI_PROFILE", DEFAULT_AI_PROFILE)
    profile = os.getenv(prefix + "PROFILE", TASK_PROFILE_OVERRIDES.get(operation, default))
    if profile is None:
        provider, model = "openai", os.getenv(LEGACY_MODELS[operation], "gpt-6-luna")
    elif profile in PROFILES:
        provider, model = PROFILES[profile]
    else:
        raise LLMConfigurationError("Unknown AI profile.")
    if provider != "openai":
        raise LLMConfigurationError("Unsupported AI provider.")
    try:
        version = int(os.getenv(prefix + "PROMPT_VERSION", TASK_PROMPT_VERSIONS[operation]))
        return TaskIdentity(
            provider=provider,
            model=model,
            prompt_version=version,
            response_schema=prompts.get_prompt(operation, version).schema_id,
            reasoning_effort=get_reasoning_effort(operation),
        )
    except (ValueError, TypeError, KeyError):
        raise LLMConfigurationError("Invalid AI model or prompt settings.") from None


def resolve_task(operation: str) -> TaskConfig:
    identity = resolve_identity(operation)
    prefix = f"GRAIDER_AI_{operation.upper()}_"
    cap = OPERATION_OUTPUT_CAPS[operation]
    try:
        timeout = float(
            os.getenv(prefix + "TIMEOUT_SECONDS", os.getenv("OPENAI_TIMEOUT_SECONDS", "60"))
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


def provider_key() -> str:
    key = os.getenv("OPENAI_API_KEY", "").strip()
    if not key:
        raise LLMConfigurationError("AI credentials are unavailable.")
    return key
