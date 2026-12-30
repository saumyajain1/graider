from datetime import timezone

from rest_framework import serializers

from config.ai_config import PROVIDER_LABELS

from .models import AIJob, AIJobAttempt, JobState


class JobFilterSerializer(serializers.Serializer):
    assignment_id = serializers.IntegerField(min_value=1, required=False)
    state = serializers.ChoiceField(choices=JobState.choices, required=False)
    active_only = serializers.BooleanField(required=False, default=False)


class JobRetrySerializer(serializers.Serializer):
    confirm_possible_charge = serializers.BooleanField(default=False)


class GradingJobRequestSerializer(serializers.Serializer):
    regrade = serializers.BooleanField()

    def to_internal_value(self, data):
        if (
            not isinstance(data, dict)
            or set(data) - self.fields.keys()
            or type(data.get("regrade")) is not bool
        ):
            raise serializers.ValidationError(
                {
                    "detail": "Send explicit grading intent and supported fields only. Refresh outdated tabs."
                }
            )
        return super().to_internal_value(data)


class SubmissionGradeRequestSerializer(GradingJobRequestSerializer):
    question_part_id = serializers.IntegerField(min_value=1, required=False)
    answer_updated_at = serializers.DateTimeField(required=False)

    def validate(self, attrs):
        target = attrs.get("question_part_id")
        if target and (not attrs["regrade"] or "answer_updated_at" not in attrs):
            raise serializers.ValidationError(
                "Confirm regrading the saved transcription for this question."
            )
        if "answer_updated_at" in attrs:
            if not target:
                raise serializers.ValidationError("Choose the question to regrade.")
            attrs["answer_updated_at"] = (
                attrs["answer_updated_at"].astimezone(timezone.utc).isoformat()
            )
        return attrs


class JobSummarySerializer(serializers.ModelSerializer):
    assignment_id = serializers.IntegerField(read_only=True, allow_null=True)
    submission_id = serializers.IntegerField(read_only=True, allow_null=True)
    parent_id = serializers.UUIDField(read_only=True, allow_null=True)
    assignment_title = serializers.CharField(
        source="assignment.title", read_only=True, default="Deleted assignment"
    )
    student_name = serializers.CharField(
        source="submission.student_name", read_only=True, default=""
    )
    question_part_id = serializers.SerializerMethodField()
    question_part_ids = serializers.SerializerMethodField()
    replace_existing = serializers.SerializerMethodField()
    provider_labels = serializers.SerializerMethodField()

    def get_provider_labels(self, obj) -> list[str]:
        # A retry can outlive the deployment whose capabilities the page now shows.
        labels = []
        config = obj.input_snapshot.get("configuration")
        if not isinstance(config, dict):
            return labels
        for task, label in (
            ("question_generation", "Questions"),
            ("reference_answer", "Reference answers"),
            ("rubric_generation", "Rubric"),
            ("answer_mapping", "Answer matching"),
            ("submission_grading", "Grading"),
        ):
            if isinstance(config.get(task), dict):
                provider = "openai" if obj.version == 1 else config[task].get("provider")
                if isinstance(provider, str) and provider in PROVIDER_LABELS:
                    labels.append(f"{label} · {PROVIDER_LABELS[provider]}")
        return labels

    def get_question_part_id(self, obj) -> int | None:
        return obj.input_snapshot.get("options", {}).get("question_part_id")

    def get_question_part_ids(self, obj) -> list[int]:
        return [
            int(step.key.split(":")[-1])
            for step in obj.steps.all()
            if step.key.rpartition(":")[-1].isdecimal()
        ]

    def get_replace_existing(self, obj) -> bool:
        return obj.input_snapshot.get("options", {}).get("replace_existing", False)

    class Meta:
        model = AIJob
        fields = (
            "id",
            "operation",
            "state",
            "assignment_id",
            "submission_id",
            "parent_id",
            "assignment_title",
            "student_name",
            "question_part_id",
            "question_part_ids",
            "replace_existing",
            "provider_labels",
            "completed_steps",
            "total_steps",
            "cancel_requested",
            "error_code",
            "error_message",
            "result_reference",
            "retry_after",
            "created_at",
            "updated_at",
            "finished_at",
        )
        read_only_fields = fields


class JobDetailSerializer(JobSummarySerializer):
    children = JobSummarySerializer(many=True, read_only=True)
    possible_duplicate_charge = serializers.SerializerMethodField()

    class Meta(JobSummarySerializer.Meta):
        fields = (*JobSummarySerializer.Meta.fields, "children", "possible_duplicate_charge")

    def get_possible_duplicate_charge(self, obj) -> bool:
        return (
            AIJobAttempt.objects.filter(
                step__job_id__in=[obj.id, *obj.children.values_list("id", flat=True)],
                state__in=(AIJobAttempt.State.DISPATCHED, AIJobAttempt.State.UNCERTAIN),
            )
            .exclude(step__state=JobState.SUCCEEDED)
            .exists()
        )
