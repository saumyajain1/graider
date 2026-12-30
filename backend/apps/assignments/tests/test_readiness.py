from decimal import Decimal

from django.test import SimpleTestCase

from ..readiness import PartSummary, evaluate


class ReadinessTests(SimpleTestCase):
    def test_all_blockers_follow_display_order(self):
        context = PartSummary(3, "Stem", "context", True, "Text", None, False, ())
        question = PartSummary(
            1, "A", "question", False, "Question", Decimal("3"), False, ((Decimal("2"), ""),)
        )
        result = evaluate([context, question])
        self.assertFalse(result.can_grade)
        self.assertEqual(
            [i.code for i in result.issues],
            ["approval_required", "missing_reference", "invalid_criterion", "rubric_total"],
        )

    def test_exact_decimal_allocation_without_titles(self):
        part = PartSummary(
            1,
            "A",
            "question",
            False,
            "Text",
            Decimal("0.30"),
            True,
            ((Decimal("0.10"), "A"), (Decimal("0.20"), "B")),
        )
        self.assertTrue(evaluate([part]).can_grade)
