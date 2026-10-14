"""Matching words loosely, shared by the fabrication check and the relevance ranking.

Words match once common endings are taken off ("developed", "developing" and "development" are one
word, "interfaces" and "interested" aren't), and small words ("the", "and", "of") are ignored.
Hyphens split words, so "user-interface-design" is three.
"""

import re

WORDS = re.compile(r"[^\W\d_][^\W_'-]*(?:'[a-z]+)?")
ENDINGS = ("ments", "ment", "ings", "ing", "ers", "er", "ies", "ied", "ed", "es", "s", "ly")
SMALL_WORDS = {
    "a", "an", "the", "and", "or", "but", "of", "to", "in", "on", "for", "by", "at",
    "from", "as", "into", "onto", "across", "through", "while", "that", "which",
    "who", "its", "it", "their", "this", "these", "those", "is", "are", "was", "were", "be",
    "been", "being", "has", "have", "had", "per", "each", "both", "all", "such", "so", "then",
    "also", "within", "between", "my", "our", "your", "i", "we", "am",
}  # fmt: skip


def stem(word: str) -> str:
    word = word.lower().removesuffix("'s")
    for ending in ENDINGS:
        if ending == "s" and word.endswith("ss"):
            continue  # "process", "class": the "s" is part of the word
        if word.endswith(ending) and len(word) - len(ending) >= 3:
            word = word[: -len(ending)] + ("y" if ending in ("ies", "ied") else "")
            break
        if ending == "ed" and word.endswith("ed") and len(word) == 4:
            word = word[:-1]  # "used" -> "use", "aged" -> "age"
            break
    # "create"/"created", "experience"/"experiences": a final "e" isn't part of the match.
    return word[:-1] if word.endswith("e") and len(word) > 4 else word


# For ranking (not the fabrication check, where "with" or "using" can start an added clause):
# ordinary English words that carry no meaning about a job, on top of SMALL_WORDS.
FILLER_WORDS = SMALL_WORDS | set(
    """
    with without using via about above after again against any because before below can could
    did do does doing down during few further he her here him his how if just me more most no
    nor not now off once only other out over own same she should some than there they too under
    until up very what when where why will would you us them approximately around specific
    various different multiple several many much every etc like well able make made get one two
    first new full simple based per day days
    """.split()
)
