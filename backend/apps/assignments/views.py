from common.uploads import delete_upload_after_commit, private_file_response
from django.conf import settings
from django.db import transaction
from django.db.models import Count, Prefetch, Q
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_view
from rest_framework import permissions, status
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.ai_jobs.job_management import lock_coordinator
from apps.ai_jobs.models import AIJob
from apps.ai_jobs.serializers import JobDetailSerializer
from apps.ai_jobs.views import background_response
from apps.grading.services import saved_work
from config.ai_config import provider_labels
from config.schema import APIErrorSerializer, api_schema

from .models import Assignment, QuestionPart
from .questions import normalize_question_order
from .serializers import (
    AssignmentSerializer,
    AssignmentSummarySerializer,
    QuestionGenerateSerializer,
    QuestionPartSerializer,
    QuestionReorderSerializer,
    SourcePreviewResponseSerializer,
    SourcePreviewSerializer,
    UploadLimitsSerializer,
)


class TeacherScopedView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get_assignment(self, assignment_id):
        return get_object_or_404(
            Assignment.objects.select_related("teacher"),
            id=assignment_id,
            teacher=self.request.user,
        )

    def get_question(self, question_id, *, lock=False):
        return get_object_or_404(
            QuestionPart.objects.select_for_update()
            if lock
            else QuestionPart.objects.select_related("assignment", "assignment__teacher"),
            id=question_id,
            assignment__teacher=self.request.user,
        )


@extend_schema_view(
    get=api_schema(
        method="get",
        operation_id="upload_limits",
        tag="Assignments",
        summary="Read upload limits and AI provider labels by task",
        response=UploadLimitsSerializer,
    )
)
class UploadLimitsView(TeacherScopedView):
    def get(self, request):
        return Response(
            {
                "ai_providers": provider_labels(),
                "assignment_bytes": settings.GRAIDER_MAX_ASSIGNMENT_UPLOAD_BYTES,
                "submission_bytes": settings.GRAIDER_MAX_SUBMISSION_UPLOAD_BYTES,
            }
        )


@extend_schema_view(
    get=api_schema(
        method="get",
        operation_id="list_assignments",
        tag="Assignments",
        summary="List dashboard summaries without source text",
        response=AssignmentSummarySerializer(many=True),
    ),
    post=api_schema(
        method="post",
        operation_id="create_assignment",
        tag="Assignments",
        summary="Create an assignment from text or a private file",
        request=AssignmentSerializer,
        response=AssignmentSerializer,
        code=201,
    ),
)
class AssignmentListCreateView(TeacherScopedView):
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get(self, request):
        assignments = (
            Assignment.objects.filter(teacher=request.user)
            .defer(
                "raw_assignment_text",
                "description",
                "grading_preferences",
                "ingestion_notes",
                "source_file",
            )
            .annotate(
                student_count=Count("submissions"),
                final_count=Count("submissions", filter=Q(submissions__grading_status="finalized")),
                review_count=Count(
                    "submissions",
                    filter=Q(submissions__grading_status__in=["graded", "reviewed", "finalized"]),
                ),
            )
            .prefetch_related(
                Prefetch(
                    "question_parts",
                    queryset=QuestionPart.objects.select_related(
                        "reference_answer"
                    ).prefetch_related("rubric_criteria"),
                    to_attr="setup_parts",
                )
            )
        )
        serializer = AssignmentSummarySerializer(
            assignments, many=True, context={"request": request}
        )
        return Response(serializer.data)

    def post(self, request):
        serializer = AssignmentSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        assignment = serializer.save()
        return Response(
            AssignmentSerializer(assignment, context={"request": request}).data,
            status=status.HTTP_201_CREATED,
        )


@extend_schema_view(
    get=api_schema(
        method="get",
        operation_id="get_assignment",
        tag="Assignments",
        summary="Read source details and grading readiness",
        response=AssignmentSerializer,
    ),
    patch=api_schema(
        method="patch",
        operation_id="edit_assignment",
        tag="Assignments",
        summary="Edit assignment details, grading preferences or source",
        errors={409: APIErrorSerializer},
        request=AssignmentSerializer,
        response=AssignmentSerializer,
    ),
    delete=api_schema(
        method="delete",
        operation_id="delete_assignment",
        tag="Assignments",
        summary="Delete the assignment, work, jobs and uploads",
        code=204,
    ),
)
class AssignmentDetailView(TeacherScopedView):
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get(self, request, assignment_id):
        assignment = self.get_assignment(assignment_id)
        serializer = AssignmentSerializer(assignment, context={"request": request})
        return Response(serializer.data)

    def patch(self, request, assignment_id):
        assignment = self.get_assignment(assignment_id)
        serializer = AssignmentSerializer(
            assignment,
            data=request.data,
            partial=True,
            context={"request": request},
        )
        serializer.is_valid(raise_exception=True)
        assignment = serializer.save()
        return Response(AssignmentSerializer(assignment, context={"request": request}).data)

    def delete(self, request, assignment_id):
        with transaction.atomic():
            # Serialize cascade collection with admission, checkpoints and publication.
            lock_coordinator()
            assignment = get_object_or_404(
                Assignment.objects.select_for_update(), pk=assignment_id, teacher=request.user
            )
            delete_upload_after_commit(assignment.source_file)
            for submission in assignment.submissions.all():
                delete_upload_after_commit(submission.response_file)
            for csv_import in assignment.csv_imports.all():
                delete_upload_after_commit(csv_import.source_file)
            assignment.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


@extend_schema_view(
    get=api_schema(
        method="get",
        operation_id="download_assignment",
        tag="Assignments",
        summary="Download the original assignment file",
        response={
            (200, "application/pdf"): OpenApiTypes.BINARY,
            (200, "text/plain"): OpenApiTypes.BINARY,
        },
    ),
)
class AssignmentSourceFileView(TeacherScopedView):
    def get(self, request, assignment_id):
        assignment = self.get_assignment(assignment_id)
        filename = (
            assignment.source_original_filename or assignment.source_file.name.rsplit("/", 1)[-1]
        )
        return private_file_response(assignment.source_file, filename)


@extend_schema_view(
    get=api_schema(
        method="get",
        operation_id="list_questions",
        tag="Questions",
        summary="Read ordered questions and shared context",
        response=QuestionPartSerializer(many=True),
    ),
    post=api_schema(
        method="post",
        operation_id="create_question",
        tag="Questions",
        summary="Append a question or shared context",
        request=QuestionPartSerializer,
        response=QuestionPartSerializer,
        code=201,
    ),
)
class QuestionListCreateView(TeacherScopedView):
    parser_classes = [JSONParser]

    def get(self, request, assignment_id):
        assignment = self.get_assignment(assignment_id)
        serializer = QuestionPartSerializer(assignment.question_parts.all(), many=True)
        return Response(serializer.data)

    @transaction.atomic
    def post(self, request, assignment_id):
        assignment = get_object_or_404(
            Assignment.objects.select_for_update(), pk=assignment_id, teacher=request.user
        )
        serializer = QuestionPartSerializer(
            data=request.data,
            context={"assignment": assignment},
        )
        serializer.is_valid(raise_exception=True)
        question = serializer.save()
        return Response(QuestionPartSerializer(question).data, status=status.HTTP_201_CREATED)


@extend_schema_view(
    post=api_schema(
        method="post",
        operation_id="extract_questions",
        tag="Questions",
        summary="Queue extraction of editable question drafts",
        request=QuestionGenerateSerializer,
        protects_work=True,
        response=JobDetailSerializer,
        code=202,
        ai=True,
        errors={409: OpenApiTypes.OBJECT},
    ),
)
class QuestionGenerateView(TeacherScopedView):
    parser_classes = [JSONParser]

    def post(self, request, assignment_id):
        assignment = self.get_assignment(assignment_id)
        serializer = QuestionGenerateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return background_response(
            request, AIJob.Operation.QUESTIONS, assignment, options=serializer.validated_data
        )


@extend_schema_view(
    patch=api_schema(
        method="patch",
        operation_id="edit_question",
        tag="Questions",
        summary="Save edits or approve the displayed version with approve_version",
        request=QuestionPartSerializer,
        response=QuestionPartSerializer,
        protects_work=True,
    ),
    delete=api_schema(
        method="delete",
        operation_id="delete_question",
        tag="Questions",
        summary="Remove a part and its dependent work",
        code=204,
        protects_work=True,
    ),
)
class QuestionDetailView(TeacherScopedView):
    parser_classes = [JSONParser]

    @transaction.atomic
    def patch(self, request, question_id):
        saved_work.lock_assignment(self.get_question(question_id).assignment_id)
        question = self.get_question(question_id, lock=True)
        serializer = QuestionPartSerializer(question, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        if (
            serializer.validated_data.get("approve_version", question.updated_at)
            != question.updated_at
        ):
            return Response(
                {"detail": "Reload and review the changed question before approving."}, status=409
            )
        affected = saved_work.protect_question(request, question, serializer.validated_data)
        question = serializer.save()
        if affected is not None:
            saved_work.refresh_totals(question.assignment, affected)
        return Response(QuestionPartSerializer(question).data)

    @transaction.atomic
    def delete(self, request, question_id):
        assignment = saved_work.lock_assignment(self.get_question(question_id).assignment_id)
        question = self.get_question(question_id, lock=True)
        saved_work.confirm_change(request, [question], "delete")
        affected = saved_work.remove_work(assignment, [question])
        saved_work.refresh_totals(assignment, affected)
        normalize_question_order(assignment)
        return Response(status=status.HTTP_204_NO_CONTENT)


@extend_schema_view(
    post=api_schema(
        method="post",
        operation_id="reorder_questions",
        tag="Questions",
        summary="Reorder every current part in one transaction",
        request=QuestionReorderSerializer,
        response=QuestionPartSerializer(many=True),
    ),
)
class QuestionReorderView(TeacherScopedView):
    parser_classes = [JSONParser]

    @transaction.atomic
    def post(self, request, assignment_id):
        assignment = get_object_or_404(
            Assignment.objects.select_for_update(), pk=assignment_id, teacher=request.user
        )
        serializer = QuestionReorderSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        question_ids = serializer.validated_data["question_ids"]

        questions_by_id = {q.pk: q for q in assignment.question_parts.select_for_update()}
        existing_ids = questions_by_id.keys()
        if sorted(question_ids) != sorted(existing_ids):
            return Response(
                {
                    "detail": "question_ids must contain each question for the assignment exactly once."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            for index, question_id in enumerate(question_ids):
                question = questions_by_id[question_id]
                question.display_order = index
                question.save(update_fields=("display_order", "updated_at"))

        serializer = QuestionPartSerializer(assignment.question_parts.all(), many=True)
        return Response(serializer.data)


@extend_schema_view(
    post=api_schema(
        method="post",
        operation_id="preview_source",
        tag="Assignments",
        summary="Validate a replacement file without saving it",
        request=SourcePreviewSerializer,
        response=SourcePreviewResponseSerializer,
    )
)
class AssignmentSourcePreviewView(TeacherScopedView):
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request, assignment_id):
        from .services import extract_assignment_source

        self.get_assignment(assignment_id)
        serializer = SourcePreviewSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        upload = serializer.validated_data["source_file"]
        text, notes = extract_assignment_source(upload)
        if upload.name.lower().endswith(".pdf"):
            return Response(
                {
                    "extracted_text": "",
                    "ingestion_notes": "Save the PDF, then choose Extract from PDF on Questions to review editable drafts.",
                }
            )
        if not text.strip():
            return Response(
                {"detail": notes or "No extractable text was found in this file."}, status=400
            )
        return Response({"extracted_text": text, "ingestion_notes": notes})
