# 0023. Relevance ranking: skills, shared words and meaning; rules choose and order

Date: 2026-10-13
Status: Accepted (Stage 8, "step C")

## Context
- The guide (ADR 0017) ranked a resume line only by the dictionary skills it names. On a resume
  whose bullets describe what was built ("a digital signage system deployed across multiple
  sites"), almost nothing ranked. On the Pinterest listing the guide said "no experience bullet
  mentions the listing's skills". That fails Stage 8's "every job shows a useful tailoring guide".
- The same thin ranking fed the model's `<analysis>`. The resume reviewer found that tailoring
  never changed the order of anything across 10 listings, six of them came back identical to
  the master, and listings asking for the same stack got different choices.

## Decision
- **One score per piece** (role bullet, project, project bullet), from `piece_scores` in
  `guide.py`:
  - **Skills:** 2 per required dictionary skill, 1 per nice-to-have, as before.
  - **Shared words:** each meaningful word the piece shares with the listing.
    - A word counts 1.5 if it's in the job title, 1 if it's in a required line, 0.5 if it's only
      in a nice-to-have line.
    - Words match loosely (`words.py`, shared with the fabrication check).
    - Ordinary English (`FILLER_WORDS`), words almost every listing uses (`COMMON_WORDS`:
      experience, team, build…) and words already counted as a skill are ignored.
  - **Meaning (embeddings):** cosine similarity of the piece with the listing (`similarity.py`,
    nomic-embed-text through scoring's cache; the listing is the "query", the lines the
    "documents").
    - With embeddings, the words-and-skills score and the meaning score each count half, times
      10. Both are scaled 0-1 within the piece's kind (role bullets, projects, project bullets):
      a whole project, counting all its bullets, would otherwise outscore any single bullet.
    - Meaning counts from 0.55 cosine; below that a line is about something else. With
      nomic-embed-text the author's lines score 0.44-0.69 against any listing, and retail lines
      around 0.50-0.54 against tech listings. Without a floor, scaling within the resume made
      the best line look relevant even when nothing fit.
    - A line is shown in the guide from a blended 0.4. Without embeddings (Ollama down), the
      words-and-skills score alone ranks, as the guide always could.
- **The guide says why** a line ranks: "Shows Python · Matches tracking, system · Close in
  meaning to the listing".
- **Rules set the order.** `assemble` orders what's kept by the ranking: most relevant first
  within each role, and among projects. Ties keep the model's order. Roles stay newest first.
- **Rules choose what's kept** (`select.py`). With rules ordering but the model still choosing,
  the eval showed erratic selection: all four retail bullets kept on five tech listings, and three
  relevant software bullets dropped for a backend role. So the rules choose:
  - everything is kept while the resume fits in `tailoring.max_pages` (config, default 1);
  - past it, the least relevant line goes, one at a time, rendering the PDF again each time.
    Every role keeps at least one bullet. A project keeps at least one too, and a project down
    to one bullet can go whole, ranked by the project's own score. Each score counts as a share
    of the best of its kind (role bullets, projects, project bullets are on different scales).
    Ties drop the line further down the master resume.

  (Revised 2026-10-14.) The first version kept what scored at least 40 % of the best of its kind.
  On this resume the scores are mostly noise: its bullets describe products, not tools, and every
  bullet of the software internship sits at 0.48-0.58 cosine. In 7 of 10 eval listings that cut
  kept only a vague, generic bullet about "software solutions" (it shares "software"
  with the title) and dropped the three concrete ones. The full master fits on one
  page, so the cut bought no space; it only removed experience. Pages are the real limit, and an
  untailored resume that fits loses nothing.

  The model's part is the wording: a kept bullet it reworded keeps the rewording, still checked
  by the fabrication check (ADR 0020). Today it rewords almost nothing, so tailoring is in effect
  all rules. That is fast, consistent, and the same for the same inputs. The model earns a larger
  part when a stronger one is available (Stage 11) or a better approach is found.
- **The guide page never calls the model.** It reads vectors from the cache only:
  - the listing's vector is the one scoring already stores for the job;
  - rescoring embeds the resume's lines (`piece_documents`).

  If anything is missing, the guide ranks by words and skills. Tailoring embeds whatever is
  missing. This keeps the rule that the guide uses no model call, and a slow or busy Ollama can't
  hold up the page. Explain more uses the same cached ranking, so it reasons over what the page
  shows.

## Alternatives considered
- **Embeddings only as a tie-breaker** (built first, the user's first choice). On this resume
  the shared words are mostly coincidence ("times", "event", "Managed"), and the ML listing got
  nothing, so a tie-breaker was too weak.
- **Only reading a listing's bullet lines,** to drop the prose noise. It removed real matches on
  the fixtures and left the noise on real listings. Reverted.
- **Down-weighting words common across the user's saved listings (IDF).** It reduces noise, but
  it still can't link "LLM chatbot" to "machine learning".
- **Letting the model order.** It never did across 10 listings, even when asked.
- **Letting the model choose, ordered by rules.** Built and measured. Its choices were erratic
  (above).
- **Keeping what scores at least 40 % of the best** (built first, revised above). The scores
  aren't precise enough to cut on.
- **Deciding per role** (a role related to the listing keeps every bullet; an unrelated one is cut
  to its best one or two). Closer to what a recruiter does, but "related" needs another hand-set
  threshold, and this resume's bullets give too little signal to set it reliably.

## Consequences
- **Still open (code review of step C):** the model is still asked to choose bullets that the
  rules then override. That costs tokens, and a structural problem in a discarded choice can
  still reject a reply. Its role should be redefined (rewording only, or a different job), which
  depends on the next idea for quality.
- Every listing gets a ranking. The order of a tailored resume is deterministic for a given
  resume, listing and model.
- With a master that fits on one page, tailoring only reorders (and rewords); selection matters
  once the master grows into a career inventory (FR-1). Fitting re-assembles, re-checks and
  renders the PDF once per dropped line, a few milliseconds each; worth caching only if a long
  master makes it slow.
- Only the PDF is measured. A DOCX's pages depend on the program that opens it, so the DOCX of
  a resume that just fits may run a little longer in Word.
- The guide shows meaning only after a rescore has cached the resume's lines (and the job is
  scored). Until then it ranks by words and skills.
- Weights (title 1.5, required 1, nice 0.5, half and half, list from 0.4, meaning
  floor 0.55, spread 0.1) are hand-set. Re-check them with the eval and the reviewer when the resume or the model changes.
- Coincidental shared words still score; the meaning half dilutes them.
