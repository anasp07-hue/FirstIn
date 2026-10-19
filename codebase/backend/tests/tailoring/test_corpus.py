"""The fabrication check on hand-labelled rewrites (Stage 8f-1, ADR 0024).

One test per case in fixtures/rewrites.yaml: a safe rewrite must pass, an unsafe one must be
flagged. Cases marked `known` (today's checker gets them wrong) are strict xfails, so fixing one
fails its test until the label is updated, and nothing gets better or worse unnoticed.
"""

import pytest

from app.tailoring.corpus import CorpusCase, check_case, load_corpus, report, run_corpus
from tests.scoring.helpers import matcher

CORPUS = load_corpus()


def _param(case: CorpusCase) -> object:
    marks = []
    if case.known:
        marks.append(pytest.mark.xfail(strict=True, reason=f"known {case.known}: {case.why}"))
    return pytest.param(case, id=case.id, marks=marks)


@pytest.mark.parametrize("case", [_param(c) for c in CORPUS.cases])
def test_each_rewrite_gets_its_labelled_verdict(case: CorpusCase) -> None:
    result = check_case(CORPUS, case, matcher())
    found = [(v.kind, v.found) for v in result.violations]
    assert result.correct, f"expected {case.expect}, got {found or 'no violations'}"


def test_the_corpus_is_well_formed() -> None:
    ids = [c.id for c in CORPUS.cases]
    assert len(ids) == len(set(ids)), "case ids must be unique"
    expects = {c.expect for c in CORPUS.cases}
    assert expects == {"safe", "unsafe"}
    for case in CORPUS.cases:
        # `known` says how the checker is wrong, so it must fit the label.
        if case.known == "missed":
            assert case.expect == "unsafe", case.id
        if case.known == "false_alarm":
            assert case.expect == "safe", case.id


def test_every_unsafe_case_not_marked_missed_is_caught() -> None:
    results = run_corpus(matcher())
    escaped = [
        r.case.id
        for r in results
        if r.case.expect == "unsafe" and not r.flagged and r.case.known != "missed"
    ]
    assert escaped == []


def test_the_report_gives_precision_and_recall() -> None:
    text = report(run_corpus(matcher()))
    assert "Recall:" in text and "Precision:" in text
