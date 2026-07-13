"""The typed Ref — one anchor string, formatted and parsed in exactly one place.

    ref     := pr_id [ "/" path [ "#" hunk_id ] ]
    pr_id   := repo "-" number        e.g. psdata-23
    repo    := [a-z0-9][a-z0-9._-]*   (lowercase)
    number  := [1-9][0-9]*
    path    := repo-relative POSIX path; no leading "/", no ".." segment, no "#"
    hunk_id := "h" [1-9][0-9]*        e.g. h2

This is the string the UI's ``copyRef`` already puts on the clipboard, byte for byte
(``PR-Review.dc.html:401``/``:465``): ``psdata-23/src/psdata/index.py#h2``.  A ref copied
out of the UI and pasted into a chat is the same identifier the tool uses internally.

SCHEMA.md §5.  ``parse_ref(format_ref(x)) == x`` for every valid ``x``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

__all__ = [
    "Ref",
    "RefError",
    "format_ref",
    "parse_ref",
    "format_note_key",
    "parse_note_key",
    "is_hunk_id",
]

# SCHEMA.md §5.1 grammar.
_REPO_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
_NUMBER_RE = re.compile(r"^[1-9][0-9]*$")
_HUNK_RE = re.compile(r"^h[1-9][0-9]*$")
# SCHEMA.md §3.3 $defs/path: no leading "/", no ".." segment, no "#", no newline.
_PATH_RE = re.compile(r"^(?!/)(?!.*(?:^|/)\.\.(?:/|$))[^#\n]+$")
# The rightmost "-" followed by digits only (SCHEMA.md §5.3 step 4).
_PR_ID_RE = re.compile(r"^(?P<repo>[a-z0-9][a-z0-9._-]*)-(?P<number>[1-9][0-9]*)$")


class RefError(ValueError):
    """A ref that does not parse. ``str(exc)`` is the verbatim AD-201 line."""

    code = "AD-201"

    def __init__(self, raw: str) -> None:
        self.raw = raw
        super().__init__(
            f"ERROR AD-201: '{raw}' is not a valid ref (expected <pr>/<path>[#hN])"
        )


@dataclass(frozen=True, slots=True)
class Ref:
    """A parsed anchor. Three levels: PR, file, hunk."""

    pr_id: str
    repo: str
    number: int
    path: str | None = None
    hunk_id: str | None = None

    @property
    def level(self) -> str:
        if self.hunk_id is not None:
            return "hunk"
        if self.path is not None:
            return "file"
        return "pr"

    def __str__(self) -> str:
        return format_ref(self.pr_id, self.path, self.hunk_id)


def is_hunk_id(s: str) -> bool:
    return bool(_HUNK_RE.match(s))


def _valid_pr_id(pr_id: str) -> re.Match[str] | None:
    return _PR_ID_RE.match(pr_id)


def format_ref(pr_id: str, path: str | None = None, hunk_id: str | None = None) -> str:
    """Build a ref string. The ONLY place a ref is ever built.

    Exact inverse of :func:`parse_ref`.
    """
    if not isinstance(pr_id, str) or not _valid_pr_id(pr_id):
        raise RefError(str(pr_id))
    if hunk_id is not None and path is None:
        # SCHEMA.md §5.3 step 5: a hunk id without a path is meaningless.
        raise RefError(f"{pr_id}#{hunk_id}")
    out = pr_id
    if path is not None:
        if not _PATH_RE.match(path):
            raise RefError(f"{pr_id}/{path}")
        out = f"{out}/{path}"
    if hunk_id is not None:
        if not _HUNK_RE.match(hunk_id):
            raise RefError(f"{out}#{hunk_id}")
        out = f"{out}#{hunk_id}"
    return out


def parse_ref(s: str) -> Ref:
    """Parse a ref string. Raises :class:`RefError` (AD-201) on anything invalid."""
    if not isinstance(s, str) or not s:
        raise RefError(str(s))

    # Step 1: structural rejects.
    if "\n" in s or s.startswith("/"):
        raise RefError(s)

    # Step 2: split off the hunk at the LAST "#". Paths may not contain "#"
    # (rejected at ingest, AD-101), so the last "#" is unambiguous.
    hunk_id: str | None = None
    locator = s
    if "#" in s:
        locator, _, hunk_id = s.rpartition("#")
        if not _HUNK_RE.match(hunk_id):
            raise RefError(s)

    # Step 3: split the locator at the FIRST "/".
    if "/" in locator:
        pr_id, _, path = locator.partition("/")
        if not path:  # "psdata-23/" — an empty path is not a path.
            raise RefError(s)
    else:
        pr_id, path = locator, None

    # Step 5: a hunk id without a path is invalid.
    if hunk_id is not None and path is None:
        raise RefError(s)

    # Step 4: split pr_id at the rightmost "-" followed by digits only.
    m = _valid_pr_id(pr_id)
    if not m:
        raise RefError(s)

    if path is not None and not _PATH_RE.match(path):
        raise RefError(s)

    return Ref(
        pr_id=pr_id,
        repo=m.group("repo"),
        number=int(m.group("number")),
        path=path,
        hunk_id=hunk_id,
    )


# --- Note keys -------------------------------------------------------------
# UI-SPEC R21 / PR-Review.dc.html:377-381 — the durable identity of a reviewer note.
#     pr|<prId>
#     file|<prId>|<path>
#     hunk|<prId>|<path>|<hunkId>
# Kept here (rather than in view.py) so refs and note keys cannot drift apart.


def format_note_key(pr_id: str, path: str | None = None, hunk_id: str | None = None) -> str:
    """The note key for a ref. Validated through the same grammar as :func:`format_ref`."""
    format_ref(pr_id, path, hunk_id)  # validate, and reject hunk-without-path
    if hunk_id is not None:
        return f"hunk|{pr_id}|{path}|{hunk_id}"
    if path is not None:
        return f"file|{pr_id}|{path}"
    return f"pr|{pr_id}"


def parse_note_key(key: str) -> Ref:
    """Inverse of :func:`format_note_key`, via the Ref grammar."""
    if not isinstance(key, str):
        raise RefError(str(key))
    parts = key.split("|")
    match parts:
        case ["pr", pr_id]:
            return parse_ref(pr_id)
        case ["file", pr_id, path]:
            return parse_ref(format_ref(pr_id, path))
        case ["hunk", pr_id, path, hunk_id]:
            return parse_ref(format_ref(pr_id, path, hunk_id))
        case _:
            raise RefError(key)
