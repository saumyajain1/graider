from ai.exceptions import LLMConfigurationError
from ai.operations import Criterion, Part, with_context
from ai.preferences import GradingPreferences
from common.fingerprints import fingerprint

from config import ai_config


def live_parts(assignment, parts=None):
    if parts is None:
        parts = assignment.question_parts.select_related("reference_answer").prefetch_related(
            "rubric_criteria"
        )
    preferences = GradingPreferences.stored(assignment.grading_preferences)
    return with_context(
        Part(
            p.id,
            p.part_key,
            p.source_label,
            p.parent_key,
            p.part_type,
            p.text,
            p.max_marks,
            p.display_order,
            getattr(getattr(p, "reference_answer", None), "answer_text", None),
            tuple(
                Criterion(c.id, c.title, c.description, c.max_points)
                for c in p.rubric_criteria.all()
            ),
            preferences,
        )
        for p in parts
    )


def current_inputs(assignment):
    try:
        configuration = ai_config.resolve_identity("submission_grading")
    except LLMConfigurationError:
        # Keep manual work and historical results readable during misconfiguration.
        configuration = None
    for part in live_parts(assignment):
        if part.part_type == "question":
            yield part.id, grade_fingerprints(part, configuration)


def grade_fingerprints(
    question: Part, configuration: ai_config.TaskIdentity | None
) -> dict[str, str]:
    inputs = {
        "Question": [
            question.part_key,
            question.display_label,
            question.text,
            format(question.max_marks, ".2f") if question.max_marks is not None else "None",
        ],
        "Shared context": question.shared_context,
        "Reference answer": question.reference_text or "",
        # Moving a row changes presentation, not what earns marks.
        "Rubric": [
            [row.id, row.title, row.description, format(row.max_points, ".2f")]
            for row in sorted(question.criteria, key=lambda item: item.id)
        ],
    }
    if configuration is not None:
        inputs["Grading instructions"] = question.instructions
        if configuration.prompt_version >= 4:
            inputs["Grading preferences"] = question.preferences.model_dump(
                exclude={"grading_instructions"}
            )
        # Preserve the v3 digest byte-for-byte. Provider and response schema
        # were implicit for the historical OpenAI grade.v1 contract.
        model = {"model": configuration.model, "reasoning_effort": configuration.reasoning_effort}
        if configuration.provider != "openai":
            model["provider"] = configuration.provider
        inputs["Grading model"] = model
        inputs["Grading prompt"] = configuration.prompt_version
        if configuration.response_schema != "grade.v1":
            inputs["Grading prompt"] = [configuration.prompt_version, configuration.response_schema]
    return {label: fingerprint(value) for label, value in inputs.items()}
