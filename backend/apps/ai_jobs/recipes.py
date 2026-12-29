from ai import operations

from apps.grading.services.freshness import grade_fingerprints
from apps.grading.services.submission_workflow import (
    build_rubric_text,
    criterion_snapshots,
    validate_criterion_grades,
)

from .models import AIJob


def execute_recipe(step, service):
    job = step.job
    assignment = operations.from_snapshot(job.input_snapshot)
    questions = assignment.questions
    pdf_key = job.input_snapshot.get("pdf_key")
    if job.operation == AIJob.Operation.QUESTIONS:
        return operations.generate_question_parts(
            assignment, service=service, pdf_key=pdf_key
        ).model_dump(mode="json")
    if step.key == "map":
        mapping = operations.map_submission_answers(
            assignment,
            job.input_snapshot["submission"]["text"],
            questions,
            service=service,
            pdf_key=pdf_key,
        )
        keys = [item.part_key for item in mapping.answers]
        if len(keys) != len(set(keys)) or set(keys) != {q.part_key for q in questions}:
            from ai.exceptions import LLMGenerationError

            raise LLMGenerationError("Mapping must contain each question exactly once.")
        return mapping.model_dump(mode="json")
    question_id = int(step.key.split(":")[-1])
    question = next(q for q in questions if q.id == question_id)
    if job.operation == AIJob.Operation.REFERENCES:
        return operations.generate_reference_answer(
            assignment, question, service=service
        ).model_dump(mode="json")
    if job.operation == AIJob.Operation.RUBRIC:
        return operations.generate_rubric_criteria(
            question,
            question.reference_text or "",
            service=service,
        ).model_dump(mode="json")
    saved_answers = job.input_snapshot["submission"].get("saved_answers")
    if saved_answers:
        mapping = {}
        text = saved_answers[str(question.id)]["text"]
    else:
        mapped = job.steps.get(key="map").checkpoint["answers"]
        answer = next(row for row in mapped if row["part_key"] == question.part_key)
        mapping = {
            "answer_text": answer["extracted_answer_text"],
            "mapping_confidence": answer["mapping_confidence"],
            "extraction_status": answer["extraction_status"],
            "extraction_reason": answer["extraction_reason"] or "",
        }
        text = mapping["answer_text"]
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
            job.input_snapshot["configuration"]["submission_grading"] if text.strip() else None,
            job.input_snapshot["prompt_version"],
        ),
        **mapping,
        "criteria": criteria,
        "feedback": feedback,
        "reasoning": reasoning,
        "confidence": confidence,
        "needs_review": needs_review,
    }
