from common.math_text import validate_math
from django.db import transaction
from drf_spectacular.utils import extend_schema_view
from rest_framework import serializers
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
from .scope import StrictWriteFields, TeacherScopedArtifactView


def require_content(value):
    if not value.strip():
        raise serializers.ValidationError("Enter readable text.")


class ReferenceAnswerWriteSerializer(StrictWriteFields, serializers.ModelSerializer):
    answer_text = serializers.CharField(
        trim_whitespace=False, validators=[validate_math, require_content]
    )

    class Meta:
        model = ReferenceAnswer
        fields = ("id", "answer_text")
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


class TargetQuestionSerializer(StrictWriteFields, serializers.Serializer):
    question_part_id = serializers.IntegerField(required=False, allow_null=True)


class ArtifactGenerationSerializer(TargetQuestionSerializer):
    replace_existing = serializers.BooleanField(default=False)


@extend_schema_view(
    get=api_schema(
        method="get",
        operation_id="list_references",
        tag="Marking guide",
        summary="Read each question and its reference answer",
        response=ReferenceAnswerItemSerializer(many=True),
    ),
)
class ReferenceAnswerListView(TeacherScopedArtifactView):
    def get(self, request, assignment_id):
        assignment = self.get_assignment(assignment_id)
        items = [
            build_reference_answer_item(question_part)
            for question_part in question_queryset_for_assignment(assignment).select_related(
                "reference_answer"
            )
        ]
        return Response(ReferenceAnswerItemSerializer(items, many=True).data)


@extend_schema_view(
    post=api_schema(
        method="post",
        operation_id="generate_references",
        tag="Marking guide",
        summary="Queue missing or replacement reference answers",
        request=ArtifactGenerationSerializer,
        response=JobDetailSerializer,
        code=202,
        ai=True,
        errors={409: APIErrorSerializer},
    ),
)
class ReferenceAnswerGenerateView(TeacherScopedArtifactView):
    def post(self, request, assignment_id):
        assignment = self.get_assignment(assignment_id, require_review=False)
        serializer = ArtifactGenerationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return background_response(
            request, AIJob.Operation.REFERENCES, assignment, options=serializer.validated_data
        )


@extend_schema_view(
    put=api_schema(
        method="put",
        operation_id="save_reference",
        tag="Marking guide",
        summary="Set the complete teacher reference for a question",
        request=ReferenceAnswerWriteSerializer,
        response=ReferenceAnswerItemSerializer,
    )
)
class ReferenceAnswerDetailView(TeacherScopedArtifactView):
    @transaction.atomic
    def put(self, request, question_id):
        question = self.locked_question(question_id)
        serializer = ReferenceAnswerWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        text = serializer.validated_data["answer_text"]
        source = ReferenceAnswer.Source.TEACHER
        answer, created = ReferenceAnswer.objects.get_or_create(
            question_part=question, defaults={"answer_text": text, "source": source}
        )
        if not created and (answer.answer_text != text or answer.source != source):
            answer.answer_text = text
            answer.source = source
            answer.version += 1
            answer.save()
        question.reference_answer = answer
        return Response(ReferenceAnswerItemSerializer(build_reference_answer_item(question)).data)
