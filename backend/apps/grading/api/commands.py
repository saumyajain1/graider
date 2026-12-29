from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema_view
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from apps.ai_jobs.job_management import regrade_preview
from apps.ai_jobs.models import AIJob
from apps.ai_jobs.serializers import (
    GradingJobRequestSerializer,
    JobDetailSerializer,
    RegradePreviewSerializer,
    SubmissionGradeRequestSerializer,
)
from apps.ai_jobs.views import background_response
from config.schema import APIErrorSerializer, api_schema

from ..services.review import (
    question_queryset_for_assignment,
)
from .scope import TeacherScopedArtifactView


@extend_schema_view(
    post=api_schema(
        request=SubmissionGradeRequestSerializer,
        response=JobDetailSerializer,
        code=202,
        ai=True,
        errors={409: APIErrorSerializer},
    ),
)
class SubmissionGradeView(TeacherScopedArtifactView):
    @api_schema(request=None, response=RegradePreviewSerializer)
    def get(self, request, submission_id):
        submission = self.get_submission(submission_id)
        question = request.query_params.get("question_part_id")
        if question is not None:
            if not question.isdecimal() or len(question) > 18:
                raise ValidationError("Choose a valid question.")
            question = get_object_or_404(
                question_queryset_for_assignment(submission.assignment), pk=question
            ).pk
        return Response(regrade_preview([submission], question))

    def post(self, request, submission_id):
        submission = self.get_submission(submission_id)
        serializer = SubmissionGradeRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return background_response(
            request,
            AIJob.Operation.GRADE,
            submission.assignment,
            options=serializer.validated_data,
            submission=submission,
        )


@extend_schema_view(
    post=api_schema(
        request=GradingJobRequestSerializer,
        response=JobDetailSerializer,
        code=202,
        ai=True,
        errors={409: APIErrorSerializer},
    ),
)
class AssignmentGradeAllView(TeacherScopedArtifactView):
    @api_schema(request=None, response=RegradePreviewSerializer)
    def get(self, request, assignment_id):
        assignment = self.get_assignment(assignment_id)
        return Response(
            regrade_preview(
                assignment.submissions.exclude(grading_status="finalized").filter(
                    finalized_at__isnull=True
                )
            )
        )

    def post(self, request, assignment_id):
        assignment = self.get_assignment(assignment_id)
        serializer = GradingJobRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return background_response(
            request, AIJob.Operation.BATCH, assignment, options=serializer.validated_data
        )
