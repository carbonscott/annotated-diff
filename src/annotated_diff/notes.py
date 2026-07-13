"""``notes.jsonl`` — the append-only event log (SCHEMA.md §4).

This file holds the one irreplaceable datum in the system: what the human said.
It is therefore **append-only**:

    EVERY writer — including Claude Code — appends through a single
    os.open(path, O_WRONLY | O_APPEND | O_CREAT) + os.write + os.fsync.
    NO writer ever produces this file with a read-modify-write or a whole-file Write.

`append_event` is that one primitive (§4.1). `fold` replays the log into note
objects with a derived status ``{open, acted, dismissed}`` (§4.3) — status is
never stored, so it can never disagree with the log.

The only sanctioned rewrite in the whole system is `ad notes compact`, and it is
not in this module's write path.
"""

from __future__ import annotations

import json
import os
import secrets
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

__all__ = [
    "NOTES_FILE",
    "OPS",
    "ACTIONS",
    "ACTORS",
    "STATUSES",
    "Note",
    "RawEvent",
    "Diagnostic",
    "utc_now",
    "new_event_id",
    "new_note_id",
    "notes_path",
    "append_event",
    "make_add",
    "make_delete",
    "make_resolve",
    "add_note",
    "delete_note",
    "resolve_note",
    "read_events",
    "fold",
    "fold_events",
    "fold_with_diagnostics",
]

NOTES_FILE = "notes.jsonl"

OPS = ("add", "delete", "resolve")
ACTIONS = ("acted", "dismissed")
ACTORS = ("reviewer", "agent")
STATUSES = ("open", "acted", "dismissed")

EVENT_VERSION = 1

# A single record must be one write() call: never chunked, never retried (a retry
# after a short write would tear the record). Records are ~200 bytes; prose is
# capped at 2000 chars by the schema, so this ceiling is never reached in practice
# and exists only to make the "one atomic append" property impossible to lose.
MAX_RECORD_BYTES = 512 * 1024


# --------------------------------------------------------------------------- #
# identities and timestamps
# --------------------------------------------------------------------------- #


def utc_now() -> str:
    """RFC 3339 UTC, e.g. ``2026-07-12T09:20:11Z`` (SCHEMA.md §4.2)."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_event_id() -> str:
    """``evt_<unix-ts>_<6 hex>`` — unique per line (SCHEMA.md §4.2)."""
    return f"evt_{int(time.time())}_{secrets.token_hex(3)}"


def new_note_id() -> str:
    """``n-<6 hex>``, e.g. ``n-7f3a91`` — the note's stable identity."""
    return f"n-{secrets.token_hex(3)}"


def notes_path(bundle_dir: Path | str) -> Path:
    return Path(bundle_dir) / NOTES_FILE


# --------------------------------------------------------------------------- #
# the write path — the one rule that protects the reviewer's notes
# --------------------------------------------------------------------------- #


def _encode(event: dict) -> bytes:
    line = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
    # json.dumps escapes every control character, so a record can never contain a
    # raw newline and can never be split across two lines of the log.
    assert "\n" not in line
    return (line + "\n").encode("utf-8")


def _require(event: dict, keys: tuple[str, ...]) -> None:
    missing = [k for k in keys if k not in event or event[k] in (None, "")]
    if missing:
        raise ValueError(f"event is missing required field(s): {', '.join(missing)}")


def validate_event(event: dict) -> None:
    """Structural gate on a single event. Raises ValueError.

    This is deliberately *not* a byte-sink: a malformed event never reaches the
    log, because the log can never be rewritten to remove it.
    """
    if not isinstance(event, dict):
        raise ValueError("event must be a dict")
    _require(event, ("v", "op", "id", "ts", "actor"))
    if event["v"] != EVENT_VERSION:
        raise ValueError(f"unknown event version {event['v']!r} (expected {EVENT_VERSION})")
    op = event["op"]
    if op not in OPS:
        raise ValueError(f"unknown op {op!r} (expected {', '.join(OPS)})")
    if event["actor"] not in ACTORS:
        raise ValueError(f"unknown actor {event['actor']!r} (expected {', '.join(ACTORS)})")
    if op == "add":
        _require(event, ("note_id", "ref", "text"))
    elif op == "delete":
        _require(event, ("note_id",))
    elif op == "resolve":
        _require(event, ("note_id", "action", "text"))
        if event["action"] not in ACTIONS:
            raise ValueError(
                f"action {event['action']!r} is not one of {', '.join(ACTIONS)}"
            )


def append_event(bundle_dir: Path | str, event: dict) -> None:
    """Append one event to ``notes.jsonl``. THE write path (SCHEMA.md §4.1).

    A single ``os.open(O_WRONLY | O_APPEND | O_CREAT)`` + ``os.write`` + ``os.fsync``.
    Never a read-modify-write, never a whole-file rewrite, never two write() calls.
    With ``O_APPEND`` the kernel makes seek-to-end + write one atomic step, so N
    concurrent writers interleave whole records and lose nothing.
    """
    validate_event(event)
    record = _encode(event)
    if len(record) > MAX_RECORD_BYTES:
        raise ValueError(
            f"event is {len(record)} bytes; a single atomic append is capped at "
            f"{MAX_RECORD_BYTES} bytes"
        )

    path = notes_path(bundle_dir)
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        written = os.write(fd, record)
        if written != len(record):
            # A short write cannot be retried: the retry would append the tail as a
            # second, torn record. Fail loudly instead of corrupting the log.
            raise OSError(
                f"short append to {path}: wrote {written} of {len(record)} bytes"
            )
        os.fsync(fd)
    finally:
        os.close(fd)


# --------------------------------------------------------------------------- #
# event builders (the shapes `ad notes {add,delete,resolve}` put on the wire)
# --------------------------------------------------------------------------- #


def make_add(
    ref: str,
    text: str,
    *,
    body_sha: str | None = None,
    author: str | None = None,
    actor: str = "reviewer",
    note_id: str | None = None,
    ts: str | None = None,
) -> dict:
    """An ``add`` event. `body_sha` is stamped by core, never typed by a human."""
    event = {
        "v": EVENT_VERSION,
        "op": "add",
        "id": new_event_id(),
        "ts": ts or utc_now(),
        "actor": actor,
        "note_id": note_id or new_note_id(),
        "ref": ref,
        "body_sha": body_sha,
        "text": text,
    }
    if author:
        event["author"] = author
    return event


def make_delete(note_id: str, *, actor: str = "reviewer", ts: str | None = None) -> dict:
    """A ``delete`` tombstone. The original ``add`` line is never removed."""
    return {
        "v": EVENT_VERSION,
        "op": "delete",
        "id": new_event_id(),
        "ts": ts or utc_now(),
        "actor": actor,
        "note_id": note_id,
    }


def make_resolve(
    note_id: str,
    action: str,
    text: str,
    *,
    actor: str = "agent",
    ts: str | None = None,
) -> dict:
    """A ``resolve`` event: the agent's reply on the return leg."""
    return {
        "v": EVENT_VERSION,
        "op": "resolve",
        "id": new_event_id(),
        "ts": ts or utc_now(),
        "actor": actor,
        "note_id": note_id,
        "action": action,
        "text": text,
    }


def add_note(bundle_dir: Path | str, ref: str, text: str, **kw) -> str:
    """Append an ``add`` and return the new ``note_id``."""
    event = make_add(ref, text, **kw)
    append_event(bundle_dir, event)
    return event["note_id"]


def delete_note(bundle_dir: Path | str, note_id: str, **kw) -> None:
    append_event(bundle_dir, make_delete(note_id, **kw))


def resolve_note(
    bundle_dir: Path | str, note_id: str, action: str, text: str, **kw
) -> None:
    append_event(bundle_dir, make_resolve(note_id, action, text, **kw))


# --------------------------------------------------------------------------- #
# the read path — fold (SCHEMA.md §4.3)
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class RawEvent:
    """One physical line of the log."""

    lineno: int  # 1-indexed, as validate reports it
    raw: str
    event: dict | None  # None when the line is not valid JSON
    error: str | None = None  # the JSON decode message, when event is None
    #: True for a trailing line with no terminating newline — an append IN FLIGHT,
    #: not corruption. See `read_events`.
    partial: bool = False


@dataclass(frozen=True)
class Diagnostic:
    """A fold-time complaint, keyed to the SCHEMA.md §7 code that owns it."""

    code: str  # AD-502 | AD-503 | AD-504 | AD-205
    lineno: int
    note_id: str | None = None
    detail: str | None = None


@dataclass
class Note:
    """A folded note. `status` is DERIVED — it is never stored."""

    id: str
    ref: str
    text: str
    created_at: str
    body_sha: str | None = None
    author: str | None = None
    status: str = "open"  # open | acted | dismissed
    acted_at: str | None = None
    acted_note: str | None = None
    actor: str = "reviewer"
    deleted: bool = field(default=False, repr=False)
    lineno: int = field(default=0, repr=False)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "ref": self.ref,
            "text": self.text,
            "author": self.author,
            "created_at": self.created_at,
            "body_sha": self.body_sha,
            "status": self.status,
            "acted_at": self.acted_at,
            "acted_note": self.acted_note,
        }


def read_events(bundle_dir: Path | str, *, include_partial: bool = False) -> list[RawEvent]:
    """Read the log. Blank lines are skipped; malformed lines are carried (with their
    decode error) so the caller can report AD-204 against a line number rather than
    dying.

    **The trailing-partial-line rule.** A reader (`build_view`, `ad notes list`,
    `ad validate`) runs concurrently with the serve shim's appends. Measured on this
    box: a concurrent reader can observe the *final* record half-materialized — the
    kernel copies a buffered write page by page and publishes `i_size` per page, so a
    record straddling a page boundary is briefly visible as a prefix. It is never
    interleaved, never lost, and never zero-filled; the bytes arrive momentarily.

    A line with no terminating newline is therefore **an append in flight, not
    corruption**, and is dropped (`partial=True` if you ask for it). Reporting it as
    AD-204 would make `ad validate` and `ad build` fail at random, next to a scary and
    false "the log was rewritten" — about a note that is perfectly fine. A malformed
    line ANYWHERE ELSE (i.e. one that *is* newline-terminated) is real corruption and
    is carried through to AD-204.
    """
    path = notes_path(bundle_dir)
    try:
        raw = path.read_bytes()  # one snapshot: no torn view *within* a single read
    except FileNotFoundError:
        return []

    tail = b""
    cut = raw.rfind(b"\n")
    if cut == -1:
        raw, tail = b"", raw
    elif cut != len(raw) - 1:
        raw, tail = raw[: cut + 1], raw[cut + 1 :]

    out: list[RawEvent] = []
    lineno = 0
    for line in raw.decode("utf-8", errors="replace").splitlines():
        lineno += 1
        stripped = line.strip()
        if not stripped:
            continue
        try:
            obj = json.loads(stripped)
        except json.JSONDecodeError as exc:
            out.append(RawEvent(lineno, stripped, None, exc.msg))
            continue
        if not isinstance(obj, dict):
            out.append(RawEvent(lineno, stripped, None, "top-level value is not an object"))
            continue
        out.append(RawEvent(lineno, stripped, obj))

    if tail.strip() and include_partial:
        out.append(
            RawEvent(
                lineno + 1,
                tail.decode("utf-8", errors="replace"),
                None,
                "append in flight (no terminating newline)",
                partial=True,
            )
        )
    return out


def fold_events(events: list[RawEvent]) -> tuple[list[Note], list[Diagnostic]]:
    """Apply add/delete/resolve in FILE ORDER (SCHEMA.md §4.3).

    Line order is the only ordering that counts — `ts` is display metadata and may
    be skewed; never sort by it.
    """
    notes: dict[str, Note] = {}
    created_on: dict[str, int] = {}
    diags: list[Diagnostic] = []

    for ev in events:
        if ev.event is None:
            continue  # AD-204 is reported by schema.validate, not by the fold
        e = ev.event
        op = e.get("op")
        note_id = e.get("note_id")

        if op not in OPS:
            diags.append(Diagnostic("AD-205", ev.lineno, note_id, detail=str(op)))
            continue

        if op == "add":
            if not isinstance(note_id, str) or not note_id:
                diags.append(Diagnostic("AD-205", ev.lineno, None, detail="add without note_id"))
                continue
            if note_id in notes:
                # Keep the FIRST; ignore this line.
                diags.append(
                    Diagnostic("AD-503", ev.lineno, note_id, detail=str(created_on[note_id]))
                )
                continue
            notes[note_id] = Note(
                id=note_id,
                ref=e.get("ref", ""),
                text=e.get("text", ""),
                created_at=e.get("ts", ""),
                body_sha=e.get("body_sha"),
                author=e.get("author"),
                actor=e.get("actor", "reviewer"),
                status="open",
                lineno=ev.lineno,
            )
            created_on[note_id] = ev.lineno

        elif op == "delete":
            note = notes.get(note_id) if isinstance(note_id, str) else None
            if note is None:
                diags.append(Diagnostic("AD-502", ev.lineno, note_id))
                continue
            note.deleted = True  # suppresses; the add line stays on disk forever

        elif op == "resolve":
            note = notes.get(note_id) if isinstance(note_id, str) else None
            if note is None:
                diags.append(Diagnostic("AD-502", ev.lineno, note_id))
                continue
            action = e.get("action")
            if action not in ACTIONS:
                diags.append(Diagnostic("AD-504", ev.lineno, note_id, detail=str(action)))
                continue
            # LAST resolve wins.
            note.status = "acted" if action == "acted" else "dismissed"
            note.acted_at = e.get("ts")
            note.acted_note = e.get("text")

    surviving = [n for n in notes.values() if not n.deleted]
    return surviving, diags


def fold_with_diagnostics(bundle_dir: Path | str) -> tuple[list[Note], list[Diagnostic]]:
    return fold_events(read_events(bundle_dir))


def fold(bundle_dir: Path | str) -> list[Note]:
    """The folded, non-deleted notes, in creation (line) order."""
    return fold_with_diagnostics(bundle_dir)[0]
