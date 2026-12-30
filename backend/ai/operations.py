from __future__ import annotations

import re
from dataclasses import dataclass, replace
from decimal import Decimal

from . import prompts
from .exceptions import LLMGenerationError
from .preferences import GradingPreferences


@dataclass(frozen=True)
class Criterion:
    id: int
    title: str
    description: str
    max_points: Decimal


@dataclass(frozen=True)
class Part:
    id: int
    part_key: str
    source_label: str
    parent_key: str
    part_type: str
    text: str
    max_marks: Decimal | None
    display_order: int
    reference_text: str | None
    criteria: tuple[Criterion, ...]
    preferences: GradingPreferences
    shared_context: str = ""

    @property
    def instructions(self):
        return self.preferences.grading_instructions

    @property
    def display_label(self):
        return self.source_label or self.part_key


@dataclass(frozen=True)
class AssignmentInput:
    title: str
    course_name: str
    raw_assignment_text: str
    parts: tuple[Part, ...] = ()

    @property
    def questions(self):
        return tuple(p for p in self.parts if p.part_type == "question")


def with_context(parts):
    ordered = sorted(parts, key=lambda p: (p.display_order, p.id))
    return tuple(replace(p, shared_context=build_shared_context(p, ordered)) for p in ordered)


def snapshot_preferences(source: dict) -> GradingPreferences:
    if "grading_preferences" in source:
        return GradingPreferences.stored(source["grading_preferences"])
    # Pre-policy jobs sent the exact original description, including whitespace.
    return GradingPreferences().model_copy(update={"grading_instructions": source["description"]})


def from_snapshot(snapshot: dict) -> AssignmentInput:
    source = snapshot["assignment"]
    preferences = snapshot_preferences(source)
    parts = [
        Part(
            row["id"],
            row["part_key"],
            row["source_label"],
            row["parent_key"],
            row["part_type"],
            row["text"],
            Decimal(row["max_marks"]) if row["max_marks"] is not None else None,
            row["display_order"],
            row["reference"]["text"] if row["reference"] else None,
            tuple(
                Criterion(c["id"], c["title"], c["description"], Decimal(c["max_points"]))
                for c in row["rubric"]
            ),
            preferences,
        )
        for row in snapshot["parts"]
    ]
    return AssignmentInput(
        source["title"], source["course_name"], source["text"], with_context(parts)
    )


SHARED_REFERENCE_RE = re.compile(
    r"\b(?:from the previous (?:question|part)|previous (?:question|part)|last part|above|"
    r"same function|this function|that function|previous results|defined above)\b",
    re.IGNORECASE,
)
SPECIFIC_LABEL_REFERENCE_RE = re.compile(
    r"\b(?:question|part)\s*\[?(?P<label>\d+(?:\.\d+)*)\]?",
    re.IGNORECASE,
)


def normalize_source_label(value: str | None):
    if not value:
        return ""
    label = value.strip()
    label = label.strip("[]()")
    label = re.sub(r"\s+", "", label)
    return label


def parent_label_from_source_label(source_label: str | None):
    normalized = normalize_source_label(source_label)
    if "." in normalized:
        return normalized.split(".", 1)[0]
    return normalized


def build_shared_context(question_part: Part, parts: list[Part]):
    group_key = question_part.parent_key or parent_label_from_source_label(
        question_part.source_label
    )
    blocks = []
    seen = set()

    def append_block(title: str, text: str):
        normalized = text.strip()
        if not normalized or normalized == question_part.text.strip():
            return
        if normalized in seen:
            return
        seen.add(normalized)
        blocks.append(f"{title}:\n{text}")

    if group_key:
        explicit_contexts = [
            p
            for p in parts
            if p.part_type == "context" and p.parent_key == group_key and p.id != question_part.id
        ]
        for context_part in explicit_contexts:
            append_block(f"Shared context {context_part.display_label}", context_part.text)

    question_text = question_part.text
    referenced_labels = {
        normalize_source_label(match.group("label"))
        for match in SPECIFIC_LABEL_REFERENCE_RE.finditer(question_text)
    }

    sibling_questions = [
        p
        for p in parts
        if p.part_type == "question"
        and p.id != question_part.id
        and (not group_key or group_key == p.parent_key)
    ]
    if referenced_labels:
        for sibling in sibling_questions:
            if normalize_source_label(sibling.source_label) in referenced_labels:
                append_block(f"Referenced question {sibling.display_label}", sibling.text)

    if SHARED_REFERENCE_RE.search(question_text) and group_key:
        previous_sibling = next(
            (
                p
                for p in reversed(sibling_questions)
                if p.display_order < question_part.display_order
            ),
            None,
        )
        first_sibling = next(iter(sibling_questions), None)
        if previous_sibling is not None:
            append_block(f"Previous part {previous_sibling.display_label}", previous_sibling.text)
        if first_sibling is not None:
            append_block(f"Shared group anchor {first_sibling.display_label}", first_sibling.text)

    return "\n\n".join(blocks)


def _parse(service, operation, version, *inputs, pdf_key=None):
    prompt = prompts.get_prompt(operation, version)
    return service.parse(
        operation=operation,
        pdf_key=pdf_key,
        response_format=prompt.response_format,
        **prompt.render(*inputs),
    )


def generate_question_parts(
    assignment: AssignmentInput, *, service, pdf_key=None, prompt_version=prompts.BASELINE_VERSION
):
    return _parse(
        service, "question_generation", prompt_version, assignment, pdf_key, pdf_key=pdf_key
    )


def generate_reference_answer(
    assignment: AssignmentInput,
    question_part: Part,
    *,
    service,
    prompt_version=prompts.BASELINE_VERSION,
):
    return _parse(service, "reference_answer", prompt_version, assignment, question_part)


def generate_rubric_criteria(
    question_part: Part,
    reference_answer_text: str,
    *,
    service,
    prompt_version=prompts.BASELINE_VERSION,
):
    parsed = _parse(
        service, "rubric_generation", prompt_version, question_part, reference_answer_text
    )
    validate_generated_rubric(question_part, parsed)
    return parsed


def validate_generated_rubric(question_part, parsed):
    points = [Decimal(str(criterion.max_points)) for criterion in parsed.criteria]
    if (
        question_part.max_marks is None
        or question_part.max_marks <= 0
        or not points
        or any(
            not point.is_finite() or point <= 0 or point != point.quantize(Decimal("0.01"))
            for point in points
        )
        or sum(points) != question_part.max_marks
    ):
        raise LLMGenerationError("Generated rubric points do not match the question total.")


def map_submission_answers(
    assignment: AssignmentInput,
    submission_text: str,
    question_parts: list[Part],
    *,
    service,
    prompt_version=prompts.BASELINE_VERSION,
    pdf_key=None,
):
    return _parse(
        service,
        "answer_mapping",
        prompt_version,
        assignment,
        question_parts,
        submission_text,
        pdf_key=pdf_key,
    )


def grade_question_part(
    question_part: Part,
    reference_answer_text: str,
    rubric_text: str,
    extracted_answer_text: str,
    *,
    service,
    prompt_version=prompts.BASELINE_VERSION,
):
    return _parse(
        service,
        "submission_grading",
        prompt_version,
        question_part,
        reference_answer_text,
        rubric_text,
        extracted_answer_text,
    )
