from common.uploads import (
    check_submission_capacity,
    check_text_length,
    file_api_url,
    original_name,
    private_file_response,
    stored_upload,
)
from django.conf import settings
from django.db import transaction
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_view
from rest_framework import serializers, status
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response

from apps.assignments.models import Assignment
from apps.assignments.services import extract_text_from_uploaded_file, is_supported_text_upload
from config.schema import api_schema

from ..models import (
    StudentSubmission,
    SubmissionImport,
)
from ..services.submission_io import (
    CsvImportError,
    build_assignment_results_csv_response,
    parse_submissions_csv,
)
from ..services.submission_summary import submission_summaries
from .scope import TeacherScopedArtifactView


class SubmissionSummarySerializer(serializers.ModelSerializer):
    has_grades = serializers.BooleanField(read_only=True)
    extraction_count = serializers.IntegerField(read_only=True)
    grading_count = serializers.IntegerField(read_only=True)
    stale_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = StudentSubmission
        fields = (
            "id",
            "student_name",
            "student_identifier",
            "grading_status",
            "total_score",
            "upload_source",
            "created_at",
            "finalized_at",
            "has_grades",
            "extraction_count",
            "grading_count",
            "stale_count",
        )
        read_only_fields = fields


class StudentSubmissionSerializer(serializers.ModelSerializer):
    has_grades = serializers.SerializerMethodField()

    def get_has_grades(self, submission) -> bool:
        return submission.pk is not None and submission.grading_results.exists()

    response_file = serializers.FileField(write_only=True, required=False, allow_null=True)
    response_file_url = serializers.SerializerMethodField()
    response_filename = serializers.SerializerMethodField()

    class Meta:
        model = StudentSubmission
        fields = (
            "id",
            "assignment",
            "student_name",
            "student_identifier",
            "raw_response_text",
            "response_file",
            "response_file_url",
            "response_filename",
            "ingestion_notes",
            "upload_source",
            "grading_status",
            "has_grades",
            "removed_questions",
            "total_score",
            "last_error",
            "finalized_at",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "id",
            "assignment",
            "response_file_url",
            "response_filename",
            "ingestion_notes",
            "upload_source",
            "grading_status",
            "has_grades",
            "removed_questions",
            "total_score",
            "last_error",
            "finalized_at",
            "created_at",
            "updated_at",
        )

    def get_response_file_url(self, obj) -> str | None:
        return (
            file_api_url("submission-response-file", submission_id=obj.id)
            if obj.response_file
            else None
        )

    def get_response_filename(self, obj) -> str | None:
        return (
            (obj.response_original_filename or obj.response_file.name.split("/")[-1])
            if obj.response_file
            else None
        )


class SubmissionImportSerializer(serializers.ModelSerializer):
    source_file_url = serializers.SerializerMethodField()

    class Meta:
        model = SubmissionImport
        fields = ("id", "original_filename", "source_file_url", "row_count", "created_at")

    def get_source_file_url(self, obj) -> str:
        return file_api_url("submission-import-file", import_id=obj.id)


class SubmissionCreateSerializer(serializers.Serializer):
    student_name = serializers.CharField(max_length=255)
    student_identifier = serializers.CharField(max_length=255, allow_blank=True, required=False)
    raw_response_text = serializers.CharField(
        allow_blank=True, required=False, trim_whitespace=False
    )
    response_file = serializers.FileField(required=False, allow_null=True)


class SubmissionCsvUploadSerializer(serializers.Serializer):
    file = serializers.FileField()


@extend_schema_view(
    get=api_schema(
        method="get",
        operation_id="list_students",
        tag="Submissions",
        summary="List class scores and independent flag counts",
        response=SubmissionSummarySerializer(many=True),
    ),
    post=api_schema(
        method="post",
        operation_id="add_submission",
        tag="Submissions",
        summary="Add student work from text or a private file",
        request=SubmissionCreateSerializer,
        response=StudentSubmissionSerializer,
        code=201,
    ),
)
class SubmissionListCreateView(TeacherScopedArtifactView):
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get(self, request, assignment_id):
        assignment = self.get_assignment(assignment_id)
        serializer = SubmissionSummarySerializer(submission_summaries(assignment), many=True)
        return Response(serializer.data)

    def post(self, request, assignment_id):
        assignment = self.get_assignment(assignment_id)
        serializer = SubmissionCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        uploaded_file = serializer.validated_data.get("response_file")
        raw_response_text = serializer.validated_data.get("raw_response_text", "")
        ingestion_notes = ""

        if uploaded_file is not None:
            if not is_supported_text_upload(uploaded_file):
                return Response({"detail": "Only .txt and .pdf files are supported."}, status=400)
            extracted_text, ingestion_notes = extract_text_from_uploaded_file(
                uploaded_file,
                byte_limit=settings.GRAIDER_MAX_SUBMISSION_UPLOAD_BYTES,
                max_chars=settings.GRAIDER_MAX_RESPONSE_CHARS,
            )
            if uploaded_file.name.lower().endswith(".pdf") and raw_response_text.strip():
                raise ValidationError(
                    "Choose a PDF or paste the response on its own so only the intended source is processed."
                )
            if not raw_response_text.strip():
                raw_response_text = extracted_text
            if not raw_response_text.strip() and not uploaded_file.name.lower().endswith(".pdf"):
                detail = ingestion_notes or "No extractable text was found in the uploaded file."
                return Response({"detail": detail}, status=status.HTTP_400_BAD_REQUEST)

        check_text_length(raw_response_text, settings.GRAIDER_MAX_RESPONSE_CHARS, "Response text")
        submission = StudentSubmission(
            assignment=assignment,
            student_name=serializer.validated_data["student_name"],
            student_identifier=serializer.validated_data.get("student_identifier", ""),
            raw_response_text=raw_response_text,
            response_original_filename=original_name(uploaded_file) if uploaded_file else "",
            ingestion_notes=ingestion_notes,
            upload_source=(
                StudentSubmission.UploadSource.FILE
                if uploaded_file is not None
                else StudentSubmission.UploadSource.MANUAL
            ),
        )
        if uploaded_file is not None:
            with stored_upload(submission.response_file, uploaded_file):
                with transaction.atomic():
                    Assignment.objects.select_for_update().get(pk=assignment.pk)
                    check_submission_capacity(assignment)
                    submission.save()
        else:
            with transaction.atomic():
                Assignment.objects.select_for_update().get(pk=assignment.pk)
                check_submission_capacity(assignment)
                submission.save()
        return Response(
            StudentSubmissionSerializer(submission).data,
            status=status.HTTP_201_CREATED,
        )


@extend_schema_view(
    get=api_schema(
        method="get",
        operation_id="list_imports",
        tag="Submissions",
        summary="List private CSV receipts",
        response=SubmissionImportSerializer(many=True),
    ),
    post=api_schema(
        method="post",
        operation_id="import_submissions",
        tag="Submissions",
        summary="Validate all CSV rows and save one receipt",
        request=SubmissionCsvUploadSerializer,
        response=SubmissionImportSerializer,
        code=201,
    ),
)
class SubmissionImportListView(TeacherScopedArtifactView):
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request, assignment_id):
        assignment = self.get_assignment(assignment_id)
        serializer = SubmissionCsvUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        uploaded_file = serializer.validated_data["file"]
        try:
            submissions = parse_submissions_csv(assignment, uploaded_file)
        except CsvImportError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        csv_import = SubmissionImport(
            assignment=assignment,
            original_filename=original_name(uploaded_file),
            row_count=len(submissions),
        )
        with stored_upload(csv_import.source_file, uploaded_file):
            with transaction.atomic():
                Assignment.objects.select_for_update().get(pk=assignment.pk)
                check_submission_capacity(assignment, len(submissions))
                csv_import.save()
                StudentSubmission.objects.bulk_create(submissions)

        return Response(SubmissionImportSerializer(csv_import).data, status=status.HTTP_201_CREATED)

    def get(self, request, assignment_id):
        assignment = self.get_assignment(assignment_id)
        return Response(SubmissionImportSerializer(assignment.csv_imports.all(), many=True).data)


@extend_schema_view(
    get=api_schema(
        method="get",
        operation_id="download_import",
        tag="Submissions",
        summary="Download the original CSV by receipt",
        response={(200, "text/csv"): OpenApiTypes.BINARY},
    ),
)
class SubmissionImportFileView(TeacherScopedArtifactView):
    def get(self, request, import_id):
        csv_import = get_object_or_404(
            SubmissionImport, pk=import_id, assignment__teacher=request.user
        )
        self.require_reviewed_questions(csv_import.assignment)
        return private_file_response(csv_import.source_file, csv_import.original_filename)


@extend_schema_view(
    get=api_schema(
        method="get",
        operation_id="download_submission",
        tag="Submissions",
        summary="Download the original student upload",
        response={
            (200, "application/pdf"): OpenApiTypes.BINARY,
            (200, "text/plain"): OpenApiTypes.BINARY,
        },
    ),
)
class SubmissionResponseFileView(TeacherScopedArtifactView):
    def get(self, request, submission_id):
        submission = self.get_submission(submission_id)
        filename = (
            submission.response_original_filename
            or submission.response_file.name.rsplit("/", 1)[-1]
        )
        return private_file_response(submission.response_file, filename)


@extend_schema_view(
    get=api_schema(
        method="get",
        operation_id="export_grades",
        tag="Submissions",
        summary="Export the full class with marks and feedback",
        response={(200, "text/csv"): OpenApiTypes.BINARY},
    ),
)
class AssignmentExportCsvView(TeacherScopedArtifactView):
    def get(self, request, assignment_id):
        assignment = self.get_assignment(assignment_id)
        return build_assignment_results_csv_response(assignment)
