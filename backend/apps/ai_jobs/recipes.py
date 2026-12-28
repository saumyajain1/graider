"""Replay existing prompt builders against frozen inputs, without live ORM reads."""

from decimal import Decimal
from types import SimpleNamespace

from apps.grading.services import generation, grading_pipeline
from apps.grading.services.submission_workflow import (
    build_rubric_text,
    criterion_snapshots,
    validate_criterion_grades,
)

from .models import AIJob
from .snapshots import fingerprint


class FrozenRows(list):
    def all(self):
        return self

    def filter(self, **conditions):
        def matches(row):
            for key, value in conditions.items():
                field, _, operator = key.partition("__")
                actual = getattr(row, field)
                if operator == "lt":
                    if not actual < value:
                        return False
                elif actual != value:
                    return False
            return True

        return FrozenRows(row for row in self if matches(row))

    def exclude(self, **conditions):
        excluded = self.filter(**conditions)
        return FrozenRows(row for row in self if row not in excluded)

    def order_by(self, *fields):
        rows = list(self)
        for field in reversed(fields):
            rows.sort(
                key=lambda row: getattr(row, field.lstrip("-")), reverse=field.startswith("-")
            )
        return FrozenRows(rows)

    def first(self):
        return self[0] if self else None


def frozen_assignment(snapshot, owner):
    source = snapshot["assignment"]
    assignment = SimpleNamespace(
        id=source["id"],
        teacher=owner,
        title=source["title"],
        description=source["description"],
        course_name=source["course_name"],
        raw_assignment_text=source["text"],
        source_file="document.pdf" if snapshot.get("pdf_key") else source["source_name"],
    )
    parts = FrozenRows()
    for row in snapshot["parts"]:
        part = SimpleNamespace(
            **{
                key: row[key]
                for key in (
                    "id",
                    "part_key",
                    "source_label",
                    "parent_key",
                    "part_type",
                    "text",
                    "display_order",
                )
            }
        )
        part.assignment = assignment
        part.max_marks = Decimal(row["max_marks"]) if row["max_marks"] is not None else None
        part.display_label = part.source_label or part.part_key
        part.rubric_criteria = FrozenRows(
            SimpleNamespace(**{**criterion, "max_points": Decimal(criterion["max_points"])})
            for criterion in row["rubric"]
        )
        part.reference_answer = (
            SimpleNamespace(answer_text=row["reference"]["text"]) if row["reference"] else None
        )
        parts.append(part)
    assignment.question_parts = parts
    return assignment


def grade_fingerprints(question, configuration, prompt_version, *, parts=None):
    reference = getattr(question, "reference_answer", None)
    inputs = {
        "Question": [
            question.part_key,
            question.display_label,
            question.text,
            str(question.max_marks),
        ],
        "Shared context": generation.build_shared_context(question, parts=parts),
        "Reference answer": reference.answer_text if reference else "",
        # Moving a row changes presentation, not what earns marks.
        "Rubric": [
            [row.id, row.title, row.description, str(row.max_points)]
            for row in sorted(question.rubric_criteria.all(), key=lambda item: item.id)
        ],
        "Grading instructions": question.assignment.description,
    }
    if configuration is not None:
        inputs["Grading model"] = configuration
        inputs["Grading prompt"] = prompt_version
    return {label: fingerprint(value) for label, value in inputs.items()}


def execute_recipe(step, service):
    job = step.job
    assignment = frozen_assignment(job.input_snapshot, job.owner)
    questions = assignment.question_parts.filter(part_type="question")
    pdf_key = job.input_snapshot.get("pdf_key")
    if job.operation == AIJob.Operation.QUESTIONS:
        return generation.generate_question_parts(
            assignment, service=service, pdf_key=pdf_key
        ).model_dump(mode="json")
    if step.key == "map":
        mapping = grading_pipeline.map_submission_answers(
            assignment,
            job.input_snapshot["submission"]["text"],
            questions,
            service=service,
            pdf_key=pdf_key,
        )
        keys = [item.part_key for item in mapping.answers]
        if len(keys) != len(set(keys)) or set(keys) != {q.part_key for q in questions}:
            from apps.grading.services.openai_client import LLMGenerationError

            raise LLMGenerationError("Mapping must contain each question exactly once.")
        return mapping.model_dump(mode="json")
    question_id = int(step.key.split(":")[-1])
    question = questions.filter(id=question_id).first()
    if job.operation == AIJob.Operation.REFERENCES:
        return generation.generate_reference_answer(
            assignment, question, service=service
        ).model_dump(mode="json")
    if job.operation == AIJob.Operation.RUBRIC:
        return generation.generate_rubric_criteria(
            question,
            question.reference_answer.answer_text if question.reference_answer else "",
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
        grade = grading_pipeline.grade_question_part(
            question, question.reference_answer.answer_text, rubric, text, service=service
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
