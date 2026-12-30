from ai import operations

from apps.grading.services.scoring import score_answer

from .mapping import checked_mapping, mapped_fields
from .models import AIJob
from .recipes import frozen_task


def execute_recipe(step, service):
    job = step.job
    snapshot = job.input_snapshot
    assignment = operations.from_snapshot(snapshot)
    questions = assignment.questions
    pdf_key = snapshot.get("pdf_key")
    if job.operation == AIJob.Operation.QUESTIONS:
        return operations.generate_question_parts(
            assignment,
            service=service,
            pdf_key=pdf_key,
            prompt_version=frozen_task(snapshot, "question_generation").prompt_version,
        ).model_dump(mode="json")
    if step.key == "map":
        mapping = operations.map_submission_answers(
            assignment,
            snapshot["submission"]["text"],
            questions,
            service=service,
            pdf_key=pdf_key,
            prompt_version=frozen_task(snapshot, "answer_mapping").prompt_version,
        )
        checked_mapping(snapshot, mapping, {q.part_key for q in questions})
        return mapping.model_dump(mode="json")
    question_id = int(step.key.split(":")[-1])
    question = next(q for q in questions if q.id == question_id)
    if job.operation == AIJob.Operation.REFERENCES:
        return operations.generate_reference_answer(
            assignment,
            question,
            service=service,
            prompt_version=frozen_task(snapshot, "reference_answer").prompt_version,
        ).model_dump(mode="json")
    if job.operation == AIJob.Operation.RUBRIC:
        return operations.generate_rubric_criteria(
            question,
            question.reference_text or "",
            prompt_version=frozen_task(snapshot, "rubric_generation").prompt_version,
            service=service,
        ).model_dump(mode="json")
    saved_answers = snapshot["submission"].get("saved_answers")
    if saved_answers:
        saved = saved_answers[str(question.id)]
        text = saved["text"]
        mapping = {"extraction_status": saved.get("extraction_status")}
    else:
        mapped = checked_mapping(
            snapshot, job.steps.get(key="map").checkpoint, {q.part_key for q in questions}
        )
        answer = mapped[question.part_key]
        text = answer.extracted_answer_text
        mapping = mapped_fields(answer)
        if snapshot["output_schema_version"] == 4:
            # Preserve v4's exact checkpoint contract for admitted jobs.
            mapping = {
                "answer_text": text,
                "mapping_confidence": answer.mapping_confidence,
                "extraction_status": answer.extraction_status,
                "extraction_reason": answer.extraction_reason or "",
            }
    return score_answer(
        question,
        text,
        mapping,
        frozen_task(snapshot, "submission_grading") if text.strip() else None,
        service,
    )
