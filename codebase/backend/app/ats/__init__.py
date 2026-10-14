"""How an applicant tracking system reads a resume file (FR-18a now, the Stage 12 scanner later).

`extract` turns a PDF or DOCX into plain text the way a text-based ATS parser does. Tailoring's
round-trip check (Stage 8d) and the ATS scanner (Stage 12) share it, so they can't disagree
(ADR 0018).
"""
