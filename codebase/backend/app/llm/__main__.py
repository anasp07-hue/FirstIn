"""`uv run python -m app.llm check`: try the configured models once and show what it cost.

Sends one tiny JSON request and one embedding through the provider LLM_PROVIDER names, so you
can see that Ollama is running, the models are pulled, and structured output works with your
model. Both calls are logged to the llm_call table like any other.
"""

import argparse
import sys
from typing import TextIO

from pydantic import BaseModel
from sqlmodel import Session, col, func, select

from app.config import ConfigError, load_config
from app.db import open_database
from app.llm import LLMError, LLMProvider, build_provider
from app.llm.calls import DbCallLog
from app.models import LLMCall
from app.settings import load_env_settings

EXIT_OK, EXIT_FAILED = 0, 1


class Colour(BaseModel):
    name: str
    hex: str


def check(llm: LLMProvider, out: TextIO) -> int:
    print(f"Provider {llm.name}: generation {llm.model}, embeddings {llm.embed_model}", file=out)
    failed = False
    try:
        colour = llm.generate_json(
            "You answer in JSON.",
            "Name one colour and its hex code.",
            Colour,
            purpose="check",
            max_tokens=100,
        )
        print(f"  generate_json ok: {colour.name} {colour.hex}", file=out)
    except LLMError as error:
        print(f"  generate_json failed: {error}", file=out)
        failed = True
    try:
        [vector] = llm.embed(["a short test sentence"])
        print(f"  embed ok: {len(vector)} numbers", file=out)
    except LLMError as error:
        print(f"  embed failed: {error}", file=out)
        failed = True
    return EXIT_FAILED if failed else EXIT_OK


def _known(count: int | None) -> str:
    return "?" if count is None else str(count)


def print_calls(session: Session, after_id: int, out: TextIO) -> None:
    rows = session.exec(select(LLMCall).where(col(LLMCall.id) > after_id).order_by(col(LLMCall.id)))
    print("\nLogged calls:", file=out)
    for row in rows:
        tokens = f"{_known(row.input_tokens)} in / {_known(row.output_tokens)} out"
        outcome = f"error: {row.error}" if row.error else "ok"
        print(
            f"  {row.operation:8} {row.model:24} {row.latency_ms:>7} ms  {tokens:16} {outcome}",
            file=out,
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.llm")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="try the configured models once")
    parser.parse_args(argv)
    try:
        config = load_config()
        settings = load_env_settings()
        engine = open_database(config.database_path)
    except ConfigError as error:
        print(error, file=sys.stderr)
        return EXIT_FAILED
    with Session(engine) as session:
        last_id = session.exec(select(func.max(LLMCall.id))).one() or 0
    status = check(build_provider(settings, DbCallLog(engine)), sys.stdout)
    with Session(engine) as session:
        print_calls(session, last_id, sys.stdout)
    return status


if __name__ == "__main__":
    sys.exit(main())
