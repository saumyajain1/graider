from dataclasses import dataclass
from decimal import Decimal

REVIEW_REQUIRED = "Approve all flagged questions and shared context before continuing."


def has_pending_approvals(assignment):
    return (
        assignment.question_parts.filter(teacher_approved=False)
        .exclude(uncertainty_reason="")
        .exists()
    )


@dataclass(frozen=True)
class PartSummary:
    id: int
    label: str
    kind: str
    pending: bool
    text: str
    marks: Decimal | None
    reference: bool
    criteria: tuple[tuple[Decimal, str], ...]


@dataclass(frozen=True)
class Issue:
    code: str
    question_id: int | None
    display_label: str
    message: str


@dataclass(frozen=True)
class Readiness:
    questions_ready: bool
    reference_answers_ready: bool
    rubric_ready: bool
    issues: tuple[Issue, ...]

    @property
    def can_grade(self):
        return self.rubric_ready


def evaluate(parts):
    issues = []
    questions = references = rubric = True
    if not any(p.kind == "question" for p in parts):
        issues.append(
            Issue("no_questions", None, "", "Add question parts before grading submissions.")
        )
        questions = False
    for p in parts:

        def issue(code, message):
            issues.append(Issue(code, p.id, p.label, message))

        if p.pending:
            questions = False
            issue("approval_required", f"Approve {p.label} before continuing.")
        if p.kind != "question":
            continue
        if not p.text.strip():
            questions = False
            issue("missing_text", f"Enter text for {p.label}.")
        if p.marks is None or p.marks <= 0:
            questions = False
            issue("invalid_marks", f"Set positive total marks for {p.label} before grading.")
        if not p.reference:
            references = False
            issue("missing_reference", f"Missing reference answers for: {p.label}")
        if not p.criteria:
            rubric = False
            issue("missing_rubric", f"Missing rubric criteria for: {p.label}")
        else:
            if any(m <= 0 or not d.strip() for m, d in p.criteria):
                rubric = False
                issue("invalid_criterion", f"Enter positive points and descriptions for {p.label}.")
            if p.marks and sum(m for m, _ in p.criteria) != p.marks:
                rubric = False
                issue(
                    "rubric_total",
                    f"Rubric points for {p.label} must total {p.marks} marks before grading.",
                )
    return Readiness(
        questions, questions and references, questions and references and rubric, tuple(issues)
    )


def assignment_readiness(assignment, parts=None):
    if parts is None:
        parts = getattr(assignment, "setup_parts", None)
    if parts is None:
        parts = list(
            assignment.question_parts.select_related("reference_answer").prefetch_related(
                "rubric_criteria"
            )
        )
    return evaluate(
        [
            PartSummary(
                p.id,
                p.display_label,
                p.part_type,
                p.approval_pending,
                p.text,
                p.max_marks,
                bool(
                    getattr(p, "reference_answer", None) and p.reference_answer.answer_text.strip()
                ),
                tuple((c.max_points, c.description) for c in p.rubric_criteria.all()),
            )
            for p in parts
        ]
    )
