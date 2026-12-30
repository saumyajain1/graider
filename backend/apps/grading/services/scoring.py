from decimal import Decimal

from ai import operations
from ai.exceptions import LLMGenerationError

from .freshness import grade_fingerprints


def build_rubric_text(question_part):
    return "\n".join(
        f"- criterion_id={criterion.id}: {criterion.title} ({criterion.max_points} pts): {criterion.description}"
        for criterion in question_part.criteria
    )


def criterion_snapshots(question):
    return [
        {
            "criterion_id": criterion.id,
            "title": criterion.title,
            "description": criterion.description,
            "max_points": str(criterion.max_points),
            "score": None,
            "feedback": "",
        }
        for criterion in question.criteria
    ]


def criterion_total(rows, maximum: Decimal) -> Decimal | None:
    """Validate saved allocations and scores, retaining incomplete manual grades."""
    total = allocated = Decimal(0)
    missing = False
    ids = set()
    try:
        for row in rows:
            key = row["criterion_id"]
            limit = Decimal(str(row["max_points"]))
            if (
                type(key) is not int
                or key in ids
                or not limit.is_finite()
                or limit <= 0
                or limit != limit.quantize(Decimal("0.01"))
            ):
                raise ValueError
            ids.add(key)
            allocated += limit
            if row["score"] is None:
                missing = True
                continue
            score = Decimal(str(row["score"]))
            if (
                not score.is_finite()
                or not 0 <= score <= limit
                or score != score.quantize(Decimal("0.01"))
            ):
                raise ValueError
            total += score
        if not ids or allocated != maximum:
            raise ValueError
    except (ArithmeticError, TypeError, KeyError, ValueError) as exc:
        raise ValueError(
            "Check the rubric allocations and enter scores within each maximum."
        ) from exc
    return None if missing else total


def validate_criterion_grades(question, grade):
    rows = criterion_snapshots(question)
    grades = {item.criterion_id: item for item in grade.criteria}
    if len(grades) != len(grade.criteria) or set(grades) != {row["criterion_id"] for row in rows}:
        raise LLMGenerationError("AI did not grade every rubric criterion exactly once.")
    for row in rows:
        item = grades[row["criterion_id"]]
        score = Decimal(str(item.score))
        if not item.feedback.strip():
            raise LLMGenerationError("AI returned invalid rubric criterion marks or feedback.")
        row.update(
            score=str(score),
            feedback=item.feedback,
        )
    try:
        criterion_total(rows, Decimal(question.max_marks))
    except ValueError as exc:
        raise LLMGenerationError("AI returned invalid rubric criterion marks or feedback.") from exc
    return rows


def score_answer(question, text, mapping, configuration, service):
    if text.strip():
        rubric = build_rubric_text(question)
        grade = operations.grade_question_part(
            question,
            question.reference_text,
            rubric,
            text,
            service=service,
            prompt_version=configuration.prompt_version,
        )
        criteria = validate_criterion_grades(question, grade)
        feedback, reasoning, confidence, needs_review = (
            grade.feedback,
            grade.reasoning_summary,
            grade.confidence_score,
            grade.needs_review,
        )
    else:
        return automatic_zero(question, mapping)
    return {
        "question_id": question.id,
        "grading_inputs": grade_fingerprints(question, configuration),
        **mapping,
        "criteria": criteria,
        "feedback": feedback,
        "reasoning": reasoning,
        "confidence": confidence,
        "needs_review": needs_review,
    }


def automatic_zero(question, mapping):
    unreadable = mapping.get("extraction_status") == "unreadable"
    feedback = (
        "No readable work was available for this question."
        if unreadable
        else "No answer found for this question."
    )
    criteria = criterion_snapshots(question)
    for criterion in criteria:
        criterion.update(score="0", feedback=feedback, origin="automatic", confidence=5)
    return {
        "question_id": question.id,
        "grading_inputs": grade_fingerprints(question, None),
        **mapping,
        "criteria": criteria,
        "feedback": feedback,
        "reasoning": feedback,
        "confidence": None,
        "needs_review": False,
    }
