"""Versioned job envelopes and per-task provider contracts, independent of live inputs."""

from ai import prompts
from ai.exceptions import LLMConfigurationError
from ai.preferences import GradingPreferences

from config import ai_config

from .models import AIJob

SNAPSHOT_VERSION = 2
# These describe the publishable checkpoints, not the provider response schemas.
OUTPUT_VERSIONS = {
    AIJob.Operation.QUESTIONS: 3,
    AIJob.Operation.REFERENCES: 1,
    AIJob.Operation.RUBRIC: 3,
    AIJob.Operation.GRADE: 5,
    AIJob.Operation.BATCH: 1,
}


def required_tasks(snapshot: dict) -> tuple[str, ...]:
    match snapshot["operation"]:
        case AIJob.Operation.QUESTIONS:
            return ("question_generation",)
        case AIJob.Operation.REFERENCES:
            return ("reference_answer",)
        case AIJob.Operation.RUBRIC:
            return ("rubric_generation",)
        case AIJob.Operation.GRADE:
            answers = snapshot["submission"].get("saved_answers")
            if not answers:
                return ("answer_mapping", "submission_grading")
            if any(row["text"].strip() for row in answers.values()):
                return ("submission_grading",)
            return ()
        case AIJob.Operation.BATCH:
            return ()
    raise LLMConfigurationError("Unknown job operation.")


def freeze(snapshot: dict, cache: dict) -> None:
    """Resolve each task once across a batch, even for mixed initial and saved work."""
    configuration = {}
    for task in required_tasks(snapshot):
        if task not in cache:
            config = ai_config.resolve_task(task)
            ai_config.provider_key(config.provider)
            cache[task] = config.model_dump(mode="json")
        configuration[task] = cache[task]
    snapshot.update(
        snapshot_version=SNAPSHOT_VERSION,
        output_schema_version=OUTPUT_VERSIONS[snapshot["operation"]],
        configuration=configuration,
    )


def frozen_task(snapshot: dict, operation: str) -> ai_config.TaskConfig:
    data = snapshot["configuration"][operation]
    if snapshot["snapshot_version"] == 1:
        # v1 stored only the model and effort. Pin the historical defaults for
        # previously unsaved transport limits, never a new deployment's values.
        if not isinstance(data, dict) or data.keys() != {"model", "reasoning_effort"}:
            raise LLMConfigurationError("Invalid legacy configuration.")
        version = snapshot["prompt_version"]
        data = {
            **data,
            "provider": "openai",
            "prompt_version": version,
            "response_schema": prompts.get_prompt(operation, version).schema_id,
            "max_output_tokens": ai_config.HISTORICAL_CAPS[operation],
            "timeout_seconds": 60.0,
        }
    return ai_config.read_task(operation, data)


def supported(job: AIJob) -> bool:
    snapshot = job.input_snapshot
    try:
        version = snapshot["snapshot_version"]
        if (
            type(version) is not int
            or version not in (1, SNAPSHOT_VERSION)
            or version != job.version
            or snapshot["operation"] != job.operation
            or type(snapshot["output_schema_version"]) is not int
            or (
                snapshot["output_schema_version"] != OUTPUT_VERSIONS[job.operation]
                and not (
                    job.operation == AIJob.Operation.GRADE
                    and snapshot["output_schema_version"] == 4
                )
            )
            or (version == 1 and snapshot["prompt_version"] != prompts.BASELINE_VERSION)
            or not isinstance(snapshot["configuration"], dict)
        ):
            return False
        if job.operation == AIJob.Operation.GRADE and snapshot["output_schema_version"] == 5:
            for row in snapshot["submission"].get("saved_answers", {}).values():
                if (
                    not {
                        "text",
                        "updated_at",
                        "revision",
                        "extraction_status",
                        "extraction_issue",
                        "mapping_issue",
                    }
                    <= row.keys()
                ):
                    return False
        tasks = required_tasks(snapshot)
        if version == SNAPSHOT_VERSION and snapshot["configuration"].keys() != set(tasks):
            return False
        for operation in tasks:
            task = frozen_task(snapshot, operation)
            if (
                operation == "answer_mapping"
                and snapshot["output_schema_version"] == 4
                and task.response_schema != "mapping.v1"
            ):
                return False
            if operation == "submission_grading" and task.prompt_version >= 4:
                stored = snapshot["assignment"]["grading_preferences"]
                if GradingPreferences.stored(stored).model_dump() != stored:
                    return False
    except (LLMConfigurationError, KeyError, TypeError, AttributeError, ValueError):
        return False
    return True
