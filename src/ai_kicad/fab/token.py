"""Approval-token primitives shared by the issuer and the export gate.

This module intentionally has **no issuance entry point**: a user approval is
minted only by :mod:`ai_kicad.fab.approval`, the user-facing layer. The agent's
export path imports verification primitives from here and never calls the
issuer. A token is an HMAC-signed capability bound to the exact board and
schematic bytes (and schematic path) that were reviewed, so a token fabricated
by in-process agent code is rejected and an edited design cannot be shipped
under a stale approval.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from ai_kicad.design.drc import ProjectWithBoardPath

SECRET_ENV = "AI_KICAD_APPROVAL_SECRET"
SECRET_FILE_ENV = "AI_KICAD_APPROVAL_SECRET_FILE"
_DIGEST_VERSION = b"ai-kicad-approval-v2\0"


class ApprovalRequiredError(PermissionError):
    """Raised when fab export is attempted without a valid user approval."""


class ApprovalSecretError(ApprovalRequiredError):
    """Raised when the user has not provisioned an approval signing secret."""


@dataclass(frozen=True)
class ApprovalToken:
    """A signed approval of one specific saved design.

    ``signature`` is HMAC-SHA256 over the other fields with the secret the user
    provisions outside the agent's tool surface (see :func:`load_secret`).
    Constructing this dataclass directly does not constitute approval.
    """

    design_id: str
    schematic: str
    nonce: str
    expires_at: float
    signature: str

    def payload(self) -> bytes:
        """Canonical bytes covered by the signature."""
        return json.dumps(
            {
                "design_id": self.design_id,
                "expires_at": self.expires_at,
                "nonce": self.nonce,
                "schematic": self.schematic,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")

    def sign(self, secret: bytes) -> str:
        return hmac.new(secret, self.payload(), hashlib.sha256).hexdigest()

    def to_json(self) -> str:
        return json.dumps(
            {
                "design_id": self.design_id,
                "expires_at": self.expires_at,
                "nonce": self.nonce,
                "schematic": self.schematic,
                "signature": self.signature,
            },
            sort_keys=True,
        )

    @classmethod
    def from_json(cls, text: str) -> ApprovalToken:
        """Parse the JSON printed by the user-facing approval CLI."""
        try:
            data: Any = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"invalid approval token JSON: {exc}") from exc
        if not isinstance(data, Mapping):
            raise ValueError("approval token must be a JSON object")
        fields = ("design_id", "schematic", "nonce", "expires_at", "signature")
        if any(field not in data for field in fields):
            raise ValueError("approval token is missing required fields")
        return cls(
            design_id=str(data["design_id"]),
            schematic=str(data["schematic"]),
            nonce=str(data["nonce"]),
            expires_at=float(data["expires_at"]),
            signature=str(data["signature"]),
        )


def load_secret() -> bytes:
    """Load the user's signing secret from the environment or a secret file.

    Neither location is written by the export path. If no secret is configured,
    verification fails closed: an approval cannot be validated, so no export.
    """
    raw = os.environ.get(SECRET_ENV, "").strip()
    if not raw:
        secret_file = os.environ.get(SECRET_FILE_ENV, "").strip()
        if secret_file:
            path = Path(secret_file)
            if not path.is_file():
                raise ApprovalSecretError(
                    f"approval secret file {secret_file} does not exist"
                )
            raw = path.read_text(encoding="utf-8").strip()
    if not raw:
        raise ApprovalSecretError(
            f"no approval secret configured; set {SECRET_ENV} or "
            f"{SECRET_FILE_ENV} in the user-facing environment"
        )
    return raw.encode("utf-8")


def resolve_project_paths(
    project: str | Path | ProjectWithBoardPath,
    schematic: str | Path | None = None,
) -> tuple[Path, Path]:
    """Resolve the board and the schematic that will be used for the BOM.

    Both the issuer and the exporter use this single resolver, so the schematic
    an agent asks to export is always the one the user approved (or the token
    check fails).
    """
    path = Path(project) if isinstance(project, (str, Path)) else Path(project.path)
    if path.suffix in ("", ".kicad_pro"):
        path = path.with_suffix(".kicad_pcb")
    if not path.is_file():
        raise FileNotFoundError(
            f"board file {path} does not exist; save the KiCad project first"
        )
    if schematic is not None:
        sch = Path(schematic)
    else:
        declared = getattr(project, "schematic_path", None)
        sch = Path(declared) if declared else path.with_suffix(".kicad_sch")
    return path, sch


def design_id(board: Path, schematic: Path | None) -> str:
    """Digest the exact files an export would read.

    The schematic's path is covered as well as its bytes: switching to a
    different schematic with identical content still invalidates the approval.
    """
    digest = hashlib.sha256()
    digest.update(_DIGEST_VERSION)
    digest.update(board.read_bytes())
    if schematic is not None:
        digest.update(b"\0schematic-path\0")
        digest.update(str(schematic.resolve()).encode("utf-8"))
        digest.update(b"\0schematic-data\0")
        if schematic.is_file():
            digest.update(schematic.read_bytes())
    return digest.hexdigest()


def verify_approval(
    token: ApprovalToken | None,
    *,
    board: Path,
    schematic: Path,
    secret: bytes | None = None,
    now: float | None = None,
) -> None:
    """Raise :class:`ApprovalRequiredError` unless ``token`` authorizes this export.

    The signature is checked first: untrusted token fields are never trusted for
    any other decision before their HMAC verifies.
    """
    if not isinstance(token, ApprovalToken):
        raise ApprovalRequiredError("fab export requires the user's approval token")
    if secret is None:
        secret = load_secret()
    if not hmac.compare_digest(token.sign(secret), token.signature):
        raise ApprovalRequiredError(
            "approval token signature is invalid; obtain a new approval from the user"
        )
    if now is None:
        now = time.time()
    if now >= token.expires_at:
        raise ApprovalRequiredError(
            "approval token has expired; re-approve before export"
        )
    if Path(token.schematic).resolve() != schematic.resolve():
        raise ApprovalRequiredError(
            "approval was given for a different schematic; re-approve before export"
        )
    if token.design_id != design_id(board, schematic):
        raise ApprovalRequiredError(
            "approval token does not match the current design; re-approve before export"
        )


__all__ = [
    "ApprovalRequiredError",
    "ApprovalSecretError",
    "ApprovalToken",
    "load_secret",
    "resolve_project_paths",
    "verify_approval",
]
