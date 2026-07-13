"""notes.jsonl — the append-only event log (SCHEMA.md §4).

The concurrency test is the one that matters: the debate measured 8 writers x 2400
appends with 0 lost and 0 torn, while the SQLite rivals *dropped the reviewer's note*
(`database is locked`) in the same scenario. That measurement is reproduced here, and
it is the whole justification for having no database.
"""

from __future__ import annotations

import json
import multiprocessing as mp
import os
import threading
from pathlib import Path

import pytest

from annotated_diff import notes
from annotated_diff.notes import (
    append_event,
    fold,
    fold_with_diagnostics,
    make_add,
    make_delete,
    make_resolve,
    notes_path,
)

try:  # pytest's default (rootdir-prepend) import mode puts tests/ on sys.path
    from _bundle import build_bundle
except ImportError:  # ... unless tests/ has become a package
    from tests._bundle import build_bundle


@pytest.fixture
def bundle(tmp_path: Path) -> Path:
    return build_bundle(tmp_path)


REF_H2 = "psdata-23/src/psdata/index.py#h2"
REF_FILE = "psdata-23/tests/test_perf01_coalesced_reads.py"


# --------------------------------------------------------------------------- #
# the write path
# --------------------------------------------------------------------------- #


def test_append_event_writes_one_json_line_terminated_by_newline(bundle: Path) -> None:
    append_event(bundle, make_add(REF_H2, "What happens if the merged span exceeds max_bytes?"))
    raw = notes_path(bundle).read_bytes()
    assert raw.endswith(b"\n")
    assert raw.count(b"\n") == 1
    assert json.loads(raw.decode())["op"] == "add"


def test_append_never_rewrites_what_is_already_on_disk(bundle: Path) -> None:
    """The bytes already in the log are never touched: an append is a pure suffix.

    This is the property Claude Code's `Write` tool (a truncate-and-rewrite) would
    destroy, taking the reviewer's note with it."""
    for i in range(3):
        append_event(bundle, make_add(REF_H2, f"note {i}"))
    before = notes_path(bundle).read_bytes()
    ino_before = os.stat(notes_path(bundle)).st_ino

    append_event(bundle, make_add(REF_H2, "note 3"))

    after = notes_path(bundle).read_bytes()
    assert after.startswith(before), "an append must be a pure suffix — no byte may move"
    assert len(after) > len(before)
    assert os.stat(notes_path(bundle)).st_ino == ino_before, "the file was replaced, not appended"


def test_append_event_uses_o_append_and_fsyncs(bundle: Path, monkeypatch) -> None:
    """One os.open(O_APPEND|O_CREAT|O_WRONLY), one os.write, one os.fsync. The rule
    is mechanical, so the test is too."""
    seen: dict = {}
    real_open, real_write, real_fsync = os.open, os.write, os.fsync

    def spy_open(path, flags, *a, **kw):
        seen["flags"] = flags
        seen.setdefault("opens", 0)
        seen["opens"] += 1
        return real_open(path, flags, *a, **kw)

    def spy_write(fd, data):
        seen.setdefault("writes", 0)
        seen["writes"] += 1
        return real_write(fd, data)

    def spy_fsync(fd):
        seen.setdefault("fsyncs", 0)
        seen["fsyncs"] += 1
        return real_fsync(fd)

    monkeypatch.setattr(os, "open", spy_open)
    monkeypatch.setattr(os, "write", spy_write)
    monkeypatch.setattr(os, "fsync", spy_fsync)

    append_event(bundle, make_add(REF_H2, "one atomic append"))

    assert seen["opens"] == 1
    assert seen["writes"] == 1, "a record must reach the log in a SINGLE write() call"
    assert seen["fsyncs"] == 1
    assert seen["flags"] & os.O_APPEND
    assert seen["flags"] & os.O_CREAT
    assert seen["flags"] & os.O_WRONLY or seen["flags"] & os.O_RDWR
    # and never a read: a read-modify-write is the lost update with extra steps
    assert not seen["flags"] & os.O_TRUNC


def test_prose_with_quotes_backticks_dollars_and_newlines_survives(bundle: Path) -> None:
    """The prose never crosses a shell, so `$`, backticks and newlines are just bytes.
    (PR #23's own body contains `_COALESCE_MAX_GAP = 64 KiB`.)"""
    nasty = 'He said "`$(rm -rf /)`"\nand then:\n\t- a tab\n- 单元测试 ✎\n'
    append_event(bundle, make_add(REF_H2, nasty))
    assert notes_path(bundle).read_text(encoding="utf-8").count("\n") == 1  # one record, one line
    assert fold(bundle)[0].text == nasty


def test_malformed_events_are_rejected_before_they_reach_the_log(bundle: Path) -> None:
    for bad in (
        {"v": 1, "op": "add", "id": "e1", "ts": "t", "actor": "reviewer"},  # no note_id/ref/text
        {"v": 1, "op": "nope", "id": "e1", "ts": "t", "actor": "reviewer", "note_id": "n-1"},
        {"v": 2, "op": "add", "id": "e1", "ts": "t", "actor": "reviewer", "note_id": "n-1",
         "ref": REF_H2, "text": "x"},
        make_resolve("n-1", "answered", "x"),  # `answered` is not a status (SCHEMA.md §8.5)
    ):
        with pytest.raises(ValueError):
            append_event(bundle, bad)
    assert not notes_path(bundle).exists(), "a rejected event must leave no trace"


# --------------------------------------------------------------------------- #
# the fold (SCHEMA.md §4.3)
# --------------------------------------------------------------------------- #


def test_fold_yields_open_acted_dismissed(bundle: Path) -> None:
    a = notes.add_note(bundle, REF_H2, "open question")
    b = notes.add_note(bundle, REF_FILE, "is any of this redundant?")
    c = notes.add_note(bundle, "psdata-23", "PR-level thought")
    notes.resolve_note(bundle, a, "acted", "Added a guard; the span is capped at max_bytes.")
    notes.resolve_note(bundle, b, "dismissed", "No overlap — different code path.")

    folded = {n.id: n for n in fold(bundle)}
    assert folded[a].status == "acted"
    assert folded[a].acted_note.startswith("Added a guard")
    assert folded[b].status == "dismissed"
    assert folded[c].status == "open"
    assert set(n.status for n in fold(bundle)) <= set(notes.STATUSES)


def test_last_resolve_wins(bundle: Path) -> None:
    a = notes.add_note(bundle, REF_H2, "q")
    notes.resolve_note(bundle, a, "dismissed", "first")
    notes.resolve_note(bundle, a, "acted", "second")
    n = fold(bundle)[0]
    assert n.status == "acted"
    assert n.acted_note == "second"


def test_delete_suppresses_but_does_not_erase(bundle: Path) -> None:
    a = notes.add_note(bundle, REF_H2, "the reviewer's irreplaceable words")
    notes.delete_note(bundle, a)

    assert fold(bundle) == []
    # The tombstone suppresses; the add line stays on disk forever and the note is
    # recoverable by reading the log.
    raw = notes_path(bundle).read_text(encoding="utf-8")
    assert "the reviewer's irreplaceable words" in raw
    assert raw.strip().count("\n") == 1  # add + delete, two lines


def test_fold_reads_in_line_order_not_timestamp_order(bundle: Path) -> None:
    """`ts` is display metadata and may be skewed; line order is the only ordering
    that counts (SCHEMA.md §4.3)."""
    a = notes.add_note(bundle, REF_H2, "q", ts="2026-07-12T10:00:00Z")
    notes.resolve_note(bundle, a, "acted", "first, but stamped LATER", ts="2026-07-12T23:00:00Z")
    notes.resolve_note(bundle, a, "dismissed", "second, but stamped EARLIER", ts="2026-07-12T09:00:00Z")
    n = fold(bundle)[0]
    assert n.status == "dismissed"
    assert n.acted_note == "second, but stamped EARLIER"


def test_duplicate_add_keeps_the_first_and_reports_ad_503(bundle: Path) -> None:
    append_event(bundle, make_add(REF_H2, "first", note_id="n-aaaaaa"))
    append_event(bundle, make_add(REF_H2, "second", note_id="n-aaaaaa"))
    folded, diags = fold_with_diagnostics(bundle)
    assert [n.text for n in folded] == ["first"]
    assert [(d.code, d.lineno) for d in diags] == [("AD-503", 2)]


def test_dangling_event_is_skipped_and_reported_ad_502(bundle: Path) -> None:
    append_event(bundle, make_resolve("n-ghost", "acted", "resolving a note nobody wrote"))
    append_event(bundle, make_delete("n-ghost2"))
    folded, diags = fold_with_diagnostics(bundle)
    assert folded == []
    assert [d.code for d in diags] == ["AD-502", "AD-502"]


def test_fold_of_an_absent_log_is_empty(bundle: Path) -> None:
    assert fold(bundle) == []
    assert not notes_path(bundle).exists()


def test_note_to_dict_carries_the_derived_status_and_never_a_stored_one(bundle: Path) -> None:
    a = notes.add_note(bundle, REF_H2, "q", body_sha="sha256:ade8e6b6f28dfc47", author="cwang")
    d = fold(bundle)[0].to_dict()
    assert d["status"] == "open"
    assert d["body_sha"] == "sha256:ade8e6b6f28dfc47"
    assert d["author"] == "cwang"
    assert d["id"] == a
    # status is derived: it appears in no event on disk
    raw = notes_path(bundle).read_text(encoding="utf-8")
    assert "status" not in json.loads(raw)


# --------------------------------------------------------------------------- #
# concurrency — the measurement the architecture rests on
# --------------------------------------------------------------------------- #


def _hammer(bundle_str: str, writer: int, count: int) -> None:
    d = Path(bundle_str)
    for i in range(count):
        append_event(
            d,
            make_add(
                REF_H2,
                f"writer {writer} note {i} — prose with a comma, a \"quote\", a `backtick` and $HOME",
                note_id=f"n-{writer:02d}{i:04d}",
            ),
        )


N_WRITERS = 8
PER_WRITER = 300


def test_2400_concurrent_appends_lose_nothing_and_tear_nothing(tmp_path: Path) -> None:
    """8 processes x 300 appends = 2400 records. The debate measured 0 lost, 0 torn;
    SQLite's WAL + BEGIN IMMEDIATE + busy_timeout path DROPPED the reviewer's note
    under exactly this contention. Reproduced here."""
    bundle = build_bundle(tmp_path)
    ctx = mp.get_context("fork")
    procs = [
        ctx.Process(target=_hammer, args=(str(bundle), w, PER_WRITER)) for w in range(N_WRITERS)
    ]
    for p in procs:
        p.start()
    for p in procs:
        p.join(120)
    assert all(p.exitcode == 0 for p in procs), [p.exitcode for p in procs]

    lines = notes_path(bundle).read_text(encoding="utf-8").splitlines()
    assert len(lines) == N_WRITERS * PER_WRITER == 2400, "an append was LOST"

    events = []
    for i, line in enumerate(lines, start=1):
        try:
            events.append(json.loads(line))  # a torn record cannot parse
        except json.JSONDecodeError as exc:
            pytest.fail(f"line {i} is TORN: {exc.msg}\n{line[:160]!r}")

    ids = {e["note_id"] for e in events}
    assert len(ids) == 2400, "a record was interleaved into another"
    assert ids == {f"n-{w:02d}{i:04d}" for w in range(N_WRITERS) for i in range(PER_WRITER)}

    # and the fold survives it
    assert len(fold(bundle)) == 2400


def test_concurrent_threads_also_lose_nothing(tmp_path: Path) -> None:
    bundle = build_bundle(tmp_path)
    threads = [
        threading.Thread(target=_hammer, args=(str(bundle), w, 50)) for w in range(N_WRITERS)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    lines = notes_path(bundle).read_text(encoding="utf-8").splitlines()
    assert len(lines) == N_WRITERS * 50
    assert all(json.loads(line)["v"] == 1 for line in lines)


def test_a_concurrent_reader_never_sees_a_broken_note(tmp_path: Path) -> None:
    """`build_view`, `ad notes list` and `ad validate` all read this log WHILE the serve
    shim is appending to it.

    Measured here: a reader can observe the *final* record half-materialized (the kernel
    publishes `i_size` page by page, so a record straddling a page boundary is briefly
    visible as a prefix with no terminating newline). It is never interleaved, never
    lost, never zero-filled. `read_events` therefore drops an unterminated trailing line
    as an append IN FLIGHT — if it reported that as corruption, `ad validate` would fail
    at random with "the log was rewritten" about a note that is perfectly fine."""
    bundle = build_bundle(tmp_path)
    ctx = mp.get_context("fork")
    procs = [ctx.Process(target=_hammer, args=(str(bundle), w, 100)) for w in range(4)]
    for p in procs:
        p.start()

    corrupt = 0  # a malformed line that IS newline-terminated -> real corruption
    in_flight = 0  # an unterminated trailing line -> an append in flight
    reads = 0
    while any(p.is_alive() for p in procs):
        for ev in notes.read_events(bundle, include_partial=True):
            reads += 1
            if ev.event is None:
                if ev.partial:
                    in_flight += 1
                else:
                    corrupt += 1
        # every note the reader CAN see is whole and folds cleanly
        for n in fold(bundle):
            assert n.text.startswith("writer ")
    for p in procs:
        p.join(60)

    assert corrupt == 0, f"{corrupt} torn records out of {reads} reads"
    assert len(fold(bundle)) == 400, "an append was lost"
    assert notes_path(bundle).read_bytes().endswith(b"\n")
    print(f"\n  {reads} concurrent reads · 0 torn records · {in_flight} in-flight tails skipped")


def test_an_in_flight_tail_is_not_reported_as_corruption(bundle: Path) -> None:
    """The synthetic version of the above, pinned down so it cannot regress."""
    append_event(bundle, make_add(REF_H2, "durable"))
    with notes_path(bundle).open("ab") as fh:  # a record caught mid-write
        fh.write(b'{"v":1,"op":"add","id":"evt_x","ts":"t","actor":"reviewer","note_id":"n-x","ref')

    events = notes.read_events(bundle)
    assert len(events) == 1 and events[0].event["text"] == "durable"

    with_partial = notes.read_events(bundle, include_partial=True)
    assert with_partial[-1].partial and with_partial[-1].event is None

    assert [n.text for n in fold(bundle)] == ["durable"]


def test_a_malformed_line_in_the_middle_is_still_corruption(bundle: Path) -> None:
    """The trailing-tail rule must not become a licence to swallow a rewritten log."""
    append_event(bundle, make_add(REF_H2, "one"))
    with notes_path(bundle).open("ab") as fh:
        fh.write(b"{ this is not json\n")
    append_event(bundle, make_add(REF_H2, "three"))

    events = notes.read_events(bundle)
    assert [e.lineno for e in events if e.event is None] == [2]  # -> AD-204
    assert [n.text for n in fold(bundle)] == ["one", "three"]
