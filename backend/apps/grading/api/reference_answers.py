from common.math_text import validate_math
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
    ReferenceAnswer,
)
from ..services.review import (
    question_queryset_for_assignment,
)
from .scope import TeacherScopedArtifactView


def require_content(value):
    if not value.strip():
        raise serializers.ValidationError("Enter readable text.")


class ReferenceAnswerWriteSerializer(serializers.ModelSerializer):
    answer_text = serializers.CharField(
        trim_whitespace=False, validators=[validate_math, require_content]
    )

    class Meta:
        model = ReferenceAnswer
        fields = ("id", "answer_text", "source")
        read_only_fields = ("id",)


class ReferenceAnswerItemSerializer(serializers.Serializer):
    id = serializers.IntegerField(allow_null=True)
    question_part_id = serializers.IntegerField()
    part_key = serializers.CharField()
    source_label = serializers.CharField(allow_blank=True)
    display_label = serializers.CharField()
    question_text = serializers.CharField()
    max_marks = serializers.DecimalField(max_digits=6, decimal_places=2, allow_null=True)
    answer_text = serializers.CharField()
    version = serializers.IntegerField(allow_null=True)
    source = serializers.CharField(allow_null=True)


class ReferenceAnswerCreateSerializer(serializers.Serializer):
    question_part_id = serializers.IntegerField()
    answer_text = serializers.CharField(
        trim_whitespace=False, validators=[validate_math, require_content]
    )

    def validate_question_part_id(self, value):
        assignment = self.context["assignment"]
        if not assignment.question_parts.filter(
            id=value, part_type=QuestionPart.PartType.QUESTION
        ).exists():
            raise serializers.ValidationError("Choose a scored question from this assignment.")
        return value


def build_reference_answer_item(question_part: QuestionPart):
    answer = getattr(question_part, "reference_answer", None)
    return {
        "id": answer.id if answer else None,
        "question_part_id": question_part.id,
        "part_key": question_part.part_key,
        "source_label": question_part.source_label,
        "display_label": question_part.display_label,
        "question_text": question_part.text,
        "max_marks": question_part.max_marks,
        "answer_text": answer.answer_text if answer else "",
        "version": answer.version if answer else None,
        "source": answer.source if answer else None,
    }


class TargetQuestionSerializer(serializers.Serializer):
    question_part_id = serializers.IntegerField(required=False, allow_null=True)


class ArtifactGenerationSerializer(TargetQuestionSerializer):
    replace_existing = serializers.BooleanField(default=False)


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
