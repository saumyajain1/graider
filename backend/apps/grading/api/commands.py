from drf_spectacular.utils import extend_schema_view

from apps.ai_jobs.models import AIJob
from apps.ai_jobs.serializers import (
    GradingJobRequestSerializer,
    JobDetailSerializer,
    SubmissionGradeRequestSerializer,
)
from apps.ai_jobs.views import background_response
from config.schema import APIErrorSerializer, api_schema

from .scope import TeacherScopedArtifactView


@extend_schema_view(
    post=api_schema(
        method="post",
        operation_id="grade_student",
        tag="Review",
        summary="Grade one student or regrade a saved answer",
        request=SubmissionGradeRequestSerializer,
        response=JobDetailSerializer,
        code=202,
        ai=True,
        protects_work=True,
        errors={409: APIErrorSerializer},
    ),
)
class SubmissionGradeView(TeacherScopedArtifactView):
    def post(self, request, submission_id):
        submission = self.get_submission(submission_id, require_review=False)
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
        method="post",
        operation_id="grade_class",
        tag="Review",
        summary="Grade eligible students or confirm a class regrade",
        request=GradingJobRequestSerializer,
        response=JobDetailSerializer,
        code=202,
        ai=True,
        protects_work=True,
        errors={409: APIErrorSerializer},
    ),
)
class ClassGradeView(TeacherScopedArtifactView):
    def post(self, request, assignment_id):
        assignment = self.get_assignment(assignment_id, require_review=False)
        serializer = GradingJobRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return background_response(
            request, AIJob.Operation.BATCH, assignment, options=serializer.validated_data
        )
