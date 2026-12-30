from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiExample, OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import serializers


class APIErrorSerializer(serializers.Serializer):
    code = serializers.CharField(required=False)
    detail = serializers.CharField()


class SavedWorkConflictSerializer(APIErrorSerializer):
    student_count = serializers.IntegerField(required=False)
    grade_count = serializers.IntegerField(required=False)
    teacher_count = serializers.IntegerField(required=False)
    target_label = serializers.CharField(required=False)
    action = serializers.ChoiceField(
        choices=(
            "delete",
            "context",
            "marks",
            "replace",
            "rubric",
            "criterion",
            "regenerate",
            "regrade",
        ),
        required=False,
    )
    version = serializers.CharField(required=False, allow_blank=True)


def api_schema(
    *,
    method,
    operation_id,
    summary,
    tag,
    response=None,
    code=200,
    request=None,
    ai=False,
    protects_work=False,
    **kwargs,
):
    responses = {
        400: OpenApiResponse(
            OpenApiTypes.OBJECT, description="Invalid input: detail or field errors."
        ),
        403: OpenApiResponse(
            APIErrorSerializer, description="Login required or CSRF check failed."
        ),
        404: OpenApiResponse(
            APIErrorSerializer, description="Missing resource or another teacher's resource."
        ),
    }
    responses.update(response if isinstance(response, dict) else {code: response})
    if ai:
        kwargs["parameters"] = [
            *kwargs.get("parameters", []),
            OpenApiParameter(
                "Idempotency-Key",
                OpenApiTypes.STR,
                OpenApiParameter.HEADER,
                description="Optional unique action key. Replays the same job for repeated identical requests.",
            ),
        ]
        responses.update(
            {
                429: OpenApiResponse(
                    APIErrorSerializer, description="AI request rate or token quota exceeded."
                ),
                503: OpenApiResponse(
                    APIErrorSerializer,
                    description="AI processing paused, missing configuration or worker unavailable. Provider failures appear in job progress.",
                ),
            }
        )
    responses.update(kwargs.pop("errors", {}))
    if protects_work:
        kwargs["parameters"] = [
            *kwargs.get("parameters", []),
            OpenApiParameter(
                "X-Confirm-Impact",
                OpenApiTypes.STR,
                OpenApiParameter.HEADER,
                description="After teacher confirmation, repeat the same request with the version from the 409 response. Review and confirm again if it changes.",
            ),
        ]
        responses[409] = SavedWorkConflictSerializer
    parameters = kwargs.setdefault("parameters", [])
    if method != "get":
        parameters.append(
            OpenApiParameter(
                "X-CSRFToken",
                str,
                OpenApiParameter.HEADER,
                required=True,
                description="Current csrftoken cookie. Refresh after login.",
            )
        )
    if 429 in responses:
        parameters.append(
            OpenApiParameter(
                "Retry-After",
                int,
                OpenApiParameter.HEADER,
                response=[429],
                description="Seconds to wait when throttled.",
            )
        )
    if operation_id in (
        "create_assignment",
        "edit_assignment",
        "preview_source",
        "add_submission",
        "import_submissions",
    ):
        responses[413] = OpenApiResponse(
            APIErrorSerializer, description="Upload, text or row limit exceeded."
        )
    if operation_id in ("edit_question", "edit_answer"):
        responses.setdefault(409, APIErrorSerializer)
    if operation_id in ("grade_student", "grade_class"):
        examples = [
            OpenApiExample("First grade", value={"regrade": False}, request_only=True),
            OpenApiExample("Regrade", value={"regrade": True}, request_only=True),
            OpenApiExample(
                "Confirm affected work",
                status_codes=["409"],
                response_only=True,
                value={
                    "code": "confirmation_required",
                    "detail": "Review the scope before replacing saved grades.",
                    "action": "regrade",
                    "student_count": 1,
                    "grade_count": 3,
                    "teacher_count": 1,
                    "version": "opaque-version",
                    "target_label": "Student One",
                },
            ),
        ]
        if operation_id == "grade_student":
            examples.append(
                OpenApiExample(
                    "One saved answer",
                    request_only=True,
                    value={
                        "regrade": True,
                        "question_part_id": 3,
                        "answer_updated_at": "2026-01-01T00:00:00Z",
                    },
                )
            )
        kwargs["examples"] = examples
    if operation_id == "edit_grade":
        kwargs["examples"] = [
            OpenApiExample(
                "Manual entry",
                request_only=True,
                value={
                    "grade_updated_at": None,
                    "criterion_results": [{"criterion_id": 2, "score": "0.00", "feedback": ""}],
                },
            ),
            OpenApiExample(
                "Feedback only",
                request_only=True,
                value={"grade_updated_at": "2026-01-01T00:00:00Z", "feedback": "Correct."},
            ),
        ]
    kwargs.setdefault(
        "description",
        summary
        + ". "
        + (
            "Returns a durable receipt. Follow the job ID for progress."
            if ai
            else "Uses the current browser session."
            if tag == "Accounts"
            else "Only the owning teacher can access this resource."
        ),
    )
    return extend_schema(
        operation_id=operation_id,
        summary=summary,
        tags=[tag],
        request=request,
        responses=responses,
        **kwargs,
    )


def required_patch_fields(result, **kwargs):
    """PATCH normally makes every field optional. These methods require a precondition or full value."""
    required = {
        "edit_grade": ["grade_updated_at"],
        "edit_answer": ["updated_at", "answer_text"],
        "update_profile": ["full_name"],
    }
    for path in result["paths"].values():
        operation = path.get("patch", {})
        fields = required.get(operation.get("operationId"))
        if fields:
            body = operation["requestBody"]
            body["required"] = True
            for content in body["content"].values():
                component = content["schema"]["$ref"].rsplit("/", 1)[-1]
                result["components"]["schemas"][component]["required"] = fields
    return result
