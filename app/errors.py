class LLMError(Exception):
    """The model could not produce a usable answer (network, limits, malformed output)."""


class LLMRefusal(LLMError):
    """The model's safety layer declined the request."""
