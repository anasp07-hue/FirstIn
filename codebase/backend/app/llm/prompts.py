"""Putting untrusted text (job descriptions, scraped pages) into a prompt safely.

The text goes between <tag> and </tag>, and the system prompt says what's inside is data, not
instructions. Inside the text, the "<" of anything shaped like that tag, in any case or spacing,
with or without attributes (</JOB_POSTING >, </job_posting x=1>), becomes "‹", so the text can't
close the block early and continue as "instructions". It's escaped rather than deleted: deleting
"</job_posting>" from "</job_post</job_posting>ing>" would join the leftovers into a new closing
tag (the classic "<scr<script>ipt>" trick), while a replaced character can't recombine.
This lowers the risk; the real limit is what the caller lets the reply do (a fixed set of
answers, a schema, the fabrication check in Stage 8).
"""

import re


def fenced(tag: str, text: str) -> str:
    inner = re.compile(rf"<(?=\s*/?\s*{re.escape(tag)}\b)", re.IGNORECASE).sub("‹", text)
    return f"<{tag}>\n{inner}\n</{tag}>"
