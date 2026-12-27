from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class GeneratedQuestionPartSchema(BaseModel):
    part_type: Literal["context", "question"] = "question"
    source_label: str | None = Field(default=None, max_length=100)
    text: str = Field(min_length=1)
    max_marks: float | None = None
    parent_key: str | None = Field(default=None, max_length=50)
    uncertainty_reason: str | None = None
    marks_uncertain: bool = False

    @field_validator("text", "source_label", "parent_key", "uncertainty_reason")
    @classmethod
    def reject_null_characters(cls, value):
        if value is not None and "\x00" in value:
            raise ValueError("Extracted fields cannot contain null characters.")
        return value

    @field_validator("uncertainty_reason")
    @classmethod
    def clean_reason(cls, value):
        return (value or "").strip() or None

    @field_validator("max_marks")
    @classmethod
    def validate_max_marks(cls, value):
        if value is not None and (
            not Decimal(str(value)).is_finite()
            or value <= 0
            or value > 9999.99
            or Decimal(str(value)) != Decimal(str(value)).quantize(Decimal("0.01"))
        ):
            raise ValueError(
                "max_marks must be positive, at most 9999.99, and have at most two decimal places."
            )
        return value


class GeneratedQuestionSetSchema(BaseModel):
    parts: list[GeneratedQuestionPartSchema] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_extracted_parts(self):
        questions = [part for part in self.parts if part.part_type == "question"]
        if not questions:
            raise ValueError("Include at least one scored question.")
        for part in self.parts:
            if not part.text.strip():
                raise ValueError("Each item needs readable text.")
            if part.part_type == "context":
                part.max_marks = None
            elif part.marks_uncertain or part.max_marks is None:
                part.max_marks = None
                if not part.uncertainty_reason:
                    part.uncertainty_reason = "Marks are missing or unclear. Enter the total marks."
        return self


class GeneratedReferenceAnswerSchema(BaseModel):
    answer_text: str = Field(min_length=1)


class GeneratedRubricCriterionSchema(BaseModel):
    title: str = Field(min_length=1)
    description: str = Field(min_length=1)
    max_points: float = Field(gt=0, le=9999.99, allow_inf_nan=False)


class GeneratedRubricSchema(BaseModel):
    criteria: list[GeneratedRubricCriterionSchema] = Field(min_length=1)


class SubmissionAnswerMappingItemSchema(BaseModel):
    part_key: str = Field(min_length=1)
    extracted_answer_text: str = ""
    mapping_confidence: float | None = Field(default=None, ge=0, le=1)


class SubmissionAnswerMappingSchema(BaseModel):
    answers: list[SubmissionAnswerMappingItemSchema]


class GeneratedCriterionGradeSchema(BaseModel):
    criterion_id: int
    score: float = Field(ge=0, le=9999.99, allow_inf_nan=False)
    feedback: str = Field(min_length=1)


class GeneratedQuestionGradeSchema(BaseModel):
    criteria: list[GeneratedCriterionGradeSchema] = Field(min_length=1)
    feedback: str = Field(min_length=1)
    reasoning_summary: str = Field(min_length=1)
    confidence_score: float | None = Field(default=None, ge=0, le=1)
    needs_review: bool = False
