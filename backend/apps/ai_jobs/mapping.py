"""Read the mapping schema pinned at admission, including pre-upgrade checkpoints."""

from ai.exceptions import LLMGenerationError
from ai.output_schemas import MappedAnswer
from pydantic import ValidationError as SchemaError
from rest_framework.exceptions import ValidationError

from .recipes import frozen_task


def checked_mapping(snapshot, checkpoint, expected):
    task = frozen_task(snapshot, "answer_mapping")
    schema = task.prompt("answer_mapping").response_format
    try:
        answers = schema.model_validate(checkpoint).answers
        by_key = {a.part_key: a for a in answers}
        if len(by_key) != len(answers) or set(by_key) != set(expected):
            raise LLMGenerationError("Mapping must contain each question exactly once.")
        return by_key
    except SchemaError:
        raise LLMGenerationError("Invalid saved answer mapping.") from None


def mapped_fields(answer):
    if isinstance(answer, MappedAnswer):
        extraction, placement = answer.extraction_issue, answer.mapping_issue
    else:
        extraction, placement = answer.extraction_reason, None
    return {
        "answer_text": answer.extracted_answer_text,
        "extraction_status": answer.extraction_status,
        "extraction_issue": extraction,
        "mapping_issue": placement,
    }


def saved_answer(row):
    try:
        MappedAnswer(
            part_key=str(row.question_part_id),
            extracted_answer_text=row.answer_text,
            extraction_status=row.extraction_status,
            extraction_issue=row.extraction_issue,
            mapping_issue=row.mapping_issue,
        )
    except SchemaError:
        raise ValidationError(
            "Review the saved answer and its reading status before regrading."
        ) from None
    return {
        "text": row.answer_text,
        "updated_at": row.updated_at.isoformat(),
        "revision": row.revision,
        "extraction_status": row.extraction_status,
        "extraction_issue": row.extraction_issue,
        "mapping_issue": row.mapping_issue,
    }
