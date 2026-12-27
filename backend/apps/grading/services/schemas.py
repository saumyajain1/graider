import re
from decimal import Decimal
from typing import ClassVar, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

MATH_INSTRUCTIONS = (
    r" Use plain text for ordinary arithmetic. Use LaTeX for stacked fractions, roots "
    r"and multi-line derivations. Use balanced \( ... \) inline and \[ ... \] for display "
    r"math, never dollar delimiters. When mapping student work, preserve mistakes, "
    r"formula order and line breaks. Flag ambiguous symbols in extraction_reason "
    r"and keep readable work even when notation is malformed."
)

MATH_WARNING = "Check unmatched math delimiters in the saved text."


def math_warning(text):
    closing = None
    for token in re.findall(r"\\(?:\\|[()[\]])", text):
        if token == r"\\":
            continue
        if closing and token == closing:
            closing = None
        elif not closing and token in (r"\(", r"\["):
            closing = r"\)" if token == r"\(" else r"\]"
        else:
            return MATH_WARNING
    return MATH_WARNING if closing else ""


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
            if math_warning(part.text) and MATH_WARNING not in (part.uncertainty_reason or ""):
                part.uncertainty_reason = " ".join(
                    filter(None, [part.uncertainty_reason, MATH_WARNING])
                )
            if part.part_type == "context":
                part.max_marks = None
            elif part.marks_uncertain or part.max_marks is None:
                part.max_marks = None
                if not part.uncertainty_reason:
                    part.uncertainty_reason = "Marks are missing or unclear. Enter the total marks."
        return self


class MathOutput(BaseModel):
    @property
    def math_issue(self):
        return math_warning(getattr(self, self.math_field))


class GeneratedReferenceAnswerSchema(MathOutput):
    math_field: ClassVar[str] = "answer_text"
    answer_text: str = Field(min_length=1)


class GeneratedRubricCriterionSchema(MathOutput):
    math_field: ClassVar[str] = "description"
    title: str = Field(min_length=1)
    description: str = Field(min_length=1)
    max_points: float = Field(gt=0, le=9999.99, allow_inf_nan=False)


class GeneratedRubricSchema(BaseModel):
    criteria: list[GeneratedRubricCriterionSchema] = Field(min_length=1)


class SubmissionAnswerMappingItemSchema(BaseModel):
    model_config = {"extra": "forbid"}
    part_key: str = Field(min_length=1)
    extracted_answer_text: str
    extraction_status: Literal["readable", "partial", "blank", "unreadable"]
    extraction_reason: str | None
    mapping_confidence: float | None = Field(default=None, ge=0, le=1)

    @model_validator(mode="after")
    def validate_transcription(self):
        if "\x00" in self.extracted_answer_text or "\x00" in (self.extraction_reason or ""):
            raise ValueError("The transcription cannot contain null characters.")
        usable = bool(self.extracted_answer_text.strip())
        if usable != (self.extraction_status in ("readable", "partial")):
            raise ValueError("The extraction status must match the available work.")
        self.extraction_reason = (self.extraction_reason or "").strip() or None
        if self.extraction_status in ("partial", "unreadable") and not self.extraction_reason:
            raise ValueError("Explain the specific difficulty reading the answer.")
        if self.extraction_status == "blank" and self.extraction_reason:
            raise ValueError("Use unreadable for work that could not be transcribed.")
        if math_warning(self.extracted_answer_text) and MATH_WARNING not in (
            self.extraction_reason or ""
        ):
            self.extraction_reason = " ".join(filter(None, [self.extraction_reason, MATH_WARNING]))
        return self


class SubmissionAnswerMappingSchema(BaseModel):
    model_config = {"extra": "forbid"}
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

    @model_validator(mode="after")
    def flag_math(self):
        if any(
            math_warning(text)
            for text in [self.feedback, *(item.feedback for item in self.criteria)]
        ):
            self.needs_review = True
        return self
