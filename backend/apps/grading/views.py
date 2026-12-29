from common.uploads import (
    check_submission_capacity,
    check_text_length,
    original_name,
    private_file_response,
    stored_upload,
)
from django.conf import settings
from django.db import transaction
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_view
from rest_framework import permissions, status
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.ai_jobs.admission import background_response
from apps.ai_jobs.models import ACTIVE_STATES, AIJob
from apps.ai_jobs.serializers import (
    GradingJobRequestSerializer,
    JobDetailSerializer,
    RegradePreviewSerializer,
    SubmissionGradeRequestSerializer,
)
from apps.ai_jobs.services import lock_coordinator, regrade_preview
from apps.assignments.models import Assignment
from apps.assignments.readiness import REVIEW_REQUIRED, has_pending_approvals
from apps.assignments.services import extract_text_from_uploaded_file, is_supported_text_upload
from config.schema import APIErrorSerializer, api_schema

from .models import (
    GradingResult,
    ReferenceAnswer,
    RubricCriterion,
    StudentSubmission,
    SubmissionAnswerPart,
    SubmissionImport,
)
from .serializers import (
    ArtifactGenerationSerializer,
    GradingResultReviewSerializer,
    GradingResultSerializer,
    MappedAnswerEditSerializer,
    ReferenceAnswerCreateSerializer,
    ReferenceAnswerItemSerializer,
    ReferenceAnswerWriteSerializer,
    RubricCriterionCreateSerializer,
    RubricCriterionResponseSerializer,
    RubricCriterionWriteSerializer,
    RubricQuestionSerializer,
    StudentSubmissionSerializer,
    SubmissionAnswerPartSerializer,
    SubmissionCreateSerializer,
    SubmissionCsvUploadSerializer,
    SubmissionGradingSerializer,
    SubmissionImportSerializer,
    SubmissionQuestionReviewSerializer,
    SubmissionSummarySerializer,
    TargetQuestionSerializer,
    build_reference_answer_item,
    build_rubric_question_item,
)
from .services import saved_work
from .services.submission_io import (
    CsvImportError,
    build_assignment_results_csv_response,
    parse_submissions_csv,
)
from .services.submission_summary import submission_summaries
from .services.submission_workflow import (
    SubmissionGradingInProgressError,
    SubmissionNotReadyError,
    finalize_submission,
    question_queryset_for_assignment,
    save_grading_review,
)


def normalize_rubric_order(question_part):
    for index, item in enumerate(question_part.rubric_criteria.all()):
        if item.display_order != index:
            item.display_order = index
            item.save(update_fields=("display_order", "updated_at"))


def serialize_submission_grading(submission):
    questions = list(
        question_queryset_for_assignment(submission.assignment)
        .select_related("reference_answer")
        .prefetch_related("rubric_criteria")
    )
    return {
        "submission": submission,
        "answer_parts": submission.answer_parts.all(),
        "grading_results": submission.grading_results.select_related(
            "question_part__assignment", "question_part__reference_answer"
        ).prefetch_related("question_part__rubric_criteria"),
        "questions": [build_rubric_question_item(question) for question in questions],
        "reference_answers": [build_reference_answer_item(question) for question in questions],
    }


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


@extend_schema_view(
    get=api_schema(response=ReferenceAnswerItemSerializer(many=True)),
    post=api_schema(
        request=ReferenceAnswerCreateSerializer, response=ReferenceAnswerItemSerializer, code=201
    ),
)
class ReferenceAnswerListCreateView(TeacherScopedArtifactView):
    def get(self, request, assignment_id):
        assignment = self.get_assignment(assignment_id)
        items = [
            build_reference_answer_item(question_part)
            for question_part in question_queryset_for_assignment(assignment)
        ]
        return Response(ReferenceAnswerItemSerializer(items, many=True).data)

    def post(self, request, assignment_id):
        assignment = self.get_assignment(assignment_id)
        serializer = ReferenceAnswerCreateSerializer(
            data=request.data,
            context={"assignment": assignment},
        )
        serializer.is_valid(raise_exception=True)
        question_part = assignment.question_parts.get(
            id=serializer.validated_data["question_part_id"]
        )
        answer_text = serializer.validated_data["answer_text"]
        reference_answer, created = ReferenceAnswer.objects.get_or_create(
            question_part=question_part,
            defaults={
                "answer_text": answer_text,
                "source": ReferenceAnswer.Source.TEACHER,
            },
        )
        if not created:
            reference_answer.answer_text = answer_text
            reference_answer.source = ReferenceAnswer.Source.TEACHER
            reference_answer.version += 1
            reference_answer.save()

        item = build_reference_answer_item(question_part)
        return Response(ReferenceAnswerItemSerializer(item).data, status=status.HTTP_201_CREATED)


@extend_schema_view(
    post=api_schema(
        request=ArtifactGenerationSerializer,
        response=JobDetailSerializer,
        code=202,
        ai=True,
        errors={409: APIErrorSerializer},
    ),
)
class ReferenceAnswerGenerateView(TeacherScopedArtifactView):
    def post(self, request, assignment_id):
        assignment = self.get_assignment(assignment_id)
        serializer = ArtifactGenerationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return background_response(
            request, AIJob.Operation.REFERENCES, assignment, options=serializer.validated_data
        )


@extend_schema_view(
    patch=api_schema(
        request=ReferenceAnswerWriteSerializer, response=ReferenceAnswerItemSerializer
    ),
)
class ReferenceAnswerDetailView(TeacherScopedArtifactView):
    def patch(self, request, reference_answer_id):
        reference_answer = self.get_reference_answer(reference_answer_id)
        serializer = ReferenceAnswerWriteSerializer(
            reference_answer, data=request.data, partial=True
        )
        serializer.is_valid(raise_exception=True)
        serializer.save(
            source=request.data.get("source", ReferenceAnswer.Source.TEACHER),
            version=reference_answer.version + 1,
        )
        item = build_reference_answer_item(reference_answer.question_part)
        return Response(ReferenceAnswerItemSerializer(item).data)


@extend_schema_view(
    get=api_schema(response=RubricQuestionSerializer(many=True)),
    post=api_schema(
        request=RubricCriterionCreateSerializer,
        protects_work=True,
        response=RubricCriterionResponseSerializer,
        code=201,
    ),
)
class RubricListCreateView(TeacherScopedArtifactView):
    def get(self, request, assignment_id):
        assignment = self.get_assignment(assignment_id)
        items = [
            build_rubric_question_item(question_part)
            for question_part in question_queryset_for_assignment(assignment)
        ]
        return Response(RubricQuestionSerializer(items, many=True).data)

    @transaction.atomic
    def post(self, request, assignment_id):
        assignment = self.get_assignment(assignment_id)
        saved_work.lock_assignment(assignment.pk)
        serializer = RubricCriterionCreateSerializer(
            data=request.data,
            context={"assignment": assignment},
        )
        serializer.is_valid(raise_exception=True)
        question_part = assignment.question_parts.select_for_update().get(
            id=serializer.validated_data["question_part_id"]
        )
        saved_work.protect_rubric(request, question_part, serializer.validated_data)
        criterion = RubricCriterion.objects.create(
            question_part=question_part,
            title=serializer.validated_data["title"],
            description=serializer.validated_data["description"],
            max_points=serializer.validated_data["max_points"],
            display_order=question_part.rubric_criteria.count(),
            created_by_ai=False,
        )
        return Response(
            RubricCriterionResponseSerializer(criterion).data,
            status=status.HTTP_201_CREATED,
        )


@extend_schema_view(
    post=api_schema(
        request=ArtifactGenerationSerializer,
        response=JobDetailSerializer,
        code=202,
        ai=True,
        protects_work=True,
        errors={409: APIErrorSerializer},
    ),
)
class RubricGenerateView(TeacherScopedArtifactView):
    def post(self, request, assignment_id):
        assignment = self.get_assignment(assignment_id)
        serializer = ArtifactGenerationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return background_response(
            request, AIJob.Operation.RUBRIC, assignment, options=serializer.validated_data
        )


@extend_schema_view(
    patch=api_schema(
        request=RubricCriterionWriteSerializer,
        response=RubricCriterionResponseSerializer,
        protects_work=True,
    ),
    delete=api_schema(code=204, protects_work=True),
)
class RubricCriterionDetailView(TeacherScopedArtifactView):
    def locked_criterion(self, criterion_id):
        question = self.get_rubric_criterion(criterion_id).question_part
        saved_work.lock_assignment(question.assignment_id)
        question.assignment.question_parts.select_for_update().get(pk=question.pk)
        return self.get_rubric_criterion(criterion_id)

    @transaction.atomic
    def patch(self, request, criterion_id):
        criterion = self.locked_criterion(criterion_id)
        serializer = RubricCriterionWriteSerializer(criterion, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        saved_work.protect_rubric(
            request, criterion.question_part, serializer.validated_data, criterion
        )
        serializer.save(created_by_ai=False)
        return Response(RubricCriterionResponseSerializer(criterion).data)

    @transaction.atomic
    def delete(self, request, criterion_id):
        criterion = self.locked_criterion(criterion_id)
        saved_work.protect_rubric(request, criterion.question_part, None, criterion)
        question_part = criterion.question_part
        criterion.delete()
        normalize_rubric_order(question_part)
        return Response(status=status.HTTP_204_NO_CONTENT)


@extend_schema_view(
    get=api_schema(response=SubmissionSummarySerializer(many=True)),
    post=api_schema(
        request=SubmissionCreateSerializer, response=StudentSubmissionSerializer, code=201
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
    post=api_schema(
        request=SubmissionCsvUploadSerializer,
        response=StudentSubmissionSerializer(many=True),
        code=201,
    ),
)
class SubmissionImportCsvView(TeacherScopedArtifactView):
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
                created = StudentSubmission.objects.bulk_create(submissions)

        return Response(
            StudentSubmissionSerializer(created, many=True).data, status=status.HTTP_201_CREATED
        )


@extend_schema_view(
    get=api_schema(response=SubmissionImportSerializer(many=True)),
)
class SubmissionImportListView(TeacherScopedArtifactView):
    def get(self, request, assignment_id):
        assignment = self.get_assignment(assignment_id)
        return Response(SubmissionImportSerializer(assignment.csv_imports.all(), many=True).data)


@extend_schema_view(
    get=api_schema(response={(200, "text/csv"): OpenApiTypes.BINARY}),
)
class SubmissionImportFileView(TeacherScopedArtifactView):
    def get(self, request, assignment_id, import_id):
        assignment = self.get_assignment(assignment_id)
        csv_import = get_object_or_404(assignment.csv_imports, pk=import_id)
        return private_file_response(csv_import.source_file, csv_import.original_filename)


@extend_schema_view(
    get=api_schema(response=StudentSubmissionSerializer),
)
class SubmissionDetailView(TeacherScopedArtifactView):
    def get(self, request, submission_id):
        submission = self.get_submission(submission_id)
        return Response(StudentSubmissionSerializer(submission).data)


@extend_schema_view(
    get=api_schema(
        response={
            (200, "application/pdf"): OpenApiTypes.BINARY,
            (200, "text/plain"): OpenApiTypes.BINARY,
        }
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


@extend_schema_view(
    patch=api_schema(request=MappedAnswerEditSerializer, response=SubmissionAnswerPartSerializer)
)
class MappedAnswerEditView(TeacherScopedArtifactView):
    @transaction.atomic
    def patch(self, request, submission_id, question_id):
        submission = self.get_submission(submission_id)
        serializer = MappedAnswerEditSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        answer_text = serializer.validated_data["answer_text"]
        check_text_length(answer_text, settings.GRAIDER_MAX_RESPONSE_CHARS, "Answer text")
        lock_coordinator()
        submission = StudentSubmission.objects.select_for_update().get(pk=submission.pk)
        if (
            submission.grading_status in ("grading", "finalized")
            or submission.finalized_at
            or AIJob.objects.filter(submission=submission, state__in=ACTIVE_STATES).exists()
        ):
            raise ValidationError("Finish grading or reopen this submission before correcting it.")
        part = get_object_or_404(
            SubmissionAnswerPart.objects.select_for_update(),
            submission=submission,
            question_part_id=question_id,
            question_part__assignment=submission.assignment,
            question_part__part_type="question",
        )
        if part.updated_at != serializer.validated_data["updated_at"]:
            return Response({"detail": "The answer changed. Reload before saving."}, status=409)
        if answer_text != part.answer_text:
            part.answer_text = answer_text
            part.save(update_fields=("answer_text", "updated_at"))
            result = (
                submission.grading_results.select_for_update()
                .filter(question_part_id=question_id)
                .first()
            )
            if result and "Answer changed" not in result.stale_changes:
                result.stale_changes.append("Answer changed")
                result.save(update_fields=("stale_changes", "updated_at"))
        return Response(SubmissionAnswerPartSerializer(part).data)


class RemovedQuestionNoticeView(TeacherScopedArtifactView):
    @api_schema(code=204)
    @transaction.atomic
    def delete(self, request, submission_id, question_id):
        submission = self.get_submission(submission_id)
        submission = StudentSubmission.objects.select_for_update().get(pk=submission.pk)
        submission.removed_questions.pop(str(question_id), None)
        submission.save(update_fields=("removed_questions", "updated_at"))
        return Response(status=204)


@extend_schema_view(
    get=api_schema(response=SubmissionGradingSerializer),
    patch=api_schema(
        request=SubmissionQuestionReviewSerializer,
        response=GradingResultSerializer,
        errors={409: APIErrorSerializer},
    ),
)
class SubmissionGradingView(TeacherScopedArtifactView):
    def get(self, request, submission_id):
        submission = self.get_submission(submission_id)
        payload = serialize_submission_grading(submission)
        return Response(SubmissionGradingSerializer(payload).data)

    def patch(self, request, submission_id):
        submission = self.get_submission(submission_id)
        target = TargetQuestionSerializer(data=request.data)
        target.fields["question_part_id"].required = True
        target.fields["question_part_id"].allow_null = False
        target.is_valid(raise_exception=True)
        question = get_object_or_404(
            question_queryset_for_assignment(submission.assignment),
            pk=target.validated_data.get("question_part_id"),
        )
        result = submission.grading_results.filter(question_part=question).first()
        if result is None:
            result = GradingResult(
                submission=submission, question_part=question, max_score=question.max_marks or 0
            )
        serializer = SubmissionQuestionReviewSerializer(
            data=request.data, context={"grading_result": result}
        )
        serializer.is_valid(raise_exception=True)
        if (
            serializer.validated_data.get("grade_updated_at", result.updated_at)
            != result.updated_at
        ):
            return Response({"detail": "The grade changed. Reload before saving."}, status=409)
        try:
            result = save_grading_review(result, **serializer.normalized_data())
        except SubmissionGradingInProgressError as exc:
            return Response({"detail": str(exc)}, status=409)
        return Response(GradingResultSerializer(result).data)


@extend_schema_view(
    patch=api_schema(
        request=GradingResultReviewSerializer,
        response=GradingResultSerializer,
        errors={409: APIErrorSerializer},
    ),
)
class GradingResultDetailView(TeacherScopedArtifactView):
    def patch(self, request, grading_result_id):
        grading_result = self.get_grading_result(grading_result_id)
        serializer = GradingResultReviewSerializer(
            data=request.data,
            context={"grading_result": grading_result},
        )
        serializer.is_valid(raise_exception=True)
        try:
            grading_result = save_grading_review(grading_result, **serializer.normalized_data())
        except SubmissionGradingInProgressError as exc:
            return Response({"detail": str(exc)}, status=409)

        return Response(GradingResultSerializer(grading_result).data)


@extend_schema_view(
    post=api_schema(
        request=None, response=StudentSubmissionSerializer, errors={409: APIErrorSerializer}
    )
)
class SubmissionReopenView(TeacherScopedArtifactView):
    @transaction.atomic
    def post(self, request, submission_id):
        lock_coordinator()
        owned = self.get_submission(submission_id)
        student = StudentSubmission.objects.select_for_update().get(pk=owned.pk)
        if student.grading_status != StudentSubmission.GradingStatus.FINALIZED:
            return Response({"detail": "Only finalized submissions can be reopened."}, status=409)
        student.grading_status = StudentSubmission.GradingStatus.REVIEWED
        student.finalized_at = None
        student.save(update_fields=("grading_status", "finalized_at", "updated_at"))
        return Response(StudentSubmissionSerializer(student).data)


@extend_schema_view(
    post=api_schema(response=StudentSubmissionSerializer, errors={409: APIErrorSerializer}),
)
class SubmissionFinalizeView(TeacherScopedArtifactView):
    def post(self, request, submission_id):
        submission = self.get_submission(submission_id)
        try:
            submission = finalize_submission(submission)
        except SubmissionNotReadyError as exc:
            return Response({"detail": str(exc)}, status=400)
        except SubmissionGradingInProgressError as exc:
            return Response({"detail": str(exc)}, status=409)
        return Response(StudentSubmissionSerializer(submission).data)


@extend_schema_view(
    get=api_schema(response={(200, "text/csv"): OpenApiTypes.BINARY}),
)
class AssignmentExportCsvView(TeacherScopedArtifactView):
    def get(self, request, assignment_id):
        assignment = self.get_assignment(assignment_id)
        return build_assignment_results_csv_response(assignment)
