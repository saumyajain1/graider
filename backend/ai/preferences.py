"""The persisted assignment policy. Only scoring consumes these settings."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator

Policy = Literal[
    "method_credit",
    "alternative_methods",
    "require_units",
    "reasoning_credit",
    "require_working",
    "ignore_spelling",
]


def normalized_text(value: str) -> str:
    return value.replace("\r\n", "\n").replace("\r", "\n").strip()


class GradingPreferences(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True, hide_input_in_errors=True)

    mode: Literal["balanced", "strict", "lenient"] = "balanced"
    grading_instructions: str = ""
    feedback_tone: Literal["supportive_professional", "direct", "encouraging"] = (
        "supportive_professional"
    )
    feedback_detail: Literal["concise", "detailed"] = "concise"
    improvement_suggestions: bool = True
    feedback_instructions: str = Field(default="", max_length=2000)
    policies: list[Policy] = Field(default_factory=list)

    @field_validator("grading_instructions", "feedback_instructions", mode="before")
    @classmethod
    def clean_text(cls, value, info: ValidationInfo):
        if isinstance(value, str):
            if "\x00" in value:
                raise ValueError("Remove null characters.")
            cleaned = normalized_text(value)
            if info.field_name == "grading_instructions":
                # Preserve the exact bytes hashed by v3 until a meaningful edit.
                previous = (info.context or {}).get("previous")
                if isinstance(previous, str) and normalized_text(previous) == cleaned:
                    return previous
            return cleaned
        return value

    @field_validator("grading_instructions")
    @classmethod
    def instruction_limit(cls, value, info: ValidationInfo):
        # Descriptions were previously unbounded. Preserve long migrated text
        # when reading, replaying, or editing a different field.
        if len(value) > 4000 and value != (info.context or {}).get("previous"):
            raise ValueError("Use at most 4000 characters.")
        return value

    @field_validator("policies")
    @classmethod
    def ordered_policies(cls, value):
        if len(set(value)) != len(value):
            raise ValueError("Select each policy only once.")
        return sorted(value)

    @classmethod
    def stored(cls, value):
        previous = value.get("grading_instructions") if isinstance(value, dict) else None
        return cls.model_validate(value, context={"previous": previous})


def default_preferences():
    return GradingPreferences().model_dump()
