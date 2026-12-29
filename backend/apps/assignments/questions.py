def build_part_key(assignment):
    existing_keys = set(assignment.question_parts.values_list("part_key", flat=True))
    index = 1
    while True:
        candidate = f"Q{index}"
        if candidate not in existing_keys:
            return candidate
        index += 1


def normalize_question_order(assignment):
    for index, question in enumerate(assignment.question_parts.order_by("display_order", "id")):
        if question.display_order != index:
            question.display_order = index
            question.save(update_fields=("display_order", "updated_at"))
