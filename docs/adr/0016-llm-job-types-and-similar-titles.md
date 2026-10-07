# 0016. LLM in the search: a job-type cascade and suggested similar titles

Date: 2026-10-07
Status: Accepted

## Context
The Stage 7 follow-ups are the first real uses of `LLMProvider.generate_json` (ADR 0015).
- **Job types.** The title and source-field rules (Stage 2) leave many jobs undecided (Greenhouse
  gives no type), and undecided jobs count as full-time. With `search.job_types: [internship]`, an
  internship whose title doesn't say "intern" was dropped, and scoring's seniority and job-type checks
  guessed too.
- **Similar listings.** "Include similar listings" only knew the synonyms in keyword groups.
- Local generation is slow: about 1 s for a short prompt and about 7 s for a 1,100-token job
  description on qwen3:14b. Job descriptions are untrusted input.

## Decision
- **Job types are a cascade:** the rules first, the LLM only for what they leave undecided.
  - Which jobs reach the LLM: only with a `search.job_types` preference set, and only jobs that pass
    every other filter (keywords, excluded words, location, age). The job-type filter moved to the
    end of `reject_reason`, so "job type" as a reject reason means the rest passed. Without a
    preference the answer changes no filter and no score check, except that scoring's seniority check
    would count an internship as entry level, which isn't worth about 7 s per job.
  - A cached answer is used even after the model becomes unreachable mid-refresh.
  - How the answer is used: it goes into the listing before the job-type filter and is stored as the
    job's `employment_type`.
  - Caching: answers are kept in `job_type_guess`, keyed on a hash of title + company + description
    and the model (like the embedding cache), so a listing is asked about once. An edited listing or
    a different model asks again. "unknown" and unusable replies are cached as undecided; asking again
    would give the same reply.
  - When the model can't be reached, nothing is cached and the classifier stops asking for the rest
    of the refresh (a small circuit breaker), so the refresh still finishes on rules alone.
  - Cap: at most 50 new questions per refresh (cached answers don't count). The rest stay undecided
    and are asked about on the next refresh.
  - Prompt injection: every field of the posting goes inside `<job_posting>` tags via
    `app/llm/prompts.py` `fenced()`, which removes that tag inside the text in any case or spacing
    (Stage 8 uses the same helper). The system prompt says it is data. The reply schema allows only five fixed values,
    so a planted instruction can at worst choose the wrong type.
- **Similar titles are one LLM call per keyword, not per job.**
  - When asked: during a refresh, only for dashboards with "Include similar listings" on and only for
    keywords without a saved list. Suggestions are added after the keyword-group expansion.
  - Storage: `similar_title` holds one row per normalized keyword, shared by every dashboard (like
    keyword groups), so the same keyword is never asked about twice.
  - Cleaning: suggestions become title-match phrases, so each must be two to five words, at most 60
    plain characters, not a repeat and not the keyword, with at most eight per keyword. A one-word
    "Engineer" would match nearly every job.
  - Editing: lists are shown in the dashboard edit form and edited with `PUT /similar-titles`. An
    edited list is marked `edited`. No saved list is regenerated, edited or not.
  - A failed call saves nothing and stops asking for that refresh.
- **Both helpers run outside any database transaction** and write their cache rows in their own short
  sessions, after the model answers. The dry run uses neither: it saves nothing and opens no database.

## Alternatives considered
- **Classify every undecided job, or every stored job.** More calls for jobs no dashboard wants; the
  spec limits it to keyword matches.
- **Classify even without a job-type preference.** Slightly better seniority checks, at minutes of
  model time on a first refresh of a big board.
- **Cache the answer only on `Job.employment_type`.** A job the LLM calls full-time is then dropped by
  an internship search and never stored, so it would be asked about again on every refresh.
- **Per-dashboard similar titles.** Simpler to edit in isolation, but the same keyword in two
  dashboards would cost two calls and could drift apart. Global matches how keyword groups work.
- **Semantic title matching with embeddings** (the Stage 4 follow-up). It needs a tuned cutoff and is
  harder to show and edit than a list of titles; it stays optional.
- **Regenerate suggestions on a schedule or when the model changes.** That would undo the user's edits;
  deleting the row (or editing it) is the way to change a list.

## Consequences
- The first refresh after a change asks about each undecided keyword match: 35 jobs took about 4.5
  minutes on qwen3:14b. Later refreshes hit the cache (20 s for the same dashboard). A smaller
  `OLLAMA_MODEL` is faster.
- A job's type may now be an LLM guess, and the dashboard doesn't say so yet (polish list).
- Removing a suggested title affects every dashboard with that keyword; the form says so.
- LLM problems during an API refresh go to the server log, not the response (polish list).
- Neither cache is pruned yet (Stage 10).
- **Decide before Stage 11:** these background helpers run on every refresh. With `LLM_PROVIDER=claude`
  they would send each new undecided job description to Anthropic and bill for it. Stage 11 should either
  keep them on the local model or make that cost explicit (the call log already records it).
