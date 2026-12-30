from ai.preferences import GradingPreferences, default_preferences
from common.math_text import validate_math
from common.uploads import (
    check_file_size,
    check_text_length,
    delete_name_after_commit,
    file_api_url,
    original_name,
    stored_upload,
)
from django.conf import settings
from django.db import transaction
from drf_spectacular.utils import extend_schema_field
from pydantic import ValidationError as PolicyError
from rest_framework import serializers
from rest_framework.exceptions import APIException

from .models import Assignment, QuestionPart
from .questions import build_part_key
from .readiness import assignment_readiness
from .services import extract_assignment_source, is_supported_text_upload


class ReadinessIssueSerializer(serializers.Serializer):
    code = serializers.CharField()
    question_id = serializers.IntegerField(allow_null=True)
    display_label = serializers.CharField(allow_blank=True)
    message = serializers.CharField()


class ReadinessSerializer(serializers.Serializer):
    questions_ready = serializers.BooleanField()
    reference_answers_ready = serializers.BooleanField()
    rubric_ready = serializers.BooleanField()
    can_grade = serializers.BooleanField()
    issues = ReadinessIssueSerializer(many=True)


class AssignmentSummarySerializer(serializers.ModelSerializer):
    status = serializers.SerializerMethodField()
    question_count = serializers.SerializerMethodField()
    approval_pending = serializers.SerializerMethodField()
    submission_count = serializers.SerializerMethodField()

    class Meta:
        model = Assignment
        fields = (
            "id",
            "title",
            "course_name",
            "created_at",
            "updated_at",
            "status",
            "question_count",
            "approval_pending",
            "submission_count",
        )

    def setup(self, obj):
        if getattr(self, "_current", None) is not obj:
            self._current = obj
            self.parts = getattr(obj, "setup_parts", None)
            if self.parts is None:
                self.parts = list(
                    obj.question_parts.select_related("reference_answer").prefetch_related(
                        "rubric_criteria"
                    )
                )
            self.ready = assignment_readiness(obj, self.parts)
        return self.ready

    def get_status(self, obj) -> str:
        return obj.status_for(self.setup(obj))

    def get_question_count(self, obj) -> int:
        self.setup(obj)
        return sum(p.part_type == "question" for p in self.parts)

    def get_approval_pending(self, obj) -> bool:
        return any(i.code == "approval_required" for i in self.setup(obj).issues)

    def get_submission_count(self, obj) -> int:
        return obj.student_count if hasattr(obj, "student_count") else obj.submissions.count()


class PreferenceConflict(APIException):
    status_code = 409
    default_detail = {
        "code": "stale_preferences",
        "detail": "Grading preferences changed. Reload and review the latest settings.",
    }


@extend_schema_field(GradingPreferences.model_json_schema())
class PreferenceField(serializers.JSONField):
    def to_internal_value(self, data):
        if not isinstance(data, dict):
            raise serializers.ValidationError("Supply a JSON object.")
        current = getattr(self.parent.instance, "grading_preferences", {})
        try:
            return GradingPreferences.model_validate(
                {**current, **data},
                context={"previous": current.get("grading_instructions")},
            ).model_dump()
        except PolicyError as exc:
            errors = {}
            for error in exc.errors(include_input=False, include_url=False):
                key = error["loc"][0]
                if key not in GradingPreferences.model_fields:
                    key = "unknown_field"
                errors.setdefault(key, []).append(error["msg"])
            raise serializers.ValidationError(errors) from None


class AssignmentSerializer(AssignmentSummarySerializer):
    grading_defaults = PreferenceField(read_only=True, default=default_preferences)
    grading_preferences = PreferenceField(required=False)
    preferences_version = serializers.IntegerField(required=False, min_value=1)

    readiness = serializers.SerializerMethodField()

    @extend_schema_field(ReadinessSerializer)
    def get_readiness(self, obj):
        return ReadinessSerializer(self.setup(obj)).data

    source_file = serializers.FileField(write_only=True, required=False, allow_null=True)
    source_text_mode = serializers.ChoiceField(
        choices=["file", "text"], write_only=True, required=False
    )
    source_file_url = serializers.SerializerMethodField()
    source_filename = serializers.SerializerMethodField()
    uses_pdf = serializers.SerializerMethodField()

    class Meta:
        model = Assignment
        fields = (
            "id",
            "title",
            "course_name",
            "description",
            "grading_defaults",
            "grading_preferences",
            "preferences_version",
            "raw_assignment_text",
            "source_file",
            "source_text_mode",
            "source_file_url",
            "source_filename",
            "uses_pdf",
            "ingestion_notes",
            "readiness",
            "status",
            "question_count",
            "approval_pending",
            "submission_count",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "id",
            "source_file_url",
            "source_filename",
            "uses_pdf",
            "ingestion_notes",
            "readiness",
            "status",
            "question_count",
            "approval_pending",
            "submission_count",
            "created_at",
            "updated_at",
        )

    def validate(self, attrs):
        if "grading_preferences" in attrs and self.instance is not None:
            if type(self.initial_data.get("preferences_version")) is not int:
                raise serializers.ValidationError(
                    {"preferences_version": "Include the current integer preferences version."}
                )
        elif "preferences_version" in attrs:
            raise serializers.ValidationError(
                {"preferences_version": "Only send a version when editing preferences."}
            )
        uploaded_file = attrs.get("source_file")
        if attrs.get("source_text_mode") == "file" and uploaded_file is None:
            raise serializers.ValidationError(
                {"source_text_mode": "Choose a replacement file first."}
            )
        if uploaded_file is not None and not is_supported_text_upload(uploaded_file):
            raise serializers.ValidationError(
                {"source_file": "Only .txt and .pdf files are supported."}
            )
        if uploaded_file is not None:
            check_file_size(uploaded_file, settings.GRAIDER_MAX_ASSIGNMENT_UPLOAD_BYTES)
        if (
            attrs.get("source_text_mode") == "text"
            and not attrs.get("raw_assignment_text", "").strip()
        ):
            raise serializers.ValidationError(
                {"raw_assignment_text": "Enter the edited text to keep."}
            )
        if "raw_assignment_text" in attrs:
            check_text_length(
                attrs["raw_assignment_text"],
                settings.GRAIDER_MAX_ASSIGNMENT_CHARS,
                "Assignment text",
            )

        if self.instance is None:
            raw_text = attrs.get("raw_assignment_text", "").strip()
            if not raw_text and uploaded_file is None:
                raise serializers.ValidationError(
                    {"raw_assignment_text": ("Provide assignment text or upload a .txt/.pdf file.")}
                )
        return attrs

    def create(self, validated_data):
        uploaded_file = validated_data.pop("source_file", None)
        source_mode = validated_data.pop("source_text_mode", None)
        extracted_text = ""
        note = ""

        if uploaded_file is not None:
            extracted_text, note = extract_assignment_source(uploaded_file)

        raw_text = validated_data.get("raw_assignment_text", "").strip()
        if not raw_text or source_mode == "file":
            if not extracted_text and (
                not uploaded_file or not uploaded_file.name.lower().endswith(".pdf")
            ):
                raise serializers.ValidationError(
                    {"source_file": (note or "No extractable text was found in the uploaded file.")}
                )
            validated_data["raw_assignment_text"] = extracted_text
        validated_data["ingestion_notes"] = (
            "" if validated_data.get("raw_assignment_text") else note
        )

        assignment = Assignment(
            teacher=self.context["request"].user,
            **validated_data,
        )
        if uploaded_file is not None:
            assignment.source_original_filename = original_name(uploaded_file)
            with stored_upload(assignment.source_file, uploaded_file):
                with transaction.atomic():
                    assignment.save()
        else:
            assignment.save()

        return assignment

    def update(self, instance, validated_data):
        version = validated_data.pop("preferences_version", None)
        preferences = validated_data.pop("grading_preferences", None)
        uploaded_file = validated_data.pop("source_file", None)
        note = instance.ingestion_notes
        source_mode = validated_data.pop("source_text_mode", None)
        raw_text_provided = "raw_assignment_text" in validated_data
        use_file = source_mode == "file" or (source_mode is None and not raw_text_provided)
        if source_mode == "text" and not raw_text_provided:
            raise serializers.ValidationError(
                {"raw_assignment_text": "Provide the edited text to keep."}
            )

        if uploaded_file is not None:
            extracted_text, note = extract_assignment_source(uploaded_file)
            if use_file:
                validated_data["raw_assignment_text"] = extracted_text
            if use_file and not extracted_text and not uploaded_file.name.lower().endswith(".pdf"):
                raise serializers.ValidationError(
                    {"source_file": (note or "No extractable text was found in the uploaded file.")}
                )

        for attr, value in validated_data.items():
            setattr(instance, attr, value)

        fields = set(validated_data)
        if uploaded_file or raw_text_provided:
            instance.ingestion_notes = "" if instance.raw_assignment_text.strip() else note
            fields.add("ingestion_notes")

        def persist():
            if preferences is not None:
                # Compare and write in one SQL statement, even on SQLite.
                current = Assignment.objects.filter(pk=instance.pk, preferences_version=version)
                if version != instance.preferences_version:
                    raise PreferenceConflict()
                if preferences != instance.grading_preferences:
                    if not current.update(
                        grading_preferences=preferences, preferences_version=version + 1
                    ):
                        raise PreferenceConflict()
                elif not current.exists():
                    raise PreferenceConflict()
            if fields:
                # A stale metadata form must never write an old policy back.
                instance.save(update_fields=fields | {"updated_at"})

        if uploaded_file is not None:
            old_storage = instance.source_file.storage
            old_name = instance.source_file.name
            instance.source_original_filename = original_name(uploaded_file)
            fields.update({"source_file", "source_original_filename"})
            with stored_upload(instance.source_file, uploaded_file):
                with transaction.atomic():
                    persist()
                    delete_name_after_commit(old_storage, old_name)
        else:
            with transaction.atomic():
                persist()
        instance.refresh_from_db()
        return instance

    def get_source_file_url(self, obj) -> str | None:
        return (
            file_api_url("assignment-source-file", assignment_id=obj.id)
            if obj.source_file
            else None
        )

    def get_uses_pdf(self, obj) -> bool:
        return bool(
            obj.source_file
            and obj.source_file.name.lower().endswith(".pdf")
            and not obj.raw_assignment_text.strip()
        )

    def get_source_filename(self, obj) -> str | None:
        return (
            (obj.source_original_filename or obj.source_file.name.split("/")[-1])
            if obj.source_file
            else None
        )


class QuestionPartSerializer(serializers.ModelSerializer):
    approve_version = serializers.DateTimeField(write_only=True, required=False)

    text = serializers.CharField(trim_whitespace=False, validators=[validate_math])

    def validate_text(self, text):
        if not text.strip():
            raise serializers.ValidationError("Enter question or context text.")
        return text

    max_marks = serializers.DecimalField(
        max_digits=6,
        decimal_places=2,
        allow_null=True,
        required=False,
        help_text="Positive total marks are required for scored questions. Context parts are unscored.",
    )
    display_label = serializers.SerializerMethodField()

    class Meta:
        model = QuestionPart
        fields = (
            "id",
            "approve_version",
            "assignment",
            "part_key",
            "source_label",
            "display_label",
            "parent_key",
            "part_type",
            "text",
            "max_marks",
            "display_order",
            "created_by_ai",
            "uncertainty_reason",
            "teacher_approved",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "id",
            "assignment",
            "part_key",
            "display_label",
            "display_order",
            "created_by_ai",
            "uncertainty_reason",
            "teacher_approved",
            "created_at",
            "updated_at",
        )

    def validate(self, attrs):
        part_type = attrs.get(
            "part_type", getattr(self.instance, "part_type", QuestionPart.PartType.QUESTION)
        )
        marks = attrs.get("max_marks", getattr(self.instance, "max_marks", None))
        editing_incomplete_draft = (
            self.instance and self.instance.approval_pending and self.instance.max_marks is None
        )
        if part_type == QuestionPart.PartType.QUESTION and (
            (marks is None and not editing_incomplete_draft) or (marks is not None and marks <= 0)
        ):
            raise serializers.ValidationError(
                {"max_marks": "Enter total marks greater than zero for each question."}
            )
        if part_type == QuestionPart.PartType.CONTEXT:
            attrs["max_marks"] = None
        if "approve_version" in attrs:
            if not self.instance or not self.instance.uncertainty_reason:
                raise serializers.ValidationError("Only flagged items need approval.")
            if part_type == "question" and not marks:
                raise serializers.ValidationError("Enter positive marks before approving.")
            text = attrs.get("text", self.instance.text)
            self.validate_text(text)
            validate_math(text)
        return attrs

    def update(self, instance, validated_data):
        if validated_data.pop("approve_version", None) is not None:
            instance.teacher_approved = True
        elif instance.uncertainty_reason and any(
            getattr(instance, field) != value for field, value in validated_data.items()
        ):
            instance.teacher_approved = False
        return super().update(instance, validated_data)

    def create(self, validated_data):
        validated_data.pop("approve_version", None)
        assignment = self.context["assignment"]
        display_order = assignment.question_parts.count()
        part_key = build_part_key(assignment)
        source_label = (validated_data.pop("source_label", "") or part_key).strip()
        return QuestionPart.objects.create(
            assignment=assignment,
            part_key=part_key,
            source_label=source_label,
            display_order=display_order,
            **validated_data,
        )

    def get_display_label(self, obj) -> str:
        return obj.display_label


class QuestionGenerateSerializer(serializers.Serializer):
    use_pdf = serializers.BooleanField(default=False)
    replace_existing = serializers.BooleanField(default=False)


class QuestionReorderSerializer(serializers.Serializer):
    question_ids = serializers.ListField(child=serializers.IntegerField(), allow_empty=False)


class SourcePreviewSerializer(serializers.Serializer):
    source_file = serializers.FileField()

    def validate_source_file(self, value):
        if not is_supported_text_upload(value):
            raise serializers.ValidationError("Only .txt and .pdf files are supported.")
        check_file_size(value, settings.GRAIDER_MAX_ASSIGNMENT_UPLOAD_BYTES)
        return value


class AIProviderLabelsSerializer(serializers.Serializer):
    question_generation = serializers.CharField()
    reference_answer = serializers.CharField()
    rubric_generation = serializers.CharField()
    answer_mapping = serializers.CharField()
    submission_grading = serializers.CharField()


class UploadLimitsSerializer(serializers.Serializer):
    ai_providers = AIProviderLabelsSerializer()
    assignment_bytes = serializers.IntegerField()
    submission_bytes = serializers.IntegerField()


class SourcePreviewResponseSerializer(serializers.Serializer):
    extracted_text = serializers.CharField(allow_blank=True)
    ingestion_notes = serializers.CharField(allow_blank=True)
