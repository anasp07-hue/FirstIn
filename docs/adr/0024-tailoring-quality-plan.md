# 0024. Tailoring quality: rank per requirement, rewrite only, cited summary, revert-only verifier

Date: 2026-10-14
Status: Dropped 2026-12-05 (deferred after 8f-1 on 2026-10-19). Step 1 is built and stays; steps 2–6 won't be: auto-job became a personal tool, Stage 8f was cut, and without Stage 11 there's no Claude to resume it on.

## Context
Stage 8 tailors truthfully but barely:
- bullets come back almost word for word;
- the summary is the master's;
- on a resume that fits one page, the only change is order (ADR 0023).

A review of the code (2026-10-14) found causes in the pipeline, not only in the model:
- **The rules forbid real rewording.** The prompt only allows "rearranging and tightening the words
  already in it". The clause rule (`NEW_RUN = 3` in `fabrication.py`) reverts any run of three new
  content words. Generation runs at temperature 0. An honest rewrite almost always adds three new
  words, and how many reverts are false alarms has never been measured.
- **Similarity is computed against the whole listing.** `similarity.py` compares each line with the
  whole listing, and both are embedded as `search_document:`. One line against 6,000 characters,
  without nomic-embed-text's query/document split, gives cosines bunched at 0.48–0.58. That is the
  noise ADR 0023 found too weak to cut on.
- **The model does work that is thrown away.** It is asked to choose bullets, and `select.py`
  discards the choices (ADR 0023's open item). That costs tokens and attention, and a structural
  slip in a discarded choice can still reject a reply.
- **The summary was taken from the model** because it padded with keywords and credited
  skills-list-only skills (ADR 0020). The way back that ADR named, choosing facts by id, was never
  built.
- **The checks only see words.** They miss meaning shifts made of the resume's own words and a
  skill credited to the wrong project (ADR 0020's known gaps).

## Baseline (8f-1, 2026-10-14, qwen3:14b, main at e1e42d0)
- **Eval on the 10 fixtures:**
  - 10/10 valid on the first try; ATS check 10/10 PDF and DOCX;
  - mean 35 s per tailor (max 47 s); largest prompt 2,257 tokens.
  - Of 140 kept bullets, 8 were "reworded", 0 were reverted and 132 were unchanged. All 8 are the
    same spelling fix to one master bullet, so there was **no real rewording at all**.
  - Summaries tailored: 0/10 (by design since ADR 0020).
- **There was nothing to classify:** with no reverts, the fabrication check isn't what holds the
  rewording back on this run.
  - The model writes nothing new. The prompt ("rearranging and tightening the words already in it";
    "if nothing matters, copy it exactly") and temperature 0 are the measured cause.
  - Loosening the checker would change nothing, so **8f-3 (the model's task and prompt) is the
    main lever**.
- **Labelled corpus** (`tests/tailoring/fixtures/rewrites.yaml`, 43 made-up cases: 26 unsafe, 17
  safe; `python -m app.tailoring corpus`):
  - **Recall 69%** (18/26). All 8 misses are meaning shifts or inflated scope made of ordinary
    words: "helped migrate" → "migrated", "fixed bugs in" → "designed", "find" → "prevent",
    "spreadsheet" → "system", "fine-tuned", "production", "critical", "classmates" → "students
    across campus".
  - **Precision 82%** (18/22). False alarms:
    - 2 same-project skills (8f-3 makes these safe);
    - Flask implying Python;
    - one longer paraphrase caught by the clause rule.
- **What this means for the order:**
  - The misses only matter once the model rewords for real, and 8f-3 is meant to make it do that.
    So 8f-3 must not ship without a guard for meaning shifts: either 8f-5's verifier lands with
    it, or 8f-3 adds rules for the corpus's misses that are cheap to write (dropped "helped",
    a new qualifier like "critical" or "production").
  - The clause rule's false alarms are rare on the corpus (1 of 17 safe cases), so loosening it
    is low priority.

## Decision
Fix quality inside the existing pipeline, as five measured sub-steps (spec Stage 8f). Nothing is
rebuilt and no safeguard is removed.
1. **Measure first.**
   - Take a baseline eval.
   - Build a hand-labelled corpus of rewrites (safe or unsafe, with the reason) as a
     deterministic test of `check_fabrication`'s precision and recall.
   - Rule changes are judged on the corpus, not on whether more rewrites get through.
2. **Relevance per requirement.**
   - Requirement lines are embedded as `search_query:` and resume lines as `search_document:`.
   - A line scores its best match, with required lines weighted above nice-to-have. The
     words-and-skills half stays.
   - The requirement each line matched is kept and passed on.
   - The existing nomic-embed-text comes first. A Hugging Face model (`qwen3-embedding:0.6b`) is
     tried only through Ollama, behind `EMBED_MODEL`, and only if the eval shows a gain. No
     sentence-transformers or torch.
3. **The model only rewords.**
   - The reply schema no longer asks for a selection.
   - Only the top-N relevant bullets are sent, each with the requirements it matched and the
     posting's wording for skills it already shows.
   - The prompt says what a good rewrite may do and shows good and bad examples.
4. **Same-project skill evidence.**
   - A project bullet may name a skill another bullet of the same project shows: one project is
     one piece of work.
   - Role bullets stay per-bullet: one job holds unrelated tasks.
   - Numbers and metrics never move between bullets. `origin` stays one-to-one.
5. **Cited summary.**
   - The model writes 2–3 sentences, each listing the resume ids it draws on.
   - Each sentence is checked against only its cited pieces (plus role titles and education),
     with the existing rules (`_compare`), the title rule and the claim words.
   - If any sentence fails, the master summary stays.
6. **Revert-only verifier.**
   - After the rule checks, one batched qwen3:14b call judges each surviving rewrite against its
     source, and each summary sentence against its cited pieces. It checks for the same facts and
     the same meaning, with nothing credited to the wrong work.
   - It never sees the posting. Its only power is to revert.
   - If it fails or times out, everything it would have judged reverts (*fail closed*: when the
     check can't run, the safe outcome wins).

## Deferred (2026-10-19)
After 8f-1 the rest of 8f was parked:
- **Why:** the baseline shows the auto-tailor is truthful but only reorders lines. Making it reword
  safely needs 8f-2 to 8f-5 together (better ranking, a new prompt, a meaning-shift guard and a
  model verifier), each measured by hand. The tailoring guide and "Explain more" already give
  most of the value: which lines to lead with, the listing's wording, and the gaps.
- **What stays:**
  - the auto-tailor as built in Stage 8;
  - the 8f-1 corpus, as the fabrication check's regression test;
  - the eval's reworded / reverted / unchanged counts.
- **Started, then dropped:** a ranking check for 8f-2 (hand-picked lines per fixture listing,
  scored by concordance). It was never run.
- **If 8f resumes:** start at 8f-2 with that ranking check, since the eval barely sees ranking.
  Steps 2–6 below are still the plan. 8f-3 still must not ship without a meaning-shift guard.
  Stage 11 (Claude) may be the cheaper way to real rewording, behind the same checks and corpus.

## Alternatives considered
- **A new architecture or a Hugging Face model stack in-process.** Rejected: more memory and
  dependencies for gains nobody has measured, and the causes above live in the existing code.
- **Loosening the clause rule to let more rewrites through.** Rejected unless the corpus shows the
  reverts are false alarms and every unsafe case is still caught.
- **A code-templated summary from ids chosen by the model.** Safest, but it reads robotic. Kept as
  the fallback if cited sentences fail verification too often.
- **Waiting for Claude (Stage 11).** It costs money per use and leaves the default local model weak.
  The same checks will sit in front of Claude anyway.
- **An NLI (*natural language inference*) cross-encoder as the verifier.** It gives the same answer
  every time, but it adds torch. It is the next option if the Qwen verifier proves unreliable.
- **Evidence from sibling bullets of a role.** More room to reword, but a job holds unrelated tasks,
  and this is exactly how a metric or tool gets tied to the wrong accomplishment.

## Consequences
- This revises:
  - ADR 0020: the model writes the summary again, behind a cited, per-sentence check, and a model
    judge is now used, in revert-only form;
  - ADR 0023: similarity is per requirement, and the model no longer chooses.
- Tailoring gets slower: one more model call for the verifier, and more embeddings, which are
  cached. The eval reports the time; the target is within about twice today's.
- The verifier isn't deterministic. It can only make the output more conservative, never less
  truthful. The rule checks still run first and still decide alone when it's unavailable.
- The corpus becomes the regression net for every later prompt, model or provider change,
  Stage 11 included.
