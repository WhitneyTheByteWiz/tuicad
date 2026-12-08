"""User-facing approval issuance for fab exports.

Run this module as a program after reviewing a design, in the user's own
terminal, and hand the printed token to the agent::

    python -m ai_kicad.fab.approval path/to/project.kicad_pro

The signing secret is read from ``AI_KICAD_APPROVAL_SECRET`` (or from the file
named by ``AI_KICAD_APPROVAL_SECRET_FILE``). It must be provisioned by the
user, not by the agent, so in-process agent code cannot mint an approval.
The exporter in :mod:`ai_kicad.fab.export` deliberately does not import this
module.
"""

from __future__ import annotations

import argparse
import secrets
import time
from dataclasses import replace
from pathlib import Path
from typing import Sequence

from ai_kicad.design.drc import ProjectWithBoardPath
from ai_kicad.fab.token import (
    ApprovalSecretError,
    ApprovalToken,
    design_id,
    load_secret,
    resolve_project_paths,
)

_DEFAULT_TTL = 900  # seconds


def _mint(board: Path, schematic: Path, secret: bytes, expires_at: float) -> ApprovalToken:
    """Sign a token for this design. Only the user-facing issuer calls this."""
    if not secret:
        raise ApprovalSecretError("an approval secret is required to issue a token")
    token = ApprovalToken(
        design_id=design_id(board, schematic),
        schematic=str(schematic.resolve()),
        nonce=secrets.token_hex(16),
        expires_at=expires_at,
        signature="",
    )
    return replace(token, signature=token.sign(secret))


def issue_approval(
    project: str | Path | ProjectWithBoardPath,
    *,
    schematic: str | Path | None = None,
    ttl_seconds: int = _DEFAULT_TTL,
    now: float | None = None,
) -> ApprovalToken:
    """Issue a signed approval for the current on-disk design of ``project``.

    Call this from the user-facing approval flow, not from agent code. The
    optional ``schematic`` override is the exact schematic the user reviewed;
    it is bound into the token so the agent cannot swap it at export time.
    The signing secret is always the user-provisioned one; callers cannot
    supply their own.
    """
    if ttl_seconds <= 0:
        raise ValueError("ttl_seconds must be positive")
    save = getattr(project, "save", None)
    if callable(save):
        save()
    board, sch = resolve_project_paths(project, schematic)
    if not sch.is_file():
        raise FileNotFoundError(f"schematic file {sch} does not exist")

    secret_bytes = load_secret()

    return _mint(
        board,
        sch,
        secret_bytes,
        (time.time() if now is None else now) + ttl_seconds,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m ai_kicad.fab.approval",
        description="Issue a user approval token for one specific KiCad design.",
    )
    parser.add_argument("project", help="path to the .kicad_pro/.kicad_pcb project")
    parser.add_argument(
        "--schematic",
        help="schematic to approve (defaults to the project's schematic)",
    )
    parser.add_argument(
        "--ttl",
        type=int,
        default=_DEFAULT_TTL,
        help=f"approval lifetime in seconds (default: {_DEFAULT_TTL})",
    )
    parser.add_argument(
        "--output",
        help="write the token JSON to this file instead of stdout",
    )
    args = parser.parse_args(argv)

    token = issue_approval(
        args.project,
        schematic=args.schematic,
        ttl_seconds=args.ttl,
    )
    if args.output:
        Path(args.output).write_text(token.to_json() + "\n", encoding="utf-8")
    else:
        print(token.to_json())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
