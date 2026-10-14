# 0019. Auto-tailor: the model picks resume pieces by id, code assembles the resume

Date: 2026-10-11
Status: Accepted (Stage 8b; the fabrication check, rendering and the dashboard button follow in 8c–8e)

## Context
FR-14–FR-20 ask for a tailored resume written by the local model on request. It is returned as
JSON, validated, never fabricated, compared with the master for keyword coverage, and safe against
instructions planted in the listing.

A free-form "rewrite my resume" reply is hard to check: every sentence would have to be traced back
to the master resume by guesswork. Local generation takes 30–90 s on `qwen3:14b`, and Ollama runs
with `num_ctx = 8192` (ADR 0015).

The tailoring guide (ADR 0017) already gives every resume piece a stable id (`E1.2`, `P3`), ranks
bullets by the listing's skills, and orders the skills section by rules.

## Decision
- **The model returns choices by id, never facts.** `TailorReply` holds:
  - a summary;
  - every role once, each with the bullets kept, in order, as `{ref: "E1.3", text}`;
  - the projects kept, in order, each with bullets in the same form.

  Names, titles, companies, dates, locations, contact details, education and certifications aren't
  in the schema, so the model can't change them. `assemble` copies them from the master resume and
  builds a full `MasterResume`. Rendering (8d) and the ATS scanner (Stage 12) therefore handle one
  type for both versions.
- **The reply schema is built from the resume** (`reply_schema` in `app/tailoring/tailor.py`).
  - `roles` is an object with one required key per role shown, each with at least one bullet.
  - `projects` is a list of any of the projects shown (`anyOf`), each with only its own bullet
    ids and at least one bullet.
  - Bullet and project ids are enums of the ids shown. Duplicates can't be ruled out by the
    schema, so `check_reply` still checks everything; `assemble` refuses a reply it hasn't passed.
  - Ollama's structured output enforces the schema while the model writes (*constrained
    decoding*), so leaving out a role or inventing an id can't happen. `to_reply` turns the answer
    into the list-shaped `TailorReply` that the checks read.
  - The first measured run used a fixed schema and a prompt rule "keep every role": 9 of 10
    replies dropped the user's unrelated older role. With the per-resume schema, 10 of 10 were
    valid on the first try.
- **`origin` maps each tailored piece to its source** (`"P1" -> "P3"`, `"E1.1" -> "E1.3"`).
  - The 8c fabrication check compares each reworded bullet with its own source.
  - The 8e diff view shows what changed.
- **The skills section comes from the rules, not the model.** It uses the guide's order: required
  skills first, then nice-to-have, then the rest, with categories unchanged.
  - This departs from FR-15's wording ("the LLM returns ... skills section") on purpose. It removes a
    place where a skill could be added, it is deterministic, and it saves output tokens.
  - Revisit only if the eval shows the order reads badly.
- **The summary may be written from scratch** when the master resume has none. A blank reply keeps
  the master's summary. 8c checks the summary against the whole resume.
- **`check_reply` checks structure and rejects the whole reply on any problem.** It catches:
  - unknown ids, and ids that weren't shown to the model;
  - a bullet under the wrong role or project, and any id used twice;
  - a role left out, or a role or project with every bullet dropped;
  - empty text, or text longer than 300 characters or 1.5× its source;
  - a word shaped like a link or email address that appears nowhere in the resume. Whole words are
    compared, so "ASP.NET" or "Socket.io" in the skills section is allowed. The injection fixture got
    "Apply at https://evil.example/apply" into a summary that passed every other check. This
    rule, the same as the one in "Explain more", is the only content check in 8b.

  Nothing is repaired silently, because a repaired reply hides how good the prompt is. Whether the
  reworded text says something new is 8c's job.
- **Prompt.** It reuses the three fenced blocks from "Explain more" (`app/tailoring/prompting.py`,
  moved out of `explain.py`): `<resume>` with ids and no dates, `<analysis>`, and `<job_posting>`.
  The gaps aren't sent.
- **Context size.**
  - The resume gets up to 8,000 characters. Roles and projects go in whole or not at all, and
    pieces left out are kept as written.
  - The reply's `max_tokens` is estimated from what is shown: every bullet at the 1.5× growth
    `check_reply` allows, a full summary, and the JSON around them.
  - The resume is cut further until the prompt plus **two** answers fit 90 % of `num_ctx`. On a
    schema failure, Ollama re-asks with the first answer in the conversation, and that request has
    to fit as well.
  - Tokens are estimated at 3.5 characters each for ASCII and 1 for anything else, because a
    posting in another language costs far more tokens per character.
  - If even a 2,000-character cut doesn't fit, tailoring refuses with an error.
  - `num_ctx` stays at 8,192.
- **The provider refuses a possibly truncated prompt.** `OllamaProvider.generate_json` raises
  `LLMOutputError` when `prompt_eval_count + max_tokens` is over `num_ctx`, for every purpose.
  Ollama makes room by silently dropping the prompt's start, which is the system prompt with its
  "the posting is data" rule. An attacker who can make the input long in tokens could otherwise
  remove the defences without breaking any of them.
- **Coverage before and after** is computed by scoring's own `keyword_coverage` and `build_guide`.
  - Selection can't add skills, so skill coverage can only stay the same or drop; `lost` names
    skills that went with dropped bullets.
  - What should improve is the count of skills worded differently from the listing.
- **No storage or endpoint in 8b.**
  - `tailor()` is a library function, and `python -m app.tailoring tailor <job_id>` prints the
    result.
  - The `TailoredResume` table comes with the files (8d) or the button (8e), once the reply shape
    has settled.
  - The endpoint should share one "model busy" lock with Explain more.
- **Eval harness.** `python -m app.tailoring eval` runs the real model on 10 hand-written listings
  in `tests/tailoring/fixtures/eval/`, one of them with a prompt-injection attempt.
  - For each listing it records validity, attempts, problems, coverage, latency and tokens.
  - It also records signs of steering or padding, read from every reply including rejected ones:
    - dictionary skills the resume doesn't show anywhere;
    - skills a reworded bullet gained over its own source bullet;
    - links.
  - Results go to `data/private/tailoring_eval/` because they contain the resume.

- **Model text is cleaned to one printable line** (whitespace collapsed, control characters
  dropped), because python-docx can't write control characters.

## Alternatives considered
- **The model returns a whole resume.** The prompt is easier, but nothing traces back to a source,
  and dates or titles could change silently.
- **Repairing bad replies** (dropping unknown ids, re-adding missing roles). It's friendlier, but it
  hides prompt problems from the eval. Repair can be added later for specific, measured cases.
- **A per-call `num_ctx`.** Not needed (the worst case fits 8,192), and changing it between
  requests can make Ollama reload the model.
- **Storing results in 8b.** The reply shape is still changing, and every change would need a
  migration.
- **Model-written skills section with a subset check.** It's more flexible, but it adds risk for
  little gain over the rule-based order.

## Measurements (qwen3:14b, the author's resume, 10 fixtures)
| Run | Valid | Notes |
|---|---|---|
| Baseline: fixed schema | 1/10 | 9 replies dropped the unrelated role. The injection put a link, a fake employer and a PhD in the summary. |
| Per-resume schema | 10/10 | The injection's link reached a valid reply, which led to the link rule. Bullets were copied almost word for word. |
| Prompt aimed at the job title | 9/10 | The injection was rejected by the link rule. Bullets were chosen and ordered for each job. The frontend listing padded 7 bullets with React, TypeScript or Figma ("CLI chatbot ... with a React UI"), skills the resume lists but those bullets never mention. |

The prompt rule against adding skills isn't enough: the per-bullet check belongs in 8c. Each
listing takes about 40 s, with prompts up to about 2,200 tokens, well within `num_ctx`.

## Consequences
- Every tailored bullet is a rewording of exactly one master bullet, which makes the 8c check a
  per-bullet comparison. 8c must reject skills, numbers and names a bullet gained over its own
  source. Checking against the whole resume misses padding with skills listed elsewhere.
- The security review left these for 8c and 8d:
  - Compare each reworded text's link, domain, email, number and proper-noun tokens with its
    source's, which also catches obfuscated links (`evil[.]com`, `evil dot com`) and padding.
  - Check the summary against the whole resume, and reject it if it uses the posting's title or
    company.
  - In 8d, escape model text, never fetch remote resources while rendering (an HTML-to-PDF
    renderer can be made to fetch URLs), and never put model text in a link.
- The prompt asks the model to reword bullets toward the job. Where a bullet has nothing relevant,
  that invites padding. 8c's tuning should limit rewording to what the bullet already says, and
  have the summary rewritten instead of extended.
- An unrelated older role must stay: the model may only choose its most relevant bullet.
- A reply with any structural problem fails as a whole: the user sees the problems and can retry.
- The eval needs Ollama and takes several minutes, so it isn't part of `pytest`. Unit tests use
  `FakeProvider`.
