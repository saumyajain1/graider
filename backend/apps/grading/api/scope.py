from django.shortcuts import get_object_or_404
from rest_framework import permissions
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import JSONParser
from rest_framework.views import APIView

from apps.assignments.models import Assignment
from apps.assignments.readiness import REVIEW_REQUIRED, has_pending_approvals

from ..models import (
    GradingResult,
    ReferenceAnswer,
    RubricCriterion,
    StudentSubmission,
)


class TeacherScopedArtifactView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    parser_classes = [JSONParser]

    def require_reviewed_questions(self, assignment):
        if has_pending_approvals(assignment):
            raise ValidationError(REVIEW_REQUIRED)

    def get_assignment(self, assignment_id):
        assignment = get_object_or_404(
            Assignment.objects.select_related("teacher"),
            id=assignment_id,
            teacher=self.request.user,
        )
        self.require_reviewed_questions(assignment)
        return assignment

    def get_submission(self, submission_id):
        submission = get_object_or_404(
            StudentSubmission.objects.select_related("assignment", "assignment__teacher"),
            id=submission_id,
            assignment__teacher=self.request.user,
        )
        self.require_reviewed_questions(submission.assignment)
        return submission

    def get_reference_answer(self, reference_answer_id):
        answer = get_object_or_404(
            ReferenceAnswer.objects.select_related(
                "question_part",
                "question_part__assignment",
                "question_part__assignment__teacher",
            ),
            id=reference_answer_id,
            question_part__assignment__teacher=self.request.user,
        )
        self.require_reviewed_questions(answer.question_part.assignment)
        return answer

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

    def get_grading_result(self, grading_result_id):
        result = get_object_or_404(
            GradingResult.objects.select_related(
                "submission",
                "submission__assignment",
                "submission__assignment__teacher",
                "question_part",
            ),
            id=grading_result_id,
            submission__assignment__teacher=self.request.user,
        )
        self.require_reviewed_questions(result.submission.assignment)
        return result
