import re

MATH_WARNING = "Check unmatched math delimiters in the saved text."


def math_warning(text):
    closing = None
    for token in re.findall(r"\\(?:\\|[()[\]])", text):
        if token == r"\\":
            continue
        if closing and token == closing:
            closing = None
        elif not closing and token in (r"\(", r"\["):
            closing = r"\)" if token == r"\(" else r"\]"
        else:
            return MATH_WARNING
    return MATH_WARNING if closing else ""
