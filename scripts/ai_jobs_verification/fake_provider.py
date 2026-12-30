"""Test-only SDK transports; never copied into the production image."""

import json
import os
import re
import time
from pathlib import Path
from uuid import uuid4

import httpx
import httpx2
from django.db import connection


def event(kind, **values):
    path = os.environ.get("GRAIDER_VERIFY_EVENTS")
    if path:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(
                descriptor,
                (json.dumps({"event": kind, "time": time.time(), **values}) + "\n").encode(),
            )
        finally:
            os.close(descriptor)


def pause(marker):
    path = Path(marker)
    info = getattr(connection.connection, "info", None)
    path.write_text(str(getattr(info, "backend_pid", "ready")))
    while not Path(str(path) + ".release").exists():
        time.sleep(0.01)


def reply(request):
    assert not connection.in_atomic_block and connection.get_autocommit()
    payload = json.loads(request.content)
    claude = request.url.host == "api.anthropic.com"
    if claude:
        assert request.url.path == "/v1/messages"
        schema = payload["output_config"]["format"]["schema"]["title"]
        prompt = payload["messages"][-1]["content"]
    else:
        assert request.url.host == "api.openai.com"
        assert request.url.path == "/v1/responses" and payload["store"] is False
        schema = payload["text"]["format"]["name"]
        prompt = payload["input"][-1]["content"]
    if isinstance(prompt, list):
        prompt = "".join(block.get("text", "") for block in prompt)
    request_id = uuid4().hex
    event("start", request_id=request_id, schema=schema)
    if os.environ.get("GRAIDER_VERIFY_FAULT") == "dispatch":
        pause(os.environ["GRAIDER_VERIFY_MARKER"])
    slow = "SLOW_STUDENT" in prompt
    time.sleep(
        float(os.environ.get("GRAIDER_VERIFY_SLOW_DELAY" if slow else "GRAIDER_VERIFY_DELAY", "0"))
    )
    if schema in ("SubmissionAnswerMappingSchema", "AnswerMappingV2"):
        output = {
            "answers": [
                {
                    "part_key": key,
                    "extracted_answer_text": ("SLOW_STUDENT " if slow else "")
                    + "2+2=4; addition is shown.",
                    "extraction_status": "readable",
                    **(
                        {"extraction_reason": None, "mapping_confidence": 0.98}
                        if schema == "SubmissionAnswerMappingSchema"
                        else {"extraction_issue": None, "mapping_issue": None}
                    ),
                }
                for key in re.findall(r"internal_key=([^\s]+)", prompt)
            ]
        }
    elif schema == "GeneratedQuestionGradeSchema":
        output = {
            "criteria": [
                {
                    "criterion_id": int(key),
                    "score": float(points),
                    "feedback": "Correct method and evidence in the synthetic response.",
                }
                for key, points in re.findall(r"criterion_id=(\d+):[^\n]*?\(([\d.]+) pts\)", prompt)
            ],
            "feedback": "The synthetic response satisfies the reference answer and rubric.",
            "reasoning_summary": "Each supplied criterion was assessed against the reference answer.",
            "confidence_score": 0.98,
            "needs_review": False,
        }
    elif schema == "GeneratedReferenceAnswerSchema":
        output = {"answer_text": "2 + 2 = 4."}
    elif schema == "GeneratedRubricSchema":
        output = {
            "criteria": [
                {"title": "Correct result", "description": "Correct addition.", "max_points": 5}
            ]
        }
    elif schema == "GeneratedQuestionSetSchema":
        output = {
            "parts": [
                {
                    "part_type": "question",
                    "source_label": "1",
                    "text": "What is 2+2?",
                    "max_marks": 5,
                }
            ]
        }
    else:
        raise AssertionError(f"Unsupported verification schema: {schema}")
    event("end", request_id=request_id, schema=schema)
    input_tokens = len(prompt) // 4
    output_tokens = len(json.dumps(output)) // 4
    usage = {"input_tokens": input_tokens, "output_tokens": output_tokens}
    if claude:
        return httpx2.Response(
            200,
            json={
                "id": "msg_" + request_id,
                "type": "message",
                "model": payload["model"],
                "stop_reason": "end_turn",
                "role": "assistant",
                "content": [{"type": "text", "text": json.dumps(output)}],
                "usage": usage,
            },
        )
    return httpx.Response(
        200,
        headers={"x-request-id": "verification-" + request_id},
        json={
            "id": "resp_verification",
            "object": "response",
            "created_at": 0,
            "status": "completed",
            "model": payload["model"],
            "output": [
                {
                    "type": "message",
                    "id": "msg_test",
                    "status": "completed",
                    "role": "assistant",
                    "content": [
                        {"type": "output_text", "text": json.dumps(output), "annotations": []}
                    ],
                }
            ],
            "usage": {
                **usage,
                "total_tokens": input_tokens + output_tokens,
                "input_tokens_details": {"cached_tokens": 0},
                "output_tokens_details": {"reasoning_tokens": 0},
            },
        },
    )


def install():
    # Intercept below the real sync SDKs. The capacity harness also uses HTTP
    # for its own localhost probes, which must continue to reach the app.
    def intercept(original):
        def handle(self, request):
            if request.url.host in ("localhost", "127.0.0.1"):
                return original(self, request)
            return reply(request)

        return handle

    for lib in (httpx, httpx2):
        lib.HTTPTransport.handle_request = intercept(lib.HTTPTransport.handle_request)
