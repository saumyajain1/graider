from ai import operations

from apps.grading.services.scoring import score_answer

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
    return score_answer(
        question,
        text,
        mapping,
        job.input_snapshot["configuration"]["submission_grading"],
        job.input_snapshot["prompt_version"],
        service,
    )
