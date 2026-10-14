# 0020. Fabrication check: per-piece provenance, flagged pieces reverted

Date: 2026-10-12
Status: Accepted (Stage 8c)

## Context
FR-16 says a tailored resume may not contain skills, employers, titles, dates, degrees or numbers
absent from the master resume. The rule is "enforced in code after generation; violations are
rejected and shown."

The 8b eval (ADR 0019) showed what the local model actually does:
- On a frontend listing, `qwen3:14b` padded seven bullets with React, TypeScript and Figma ("CLI
  chatbot ... with a user interface built using React"). Those skills are in the resume's skills
  section, so a check against the *whole* resume passes them.
- On the injection fixture it put a planted link, a fake employer and a PhD into the summary.

The prompt told it not to do either. Instructions don't guarantee anything; only code can.

## Decision
- **Provenance per piece.** `check_fabrication` (`app/tailoring/fabrication.py`, pure) compares each
  reworded bullet with the master bullet it came from (`origin`, ADR 0019).
  - The summary has no single source, so it's compared with `summary_evidence`: what the resume
    says the candidate did and studied (old summary, roles, bullets, projects, education,
    certifications).
    - The skills section is left out on purpose. A skill only listed there is something the
      candidate knows, and a summary sentence ties it to work: the second 8c run produced "Built
      interfaces using TypeScript and React" with no bullet showing either. The skills section is
      on the same page anyway.
    - Contact details are left out too, so a phone number's digits don't count as numbers the
      summary may use.
  - A piece is flagged for anything it gains that its source doesn't have:
    - **Skill:** dictionary skills, by canonical name, so an alias swap ("JS" → "JavaScript") is fine.
    - **Number:** digits, money, percentages, `10k`, `2x`, years, number words. Values are compared,
      so "$10,000" and "$10k" match. A new qualifier in front of a number ("approximately" →
      "over") counts too.
    - **Claim word:** a fixed list: led, managed, mentored, founded, senior, staff, principal,
      award, patent, certified, expert, ...
    - **Name:** degrees (PhD, MBA, B.S., Master's, ...), and capitalised names in an organisation
      position ("at Google", "for Initech Corporation", "Acme Inc").
    - **Link:** link and email words. Disguised dots (`[.]`, `(.)`, ` dot `) are undone first, so
      `evil[.]com` is caught.
    - **The hiring company's name,** unless the source already has it. It can only have come from
      the listing.
    - **A clause:** 3 or more words in a row that the source doesn't have. Small words ("with",
      "and", "on") neither count nor break a run, but "with", "using" and "via" count. Words match
      once common endings (-s, -ed, -ing, -ment, a final -e ...) are removed ("developed" =
      "development"). Matching on the first 5 letters merged "interfaces" with "Interested".
      The listing's name for a skill the source already shows counts as known.
      - This was added after the first 8c run. Two padded clauses got past every other rule: "...,
        with a focus on user interface design and functionality" and "..., with attention to user
        experience and visual design".
      - Replayed on that run's replies, it caught both, plus the skill padding, and reverted no
        honest rewording.
- **Lenient on other names.** Other new capitalised words and acronyms ("UI", "REST") are allowed.
  This was the user's choice: fewer false alarms, at some risk that a made-up name in an unusual
  position slips through.
- **Flagged pieces are reverted, not the whole reply.** `revert` puts each flagged bullet back as
  the master has it, and the summary back to the master's (or none).
  - The model's choice and order of pieces stay, because selection can't fabricate.
  - Violations are returned in `TailorResult.violations` so the user sees what was rejected.
  - The resume is fabrication-free by construction and always usable. The eval still counts
    violations, so how often the model makes things up stays visible.
- **The posting's job title, as a description of the candidate,** is flagged in the summary.
  - It counts only when a sentence starts with it ("Data engineer with ...", "As a data
    engineer, ...") and the candidate hasn't held that title.
  - Level words ("Intern", "Junior", a year) are dropped from the title first.
  - "Looking for a data engineering internship" is fine. Made-up seniority is caught by the claim
    words.
- **A steered reply is rejected whole.** A planted link or the hiring company's name can only
  have come from the listing. That means the posting steered the model, so its selection and
  other wording can't be trusted either. Every other violation reverts only its piece.
- **The prompt says where each skill is shown.** `<analysis>` lists each matched skill with the
  lines that show it, or "skills list only".
  - The summary instruction says to tie a skill to work only if that work's lines name it, and
    to leave out skills that are only in the skills list.
  - The old instruction, "naming the skills from <resume> that this job asks for", invited the
    misattribution.
- **`check_reply` is structure only again.** Its whole-resume link rule moved here as the
  per-piece link check, which (being a steering signal) still rejects the whole reply.

## How it was found
- **Second 8c run.** Bullets came back clean, but the `ats-resume-reviewer` agent found that 5 of
  10 summaries tied skills listed only in the skills section to specific projects.
- **High-effort code review.** It traced this to three causes:
  - the summary instruction;
  - `<analysis>` dropping where each skill appears;
  - the summary check reading the whole resume as one text.

  It also found the loose 5-letter matching, the ignored "using"/"with", the missing title check,
  contact digits counting as numbers, and that reverting only a link's piece kept the rest of a
  steered reply.

## Hardening from the 8c code and security reviews
- **Steering is decided against the whole resume.** A link or company violation rejects the
  whole reply only if that word appears nowhere in the resume, including the skills list,
  contact and project links (`is_steering`). Otherwise only the piece is reverted.
  - Before this, "ASP.NET" (link-shaped) or a past employer's name in a reworded bullet would
    have rejected the whole reply as "steered".
- **The company check:**
  - matches the company as written ("Ramp", not "ramp up");
  - also matches its core name ("Northwind" for "Northwind Inc.");
  - skips companies named after a skill ("MongoDB"), which the skill rule covers.
- **Names in an organisation position** ("at", "for", "from", "by", now also "with" and
  "alongside") that are dictionary skills are left to the skill rule, so "migrated data from
  Postgres" (the prompt's own wording swap) passes.
- **Text is normalised before checking.**
  - `_clean` applies NFKC and drops invisible characters (zero-width, variation selectors,
    U+034F), so "Le\u034fd" is seen as "Led".
  - Any non-ASCII letter, mark or digit the source doesn't have is a `character` violation. This
    catches look-alikes ("Lеd" with a Cyrillic е) that read as words the checks would flag.
    Dashes and curly quotes are fine.
- **Links:** any new `name.xx` or `name@xx` word counts, so "evil.ru" is caught.
  - Ideographic and full-width dots are undone first.
  - " dot " counts as a dot only before a domain ending, and not after "a", "an" or "the" ("a
    dot com marketplace" is prose).
- **Clause rule:** hyphens split words ("user-interface-design-and-visual-polish" is six), and
  "process" keeps its final "s".
- **Title rule:** years are dropped from the posting's title by pattern, not a fixed list.
- **Output:** `tailor` (the CLI) and the eval report share one piece-by-piece writer that shows
  each reverted piece and why. Model and listing text are escaped in the Markdown report, so a
  planted link or image doesn't render when it's previewed.

## How 8c ends: the model doesn't write the summary
- **Third 8c run** (`<analysis>` says where each skill is shown, and the summary instruction is
  stricter). Bullets stayed clean, but qwen3:14b still wrote keyword lists into 7 of 9 summaries
  ("Familiar with Python, SQL ...") and invented skills (SQL, REST APIs). The checker reverted
  them all, so the summaries were truthful but untailored.
- Each round of rules made the summaries safer, not better. The gap is the model's judgment, and
  that rules can only check words, not meaning.
- **Decision:** auto-tailor keeps the master summary. The reply schema has no summary field and
  the prompt says not to write one.
  - The summary checks stay, for a later provider. The model-written summary returns in Stage 11,
    where Claude writes it behind this same checker.
  - Option B is the alternative if Claude isn't wanted: the model chooses facts by id and code
    writes the sentences.
- **Thinking stays off.** `generate_json` gained a per-call `think` option. A run with it on was
  stopped before it finished, so there's no evidence it helps, and it costs 2-3x the time.
- **What 8c delivers:**
  - the model chooses and orders bullets and projects;
  - it may make a bullet's own words tighter, with the posting's name for a skill the bullet
    already names;
  - every fact is copied from the master;
  - every reworded bullet is checked against its source;
  - a steered reply is rejected.
- Quality is low (bullets come back almost word for word) but truthful.

## Alternatives considered
- **Reject the whole reply on any violation.** It's strictest and simplest, but with today's model
  most runs would fail, and the selection and order (which can't fabricate) would be thrown away
  with the bad wording.
- **Strict names:** any new capitalised word or acronym is a violation. Nothing invented slips
  through, but harmless rewordings ("user interface (UI)") get reverted.
- **Check against the whole resume** (as 8b's eval did). This misses the padding seen in practice.
- **Only the listed kinds, no clause rule.** That was the first version, and it missed made-up
  clauses that name nothing checkable.
- **Ask a second model to judge.** It is slower, isn't deterministic, and is itself open to the
  injection it's judging.
- **Named-entity recognition (spaCy).** It would add a large dependency and model for a check that
  the rules above already cover for resume bullets.

## Consequences
- Known gaps, for Stage 11 or the polish list:
  - meaning shifts made from the resume's own words ("inventory management **systems**" for
    store inventory);
  - a skill credited to the wrong project (per-project credit isn't checked);
  - little real rewording;
  - relevance ranking only by dictionary skills (step C, deferred).
- Fabrication can only reach a tailored resume through what the rules can't see:
  - meaning that shifts within one or two words ("built" → "designed", "helped" dropped);
  - a new capitalised name outside an organisation position, alone or with one other new word;
  - a skill missing from `skills.yaml`.

  The `ats-resume-reviewer` agent reviews sample outputs to measure this.
- A rewording that is honest but trips a rule (a number word used loosely, "head" in a non-title
  sense) is reverted to the original. That costs some tailoring, never truthfulness.
- The eval's "made-up claims caught" count is the number to drive down with prompt changes.
