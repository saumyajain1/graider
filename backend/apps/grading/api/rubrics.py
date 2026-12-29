from decimal import Decimal

from common.math_text import validate_math
from django.db import transaction
from drf_spectacular.utils import extend_schema_view
from rest_framework import serializers, status
from rest_framework.response import Response

from apps.ai_jobs.models import AIJob
from apps.ai_jobs.serializers import (
    JobDetailSerializer,
)
from apps.ai_jobs.views import background_response
from apps.assignments.models import QuestionPart
from config.schema import APIErrorSerializer, api_schema

from ..models import (
    RubricCriterion,
)
from ..services import saved_work
from ..services.review import (
    question_queryset_for_assignment,
)
from .reference_answers import ArtifactGenerationSerializer, require_content
from .scope import StrictWriteFields, TeacherScopedArtifactView


class RubricCriterionWriteSerializer(serializers.ModelSerializer):
    title = serializers.CharField(max_length=255, required=False, allow_blank=True)
    description = serializers.CharField(
        trim_whitespace=False, validators=[validate_math, require_content]
    )

    max_points = serializers.DecimalField(max_digits=6, decimal_places=2, min_value=Decimal("0.01"))

    def validate(self, attrs):
        question = self.instance.question_part
        points = attrs.get("max_points", self.instance.max_points)
        if question.max_marks is None or question.max_marks <= 0:
            raise serializers.ValidationError(
                {"max_points": "Set positive question total marks first."}
            )
        if points > question.max_marks:
            raise serializers.ValidationError(
                {"max_points": "Criterion points cannot exceed the question total marks."}
            )
        return attrs

    class Meta:
        model = RubricCriterion
        fields = (
            "id",
            "question_part",
            "title",
            "description",
            "max_points",
            "display_order",
            "created_by_ai",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "id",
            "question_part",
            "display_order",
            "created_by_ai",
            "created_at",
            "updated_at",
        )


class RubricCriterionResponseSerializer(serializers.ModelSerializer):
    class Meta:
        model = RubricCriterion
        fields = (
            "id",
            "title",
            "description",
            "max_points",
            "display_order",
            "created_by_ai",
            "created_at",
            "updated_at",
        )


class RubricQuestionSerializer(serializers.Serializer):
    question_part_id = serializers.IntegerField()
    part_key = serializers.CharField()
    source_label = serializers.CharField(allow_blank=True)
    display_label = serializers.CharField()
    question_text = serializers.CharField()
    max_marks = serializers.DecimalField(max_digits=6, decimal_places=2, allow_null=True)
    criteria = RubricCriterionResponseSerializer(many=True)


class RubricCriterionCreateSerializer(StrictWriteFields, serializers.Serializer):
    title = serializers.CharField(max_length=255, default="", allow_blank=True)
    description = serializers.CharField(
        trim_whitespace=False, validators=[validate_math, require_content]
    )
    max_points = serializers.DecimalField(max_digits=6, decimal_places=2, min_value=Decimal("0.01"))

    def validate(self, attrs):
        question = self.context["question"]
        if question.max_marks is None or question.max_marks <= 0:
            raise serializers.ValidationError(
                {"max_points": "Set positive question total marks first."}
            )
        if attrs["max_points"] > question.max_marks:
            raise serializers.ValidationError(
                {"max_points": "Criterion points cannot exceed the question total marks."}
            )
        return attrs


def build_rubric_question_item(question_part: QuestionPart):
    return {
        "question_part_id": question_part.id,
        "part_key": question_part.part_key,
        "source_label": question_part.source_label,
        "display_label": question_part.display_label,
        "question_text": question_part.text,
        "max_marks": question_part.max_marks,
        "criteria": RubricCriterionResponseSerializer(
            question_part.rubric_criteria.all(),
            many=True,
        ).data,
    }


def normalize_rubric_order(question_part):
    for index, item in enumerate(question_part.rubric_criteria.all()):
        if item.display_order != index:
            item.display_order = index
            item.save(update_fields=("display_order", "updated_at"))


@extend_schema_view(
    get=api_schema(
        method="get",
        operation_id="list_rubric",
        tag="Marking guide",
        summary="Read ordered criteria and question maxima",
        response=RubricQuestionSerializer(many=True),
    ),
)
class RubricListView(TeacherScopedArtifactView):
    def get(self, request, assignment_id):
        assignment = self.get_assignment(assignment_id)
        items = [
            build_rubric_question_item(question_part)
            for question_part in question_queryset_for_assignment(assignment).prefetch_related(
                "rubric_criteria"
            )
        ]
        return Response(RubricQuestionSerializer(items, many=True).data)


@extend_schema_view(
    post=api_schema(
        method="post",
        operation_id="add_criterion",
        tag="Marking guide",
        summary="Add a criterion with positive points",
        request=RubricCriterionCreateSerializer,
        protects_work=True,
        response=RubricCriterionResponseSerializer,
        code=201,
    ),
)
class RubricCriterionCreateView(TeacherScopedArtifactView):
    @transaction.atomic
    def post(self, request, question_id):
        question_part = self.locked_question(question_id)
        serializer = RubricCriterionCreateSerializer(
            data=request.data, context={"question": question_part}
        )
        serializer.is_valid(raise_exception=True)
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
        method="post",
        operation_id="generate_rubric",
        tag="Marking guide",
        summary="Queue missing or replacement rubric criteria",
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
        assignment = self.get_assignment(assignment_id, require_review=False)
        serializer = ArtifactGenerationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return background_response(
            request, AIJob.Operation.RUBRIC, assignment, options=serializer.validated_data
        )


@extend_schema_view(
    patch=api_schema(
        method="patch",
        operation_id="edit_criterion",
        tag="Marking guide",
        summary="Edit a criterion and preserve published snapshots",
        request=RubricCriterionWriteSerializer,
        response=RubricCriterionResponseSerializer,
        protects_work=True,
    ),
    delete=api_schema(
        method="delete",
        operation_id="delete_criterion",
        tag="Marking guide",
        summary="Remove a criterion from the live rubric",
        code=204,
        protects_work=True,
    ),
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
