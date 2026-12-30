from django.shortcuts import get_object_or_404
from rest_framework import permissions
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import JSONParser
from rest_framework.views import APIView

from apps.assignments.models import Assignment, QuestionPart
from apps.assignments.readiness import REVIEW_REQUIRED, has_pending_approvals

from ..models import (
    RubricCriterion,
    StudentSubmission,
)


class StrictWriteFields:
    """Reject obsolete targets and read-only fields instead of silently ignoring them."""

    def to_internal_value(self, data):
        if isinstance(data, dict):
            extra = set(data) - {name for name, field in self.fields.items() if not field.read_only}
            if extra:
                raise ValidationError(
                    {key: "Unsupported field. Refresh outdated tabs." for key in extra}
                )
        return super().to_internal_value(data)


class TeacherScopedArtifactView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    parser_classes = [JSONParser]

    def require_reviewed_questions(self, assignment):
        if has_pending_approvals(assignment):
            raise ValidationError(REVIEW_REQUIRED)

    def get_assignment(self, assignment_id, *, require_review=True):
        assignment = get_object_or_404(
            Assignment.objects.select_related("teacher"),
            id=assignment_id,
            teacher=self.request.user,
        )
        if require_review:
            self.require_reviewed_questions(assignment)
        return assignment

    def get_submission(self, submission_id, *, require_review=True):
        submission = get_object_or_404(
            StudentSubmission.objects.select_related("assignment", "assignment__teacher"),
            id=submission_id,
            assignment__teacher=self.request.user,
        )
        if require_review:
            self.require_reviewed_questions(submission.assignment)
        return submission

    def locked_question(self, question_id):
        owner = self.request.user
        question = get_object_or_404(
            QuestionPart, pk=question_id, assignment__teacher=owner, part_type="question"
        )
        assignment = get_object_or_404(
            Assignment.objects.select_for_update(), pk=question.assignment_id, teacher=owner
        )
        self.require_reviewed_questions(assignment)
        return get_object_or_404(
            assignment.question_parts.select_for_update(), pk=question_id, part_type="question"
        )

    def get_rubric_criterion(self, criterion_id):
        criterion = get_object_or_404(
            RubricCriterion.objects.select_related(
                "question_part",
                "question_part__assignment",
                "question_part__assignment__teacher",
            ),
            id=criterion_id,
            question_part__assignment__teacher=self.request.user,
        )
        self.require_reviewed_questions(criterion.question_part.assignment)
        return criterion
