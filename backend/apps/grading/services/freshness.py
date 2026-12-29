from ai.operations import Criterion, Part, with_context
from common.fingerprints import fingerprint

from config import ai_config


def live_parts(assignment, parts=None):
    if parts is None:
        parts = assignment.question_parts.select_related("reference_answer").prefetch_related(
            "rubric_criteria"
        )
    return with_context(
        Part(
            p.id,
            p.part_key,
            p.source_label,
            p.parent_key,
            p.part_type,
            p.text,
            p.max_marks,
            p.display_order,
            getattr(p.reference_answer, "answer_text", None)
            if hasattr(p, "reference_answer")
            else None,
            tuple(
                Criterion(c.id, c.title, c.description, c.max_points)
                for c in p.rubric_criteria.all()
            ),
            assignment.description,
        )
        for p in parts
    )


def current_inputs(assignment):
    configuration = ai_config.ai_configuration()["submission_grading"]
    for part in live_parts(assignment):
        if part.part_type == "question":
            yield part.id, grade_fingerprints(part, configuration, ai_config.PROMPT_VERSION)


def grade_fingerprints(question, configuration, prompt_version):
    inputs = {
        "Question": [
            question.part_key,
            question.display_label,
            question.text,
            str(question.max_marks),
        ],
        "Shared context": question.shared_context,
        "Reference answer": question.reference_text or "",
        # Moving a row changes presentation, not what earns marks.
        "Rubric": [
            [row.id, row.title, row.description, str(row.max_points)]
            for row in sorted(question.criteria, key=lambda item: item.id)
        ],
        "Grading instructions": question.instructions,
    }
    if configuration is not None:
        inputs["Grading model"] = configuration
        inputs["Grading prompt"] = prompt_version
    return {label: fingerprint(value) for label, value in inputs.items()}
