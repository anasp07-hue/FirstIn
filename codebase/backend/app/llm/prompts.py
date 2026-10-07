"""Putting untrusted text (job descriptions, scraped pages) into a prompt safely.

The text goes between <tag> and </tag>, and the system prompt says what's inside is data, not
instructions. Any tag of that name inside the text is removed first, in any case or spacing
(</JOB_POSTING >), so the text can't close the block early and continue as "instructions".
This lowers the risk; the real limit is what the caller lets the reply do (a fixed set of
answers, a schema, the fabrication check in Stage 8).
"""

import re


def fenced(tag: str, text: str) -> str:
    inner = re.compile(rf"<\s*/?\s*{re.escape(tag)}\s*>", re.IGNORECASE).sub("", text)
    return f"<{tag}>\n{inner}\n</{tag}>"
