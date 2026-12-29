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


def validate_criterion_grades(question, grade):
    rows = criterion_snapshots(question)
    grades = {item.criterion_id: item for item in grade.criteria}
    if len(grades) != len(grade.criteria) or set(grades) != {row["criterion_id"] for row in rows}:
        raise LLMGenerationError("AI did not grade every rubric criterion exactly once.")
    for row in rows:
        item = grades[row["criterion_id"]]
        score = Decimal(str(item.score))
        if (
            not score.is_finite()
            or score < 0
            or score > Decimal(row["max_points"])
            or score != score.quantize(Decimal("0.01"))
            or not item.feedback.strip()
        ):
            raise LLMGenerationError("AI returned invalid rubric criterion marks or feedback.")
        row.update(
            score=str(score),
            feedback=item.feedback,
        )
    return rows


def score_answer(question, text, mapping, configuration, prompt_version, service):
    if text.strip():
        rubric = build_rubric_text(question)
        grade = operations.grade_question_part(
            question, question.reference_text, rubric, text, service=service
        )
        criteria = validate_criterion_grades(question, grade)
        feedback, reasoning, confidence, needs_review = (
            grade.feedback,
            grade.reasoning_summary,
            grade.confidence_score,
            grade.needs_review,
        )
    else:
        criteria = criterion_snapshots(question)
        feedback = (
            "No readable work was available for this question."
            if mapping.get("extraction_status") == "unreadable"
            else "No answer found for this question."
        )
        reasoning, confidence, needs_review = (
            "No usable answer was present in the submission.",
            1,
            False,
        )
        for criterion in criteria:
            criterion.update(score="0", feedback=feedback)
    return {
        "question_id": question.id,
        "grading_inputs": grade_fingerprints(
            question,
            configuration if text.strip() else None,
            prompt_version,
        ),
        **mapping,
        "criteria": criteria,
        "feedback": feedback,
        "reasoning": reasoning,
        "confidence": confidence,
        "needs_review": needs_review,
    }
