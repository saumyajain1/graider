"""Golden v3 inputs, five provider messages and publishable grading checkpoint."""

import json
from pathlib import Path
from unittest.mock import Mock

from django.test import SimpleTestCase

from ..execution import execute_recipe

FIXTURE = Path(__file__).with_name("prompt_v3.json")


def replay(case):
    calls = {}

    def parse(operation, response_format, system_prompt, user_prompt, **kwargs):
        calls[operation] = [system_prompt, user_prompt, response_format.__name__]
        if operation == "submission_grading":
            return response_format.model_validate(case["response"])
        if operation == "answer_mapping":
            return response_format.model_validate(case["checkpoint"])
        if operation == "rubric_generation":
            return response_format.model_validate(
                {"criteria": [{"title": "T", "description": "D", "max_points": 5}]}
            )
        return Mock()

    service = Mock(parse=parse)
    step = Mock()
    step.job.input_snapshot = case["snapshot"]
    step.job.steps.get.return_value.checkpoint = case["checkpoint"]
    for operation, key in (
        ("questions", "extract"),
        ("reference_answers", "reference:2"),
        ("rubric", "rubric:2"),
        ("grade_submission", "map"),
        ("grade_submission", "grade:2"),
    ):
        step.job.operation, step.key = operation, key
        result = execute_recipe(step, service)
    return {"messages": calls, "grade": result}


class PromptContractTests(SimpleTestCase):
    def test_v3_messages_and_checkpoint_without_database(self):
        case = json.loads(FIXTURE.read_text())
        self.assertEqual(replay(case), case["expected"])
