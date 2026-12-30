import os

from ai.exceptions import LLMConfigurationError
from rest_framework.exceptions import ValidationError

PROMPT_VERSION = 3
OPERATION_OUTPUT_CAPS = {
    "question_generation": 8192,
    "reference_answer": 3072,
    "rubric_generation": 3072,
    "answer_mapping": 3072,
    "submission_grading": 2048,
}
OPERATION_REASONING_SETTINGS = {
    "question_generation": ("OPENAI_QUESTION_REASONING_EFFORT", "medium"),
    "reference_answer": ("OPENAI_REFERENCE_REASONING_EFFORT", "medium"),
    "rubric_generation": ("OPENAI_RUBRIC_REASONING_EFFORT", "medium"),
    "answer_mapping": ("OPENAI_MAPPING_REASONING_EFFORT", "low"),
    "submission_grading": ("OPENAI_GRADING_REASONING_EFFORT", "medium"),
}
VALID_REASONING_EFFORTS = {"none", "low", "medium", "high", "xhigh", "max"}


def get_reasoning_effort(operation):
    name, default = OPERATION_REASONING_SETTINGS[operation]
    value = os.getenv(name, default).strip().lower()
    if value not in VALID_REASONING_EFFORTS:
        raise LLMConfigurationError(
            f"{name} must be one of: {', '.join(sorted(VALID_REASONING_EFFORTS))}."
        )
    return value


def ai_configuration():
    tasks = {
        "question_generation": "OPENAI_QUESTION_MODEL",
        "reference_answer": "OPENAI_ARTIFACT_MODEL",
        "rubric_generation": "OPENAI_ARTIFACT_MODEL",
        "answer_mapping": "OPENAI_MAPPING_MODEL",
        "submission_grading": "OPENAI_GRADING_MODEL",
    }
    try:
        return {
            task: {
                "model": os.getenv(variable, "gpt-6-luna"),
                "reasoning_effort": get_reasoning_effort(task),
            }
            for task, variable in tasks.items()
        }
    except LLMConfigurationError as exc:
        raise ValidationError("Invalid AI model/reasoning configuration.") from exc
