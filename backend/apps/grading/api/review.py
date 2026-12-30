from ai.output_schemas import valid_transcription
from common.math_text import validate_math
from common.uploads import (
    check_text_length,
)
from django.conf import settings
from django.db import transaction
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema_view
from rest_framework import serializers
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.response import Response

from apps.ai_jobs.job_management import lock_coordinator
from apps.ai_jobs.models import ACTIVE_STATES, AIJob
from apps.assignments.models import Assignment
from config.schema import APIErrorSerializer, api_schema

from ..models import (
    GradingResult,
    StudentSubmission,
    SubmissionAnswerPart,
)
from ..services.freshness import current_inputs, live_parts
from ..services.review import (
    SubmissionGradingInProgressError,
    SubmissionNotReadyError,
    finalize_submission,
    question_queryset_for_assignment,
    save_grading_review,
)
from ..services.scoring import criterion_snapshots, criterion_total
from .reference_answers import (
    build_reference_answer_item,
)
from .rubrics import RubricQuestionSerializer, build_rubric_question_item
from .scope import StrictWriteFields, TeacherScopedArtifactView
from .submissions import StudentSubmissionSerializer


class MappedAnswerEditSerializer(StrictWriteFields, serializers.Serializer):
    answer_text = serializers.CharField(
        allow_blank=True, trim_whitespace=False, validators=[validate_math]
    )

    def validate_answer_text(self, value):
        try:
            return valid_transcription(value)
        except ValueError as exc:
            raise serializers.ValidationError(str(exc)) from None

    updated_at = serializers.DateTimeField()


class SubmissionAnswerPartSerializer(serializers.ModelSerializer):
    question_part_id = serializers.IntegerField(read_only=True)

    class Meta:
        model = SubmissionAnswerPart
        fields = (
            "id",
            "question_part_id",
            "answer_text",
            "extraction_status",
            "extraction_issue",
            "mapping_issue",
            "revision",
            "created_at",
            "updated_at",
        )


class CriterionResultSerializer(serializers.Serializer):
    origin = serializers.ChoiceField(choices=["automatic"], required=False)
    confidence = serializers.IntegerField(min_value=5, max_value=5, required=False)
    criterion_id = serializers.IntegerField()
    title = serializers.CharField(allow_blank=True)
    description = serializers.CharField()
    max_points = serializers.DecimalField(max_digits=6, decimal_places=2)
    score = serializers.DecimalField(max_digits=6, decimal_places=2, allow_null=True)
    feedback = serializers.CharField(allow_blank=True)


class GradingResultSerializer(serializers.ModelSerializer):
    stale_reasons = serializers.SerializerMethodField()

    def get_stale_reasons(self, result) -> list[str]:
        if not result.grading_inputs:
            return result.stale_changes
        if "fingerprints" not in self.context:
            self.context["fingerprints"] = dict(current_inputs(result.submission.assignment))
        current = self.context["fingerprints"].get(result.question_part_id, {})
        reasons = list(result.stale_changes)
        for key, value in result.grading_inputs.items():
            if key == "Grading instructions" and "Grading model" not in result.grading_inputs:
                continue  # Historical model-free zero.
            if key == "Grading preferences" and key not in current:
                # A switch to a pre-policy prompt is already reported by its version.
                continue
            reason = key + " changed"
            if current.get(key) != value and reason not in reasons:
                reasons.append(reason)
        return reasons

    criterion_results = CriterionResultSerializer(many=True, read_only=True)
    question_part_id = serializers.IntegerField(read_only=True)

    class Meta:
        model = GradingResult
        fields = (
            "id",
            "question_part_id",
            "score",
            "max_score",
            "teacher_edited",
            "stale_reasons",
            "feedback",
            "criterion_results",
            "reasoning_summary",
            "confidence_score",
            "needs_review",
            "created_at",
            "updated_at",
        )


class CriterionReviewSerializer(StrictWriteFields, serializers.Serializer):
    criterion_id = serializers.IntegerField()
    score = serializers.DecimalField(
        max_digits=6, decimal_places=2, allow_null=True, min_value=0, required=False
    )
    feedback = serializers.CharField(
        trim_whitespace=False, validators=[validate_math], allow_blank=True, required=False
    )


class GradeConflict(APIException):
    status_code = 409
    default_detail = {"code": "stale_grade", "detail": "The grade changed. Reload before saving."}


class GradingResultReviewSerializer(StrictWriteFields, serializers.Serializer):
    grade_updated_at = serializers.DateTimeField(allow_null=True)
    criterion_results = CriterionReviewSerializer(many=True, required=False, allow_empty=False)
    score = serializers.DecimalField(
        max_digits=6,
        decimal_places=2,
        allow_null=True,
        required=False,
        min_value=0,
    )
    feedback = serializers.CharField(
        trim_whitespace=False, validators=[validate_math], allow_blank=True, required=False
    )
    needs_review = serializers.BooleanField(required=False)

    def validate(self, attrs):
        result = self.context["grading_result"]
        if "grade_updated_at" not in attrs:
            raise serializers.ValidationError(
                {"grade_updated_at": "Provide the displayed grade version or null for a new grade."}
            )
        if attrs["grade_updated_at"] != result.updated_at:
            raise GradeConflict()
        if result.pk and not result.criterion_results and "criterion_results" in attrs:
            raise serializers.ValidationError("Edit this historical question score directly.")
        if not result.pk and "criterion_results" not in attrs:
            raise serializers.ValidationError("Enter the rubric criteria for a new grade.")
        if "criterion_results" not in attrs:
            if result.criterion_results and "score" in attrs:
                raise serializers.ValidationError(
                    {"score": "Edit rubric criterion scores; the question total is calculated."}
                )
            return attrs
        snapshot = result.criterion_results or criterion_snapshots(
            next(
                p
                for p in live_parts(result.question_part.assignment)
                if p.id == result.question_part_id
            )
        )
        try:
            criterion_total(snapshot, result.max_score)
        except ValueError as exc:
            raise serializers.ValidationError({"criterion_results": str(exc)}) from exc
        rows = [dict(row) for row in snapshot]
        incoming = {row["criterion_id"]: row for row in attrs["criterion_results"]}
        if (
            len(incoming) != len(attrs["criterion_results"])
            or set(incoming) != {row["criterion_id"] for row in rows}
            or not rows
        ):
            raise serializers.ValidationError(
                {"criterion_results": "Include every rubric criterion exactly once."}
            )
        for row in rows:
            edit = incoming[row["criterion_id"]]
            if "score" in edit:
                if edit["score"] is None or edit["score"] != 0:
                    row.pop("origin", None)
                    row.pop("confidence", None)
                row["score"] = str(edit["score"]) if edit["score"] is not None else None
            if "feedback" in edit:
                row["feedback"] = edit["feedback"]
        try:
            total = criterion_total(rows, result.max_score)
        except ValueError as exc:
            raise serializers.ValidationError({"criterion_results": str(exc)}) from exc
        if "score" in attrs and attrs["score"] != total:
            raise serializers.ValidationError({"score": "Total must equal the criterion scores."})
        attrs["criterion_results"] = rows
        attrs["score"] = total
        return attrs

    def validate_score(self, value):
        grading_result = self.context["grading_result"]
        if value is not None and value > grading_result.max_score:
            raise serializers.ValidationError("Final score cannot exceed the max score.")
        return value

    def normalized_data(self):
        grading_result = self.context["grading_result"]
        return {
            "score": self.validated_data.get(
                "score",
                grading_result.score,
            ),
            "feedback": self.validated_data.get(
                "feedback",
                grading_result.feedback,
            )
            or "",
            "needs_review": self.validated_data.get(
                "needs_review",
                grading_result.needs_review,
            ),
            "criterion_results": self.validated_data.get("criterion_results"),
        }


class ReviewReferenceSerializer(serializers.Serializer):
    question_part_id = serializers.IntegerField()
    answer_text = serializers.CharField(allow_blank=True)


class SubmissionGradingSerializer(serializers.Serializer):
    submission = StudentSubmissionSerializer()
    answer_parts = SubmissionAnswerPartSerializer(many=True)
    grading_results = GradingResultSerializer(many=True)
    questions = RubricQuestionSerializer(many=True)
    reference_answers = ReviewReferenceSerializer(many=True)


def serialize_submission_grading(submission):
    questions = list(
        question_queryset_for_assignment(submission.assignment)
        .select_related("reference_answer")
        .prefetch_related("rubric_criteria")
    )
    return {
        "submission": submission,
        "answer_parts": submission.answer_parts.all(),
        "grading_results": submission.grading_results.all(),
        "questions": [build_rubric_question_item(question) for question in questions],
        "reference_answers": [build_reference_answer_item(question) for question in questions],
    }


@extend_schema_view(
    patch=api_schema(
        method="patch",
        operation_id="edit_answer",
        tag="Review",
        summary="Correct the displayed answer without changing marks",
        request=MappedAnswerEditSerializer,
        response=SubmissionAnswerPartSerializer,
    )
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
        submission = get_object_or_404(
            StudentSubmission.objects.select_for_update(), pk=submission.pk
        )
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
            return Response(
                {"code": "stale_answer", "detail": "The answer changed. Reload before saving."},
                status=409,
            )
        if answer_text != part.answer_text:
            part.answer_text = answer_text
            part.extraction_status = "readable" if answer_text.strip() else "blank"
            part.extraction_issue = None
            part.revision += 1
            part.save(
                update_fields=(
                    "answer_text",
                    "extraction_status",
                    "extraction_issue",
                    "revision",
                    "updated_at",
                )
            )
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
    @api_schema(
        method="delete",
        operation_id="dismiss_removal",
        tag="Review",
        summary="Dismiss a historical question notice",
        code=204,
    )
    @transaction.atomic
    def delete(self, request, submission_id, question_id):
        submission = self.get_submission(submission_id)
        submission = get_object_or_404(
            StudentSubmission.objects.select_for_update(), pk=submission.pk
        )
        submission.removed_questions.pop(str(question_id), None)
        submission.save(update_fields=("removed_questions", "updated_at"))
        return Response(status=204)


@extend_schema_view(
    get=api_schema(
        method="get",
        operation_id="get_submission",
        tag="Review",
        summary="Read student work, grade versions and marking guide",
        response=SubmissionGradingSerializer,
    ),
)
class SubmissionDetailView(TeacherScopedArtifactView):
    def get(self, request, submission_id):
        submission = self.get_submission(submission_id)
        payload = serialize_submission_grading(submission)
        return Response(SubmissionGradingSerializer(payload).data)


@extend_schema_view(
    patch=api_schema(
        method="patch",
        operation_id="edit_grade",
        tag="Review",
        summary="Save teacher feedback or scores using grade_updated_at",
        request=GradingResultReviewSerializer,
        response=GradingResultSerializer,
        errors={409: APIErrorSerializer},
    )
)
class GradeView(TeacherScopedArtifactView):
    @transaction.atomic
    def patch(self, request, submission_id, question_id):
        owned = self.get_submission(submission_id)
        assignment = get_object_or_404(
            Assignment.objects.select_for_update(), pk=owned.assignment_id, teacher=request.user
        )
        self.require_reviewed_questions(assignment)
        submission = get_object_or_404(assignment.submissions.select_for_update(), pk=submission_id)
        question = get_object_or_404(
            question_queryset_for_assignment(assignment).select_for_update(), pk=question_id
        )
        result = (
            submission.grading_results.select_for_update().filter(question_part=question).first()
        )
        if result is None:
            result = GradingResult(
                submission=submission, question_part=question, max_score=question.max_marks or 0
            )
        serializer = GradingResultReviewSerializer(
            data=request.data, context={"grading_result": result}
        )
        serializer.is_valid(raise_exception=True)
        try:
            result = save_grading_review(result, **serializer.normalized_data())
        except SubmissionGradingInProgressError as exc:
            return Response({"detail": str(exc)}, status=409)
        return Response(GradingResultSerializer(result).data)


@extend_schema_view(
    post=api_schema(
        method="post",
        operation_id="reopen_submission",
        tag="Review",
        summary="Reopen a finalized student and keep grades",
        request=None,
        response=StudentSubmissionSerializer,
        errors={409: APIErrorSerializer},
    )
)
class SubmissionReopenView(TeacherScopedArtifactView):
    @transaction.atomic
    def post(self, request, submission_id):
        lock_coordinator()
        owned = self.get_submission(submission_id)
        student = get_object_or_404(StudentSubmission.objects.select_for_update(), pk=owned.pk)
        if student.grading_status != StudentSubmission.GradingStatus.FINALIZED:
            return Response({"detail": "Only finalized submissions can be reopened."}, status=409)
        student.grading_status = StudentSubmission.GradingStatus.REVIEWED
        student.finalized_at = None
        student.save(update_fields=("grading_status", "finalized_at", "updated_at"))
        return Response(StudentSubmissionSerializer(student).data)


@extend_schema_view(
    post=api_schema(
        method="post",
        operation_id="finalize_submission",
        tag="Review",
        summary="Finalize complete scores after review",
        response=StudentSubmissionSerializer,
        errors={409: APIErrorSerializer},
    ),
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
