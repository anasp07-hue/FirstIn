"""Which resume pieces a tailored resume keeps, chosen by rules (ADR 0023).

Everything is kept, in the model's wording where it gave one, unless the resume runs past
`tailoring.max_pages`; then the least relevant lines go, one at a time (`drop_least`).

The relevance scores aren't trusted to cut on their own. On a resume whose bullets describe
products rather than tools, they're mostly noise (cosines 0.48-0.58 for every bullet of a
software internship), and a cut at 40 % of the best kept only the vague bullet that happened to
share the word "software" with the title. Pages are the real limit, and an untailored resume that
fits loses nothing. The model's choices aren't used: measured over 10 listings, qwen3:14b kept
every retail bullet on five tech resumes and dropped three relevant software bullets for a
backend role. Its part is the wording, which the fabrication check still compares with the source.
"""

from app.resume.schema import MasterResume
from app.resume.units import piece_texts
from app.tailoring.guide import piece_group
from app.tailoring.types import BulletOut, ProjectOut, RoleOut, TailorReply


def select(reply: TailorReply, master: MasterResume) -> TailorReply:
    """Every role, project and bullet of `master`, with the model's wording where it gave one.

    Pieces the model wasn't shown (cut for prompt length) come back as written."""
    written = {b.ref.strip(): b.text for p in [*reply.roles, *reply.projects] for b in p.bullets}

    def bullets(parent: str, texts: list[str]) -> list[BulletOut]:
        refs = (f"{parent}.{j}" for j in range(1, len(texts) + 1))
        return [
            BulletOut(ref=r, text=written.get(r, text)) for r, text in zip(refs, texts, strict=True)
        ]

    roles = [
        RoleOut(ref=f"E{i}", bullets=bullets(f"E{i}", job.bullets))
        for i, job in enumerate(master.experience, 1)
    ]
    projects = [
        ProjectOut(ref=f"P{i}", bullets=bullets(f"P{i}", project.bullets))
        for i, project in enumerate(master.projects, 1)
    ]
    return TailorReply(summary=reply.summary, roles=roles, projects=projects)


def drop_least(
    reply: TailorReply, master: MasterResume, relevance: dict[str, float]
) -> TailorReply | None:
    """`reply` without its least relevant line, or None when nothing more can go.

    A role keeps at least one bullet (every role stays). A project keeps at least one too, and a
    project down to one bullet (or with none) can go whole, ranked by the project's own score.
    Ties drop the line further down the master resume.

    Each kind of piece (`piece_group`) is scored on its own scale, so a score counts as a share
    of the best of its kind: with or without embeddings, the order is the same kind of order.
    """
    position = {ref: n for n, ref in enumerate(piece_texts(master))}
    best: dict[str, float] = {}
    for ref, score in relevance.items():
        best[piece_group(ref)] = max(best.get(piece_group(ref), 0.0), score)

    def share(ref: str) -> float:
        top = best.get(piece_group(ref), 0.0)
        return relevance.get(ref, 0.0) / top if top > 0 else 0.0

    candidates: list[str] = []
    for piece in [*reply.roles, *reply.projects]:
        if len(piece.bullets) > 1:
            candidates += [b.ref for b in piece.bullets]
    candidates += [p.ref for p in reply.projects if len(p.bullets) <= 1]
    if not candidates:
        return None
    least = min(candidates, key=lambda r: (share(r), -position.get(r, 0)))

    def without(bullets: list[BulletOut]) -> list[BulletOut]:
        return [b for b in bullets if b.ref != least]

    return TailorReply(
        summary=reply.summary,
        roles=[role.model_copy(update={"bullets": without(role.bullets)}) for role in reply.roles],
        projects=[
            project.model_copy(update={"bullets": without(project.bullets)})
            for project in reply.projects
            if project.ref != least
        ],
    )
