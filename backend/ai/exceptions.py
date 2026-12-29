class LLMConfigurationError(Exception):
    pass


class LLMGenerationError(Exception):
    pass


class PDFInputError(LLMGenerationError):
    pass


class LLMTransientError(LLMGenerationError):
    pass


class LLMSpendLimitError(LLMGenerationError):
    pass


def public_llm_error(exc):
    if isinstance(exc, PDFInputError):
        return "Cannot read the saved PDF. Upload a valid, unlocked PDF again or paste the text."
    if isinstance(exc, LLMSpendLimitError):
        return (
            "AI is unavailable because its spending limit has been reached. Please try again later."
        )
    if isinstance(exc, LLMConfigurationError):
        return "AI is temporarily unavailable. Please try again later."
    return "AI request failed. Please try again."
