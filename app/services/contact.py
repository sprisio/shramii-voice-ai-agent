"""Exact stop phrases shared with later conversation stages."""

from string import punctuation

STOP_PHRASES = frozenset(
    {
        "do not call me again",
        "stop calling me",
        "don't call me again",
        "please do not call me",
        "do not call me",
        "please do not call me again",
        "मुझे दोबारा कॉल मत करना",
        "mujhe dobara call mat karna",
    }
)


def is_opt_out(text: str) -> bool:
    phrase = " ".join(text.casefold().replace("’", "'").split())
    return phrase.strip(punctuation + " ।॥“”‘…") in STOP_PHRASES
