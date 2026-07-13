"""Unified-diff parser — files, hunks, typed lines.

The ONLY diff parser in the system. Clients contain no ``@@`` parsing, no sign-sniffing
and no line arithmetic (DESIGN.md decision (c)).

The load-bearing rule in this module (SCHEMA.md §6.2, measured):

    body_sha hashes the hunk BODY plus the o/n start lines. It NEVER hashes the @@ header.

`gh pr diff 23` and the portfolio's `pr.diff` for PR #23 are both 627 lines and differ on
exactly 5 lines — all of them `@@` headers, all of them only in git's trailing `xfuncname`
context label. Hashing header+body would falsely mark 5 of 9 hunks STALE merely by switching
ingest adapter. Hashing body + o/n gives 0 of 9 false positives. The header is carried for
display and is never hashed. `tests/test_body_sha_cross_source.py` is the anti-regression.
"""

from __future__ import annotations

import hashlib
import posixpath
import re
from dataclasses import dataclass, field

__all__ = [
    "Line",
    "Hunk",
    "FileDiff",
    "parse_diff",
    "body_sha",
    "canonical_body_lines",
    "compute_stats",
    "compute_shape",
    "skeleton_sha",
    "STATUSES",
    "SHAPE_KEYS",
]

# SCHEMA.md §2.1 files[].status enum. Note: "removed", not "deleted".
STATUSES = ("added", "modified", "removed", "renamed")

# SCHEMA.md §2.4 — order is fixed and load-bearing (largest-remainder tie-break).
SHAPE_KEYS = ("src", "tests", "docs", "bench")

_HUNK_HEADER_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_DEV_NULL = "/dev/null"


# --------------------------------------------------------------------------
# Model
# --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Line:
    """One typed line of a hunk body.

    ``kind`` is one of:
      ``ctx``       context line, present on both sides
      ``add``       an addition          (newN set, oldN None)
      ``del``       a deletion           (oldN set, newN None)
      ``nonewline`` the ``\\ No newline at end of file`` marker

    The ``nonewline`` marker is NOT a line of code: it carries no line number, it advances
    no counter, and it is never emitted as a diff row. It is a *property of the line before
    it*, which is why that line carries ``no_newline=True``. Treating the marker as a
    context line (as the source component's ``parseHunk`` would) advances both counters and
    corrupts every line number after it.
    """

    kind: str
    oldN: int | None
    newN: int | None
    text: str
    no_newline: bool = False


@dataclass(slots=True)
class Hunk:
    """One ``@@`` hunk. ``id`` is ``h1..hN``, per-file, in diff order."""

    id: str
    header: str  # the @@ line VERBATIM, incl. its xfuncname label. Display only. NOT hashed.
    o: int  # old start line
    o_lines: int  # old line count
    n: int  # new start line
    n_lines: int  # new line count
    body: str  # raw body text, lines joined with "\n", no trailing newline
    lines: list[Line]
    additions: int
    deletions: int
    body_sha: str  # "sha256:<16 hex>" over body + o/n only
    body_offset: int  # byte span of the body inside the diff text ...
    body_len: int  # ... so build_view can slice it out without re-parsing

    @property
    def raw_body_lines(self) -> list[str]:
        """The body's lines, prefix chars intact, exactly as they appeared."""
        return self.body.split("\n") if self.body else []


@dataclass(slots=True)
class FileDiff:
    path: str  # new-side path (old-side path when the file was removed)
    old_path: str | None  # non-null only when status == "renamed"
    status: str  # added | modified | removed | renamed
    additions: int
    deletions: int
    hunks: list[Hunk] = field(default_factory=list)
    binary: bool = False
    old_mode: str | None = None
    new_mode: str | None = None

    @property
    def mode_changed(self) -> bool:
        return (
            self.old_mode is not None
            and self.new_mode is not None
            and self.old_mode != self.new_mode
        )

    @property
    def churn(self) -> int:
        return self.additions + self.deletions

    @property
    def no_hunks(self) -> bool:
        return not self.hunks


# --------------------------------------------------------------------------
# Hashing — SCHEMA.md §6.1 / §6.4
# --------------------------------------------------------------------------


def canonical_body_lines(raw_lines: list[str]) -> list[str]:
    """Canonicalize a hunk body for hashing (SCHEMA.md §6.4).

    - Keep each line's leading prefix char verbatim (" ", "+", "-", "\\").
    - A bare empty line in a diff body is an empty CONTEXT line: some renderers emit "" where
      others emit " ". Normalize "" -> " " so the two hash the same.
    - Then strip trailing blank lines.

    "Blank" here means the EMPTY STRING, not "whitespace-only" — and that distinction is
    load-bearing, not pedantry. Hunks h1/h2/h5 of ``tests/test_batch_us009.py`` END on a
    genuine blank context line (`" "`); stripping whitespace-only trailing lines changes
    their preimage and breaks 3 of the 9 measured body_sha values in SCHEMA.md §2.2.
    Because the normalization above runs first, the strip is inert in practice — it is kept
    to honor the spec's wording and to absorb any renderer that emits a truly empty
    trailing line.

    Do NOT strip or normalize anything else — not whitespace, not tabs, not CRLF.
    A whitespace-only change IS a change.
    """
    lines = [" " if ln == "" else ln for ln in raw_lines]
    while lines and lines[-1] == "":
        lines.pop()
    return lines


def body_sha(o: int, n: int, raw_lines: list[str]) -> str:
    """``sha256:<16 hex>`` over the hunk body + the o/n start lines. NEVER the @@ header."""
    body = "\n".join(canonical_body_lines(raw_lines))
    payload = f"{o}\n{n}\n{body}\n"
    return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def skeleton_sha(files: list[FileDiff]) -> str:
    """Digest of the canonical skeleton — the staleness anchor (SCHEMA.md §2.3).

    Covers identity only (path, hunk id, ranges, body hash) — not titles, stats or headers —
    so it changes exactly when an anchor's meaning changes.
    """
    import json

    canon = json.dumps(
        [
            {
                "path": f.path,
                "hunks": [
                    {"id": h.id, "o": h.o, "n": h.n, "body_sha": h.body_sha} for h in f.hunks
                ],
            }
            for f in files
        ],
        sort_keys=True,
        separators=(",", ":"),
    )
    return "sha256:" + hashlib.sha256(canon.encode("utf-8")).hexdigest()[:16]


# --------------------------------------------------------------------------
# Line splitting with byte offsets
# --------------------------------------------------------------------------


def _split_lines(text: str) -> tuple[list[str], list[int], bool]:
    """Split on "\\n" ONLY, and return each line's byte offset in the utf-8 encoding.

    ``str.splitlines()`` is unusable here: it also splits on \\x0b, \\x0c, \\x1c-\\x1e, \\x85,
    \\u2028 and \\u2029. A source file containing a form feed (common in older C and Lisp)
    would be silently torn into extra "lines" and every subsequent line number would shift.
    """
    lines = text.split("\n")
    ends_with_newline = bool(lines) and lines[-1] == ""
    if ends_with_newline:
        lines.pop()  # the final "\n" is a terminator, not an empty last line

    offsets: list[int] = []
    pos = 0
    for ln in lines:
        offsets.append(pos)
        pos += len(ln.encode("utf-8")) + 1  # +1 for the "\n"
    return lines, offsets, ends_with_newline


# --------------------------------------------------------------------------
# git header path parsing
# --------------------------------------------------------------------------


def _unquote(s: str) -> str:
    """Undo git's C-style quoting of a path (``"a/f\\303\\251.py"``)."""
    if not (len(s) >= 2 and s.startswith('"') and s.endswith('"')):
        return s
    inner = s[1:-1]
    out = bytearray()
    i = 0
    while i < len(inner):
        c = inner[i]
        if c == "\\" and i + 1 < len(inner):
            nxt = inner[i + 1]
            simple = {"n": 10, "t": 9, "r": 13, '"': 34, "\\": 92, "b": 8, "f": 12, "a": 7, "v": 11}
            if nxt in simple:
                out.append(simple[nxt])
                i += 2
                continue
            if nxt.isdigit() and i + 3 < len(inner):  # \NNN octal
                try:
                    out.append(int(inner[i + 1 : i + 4], 8))
                    i += 4
                    continue
                except ValueError:
                    pass
            out.append(ord(nxt))
            i += 2
            continue
        out.extend(c.encode("utf-8"))
        i += 1
    return out.decode("utf-8", "replace")


def _strip_ab(p: str) -> str:
    """Drop git's ``a/`` / ``b/`` prefix."""
    p = _unquote(p)
    if p == _DEV_NULL:
        return p
    if len(p) > 2 and p[0] in "ab" and p[1] == "/":
        return p[2:]
    return p


def _split_diff_git(rest: str) -> tuple[str | None, str | None]:
    """Pull the two paths out of a ``diff --git <a> <b>`` line.

    The unquoted form is genuinely ambiguous when a path contains a space, which is why the
    ``---``/``+++`` and ``rename from``/``rename to`` lines take precedence everywhere they
    exist. This is only load-bearing for binary files and pure mode changes, which have
    neither.
    """
    if rest.startswith('"'):
        # Quoted: find the closing quote, honoring backslash escapes.
        i = 1
        while i < len(rest):
            if rest[i] == "\\":
                i += 2
                continue
            if rest[i] == '"':
                break
            i += 1
        a = rest[: i + 1]
        b = rest[i + 1 :].strip()
        return _strip_ab(a), _strip_ab(b) if b else None

    # The overwhelmingly common case: "a/<P> b/<P>" with the SAME P on both sides.
    # If the whole thing splits down the middle on a space, we have it exactly.
    if len(rest) % 2 == 1:
        mid = len(rest) // 2
        if rest[mid] == " ":
            a, b = rest[:mid], rest[mid + 1 :]
            if a.startswith("a/") and b.startswith("b/") and a[2:] == b[2:]:
                return a[2:], b[2:]

    # Otherwise take the first " b/" that leaves a well-formed "a/..." on the left.
    for m in re.finditer(r" b/", rest):
        a = rest[: m.start()]
        if a.startswith("a/"):
            return a[2:], rest[m.start() + 3 :]
    return None, None


# --------------------------------------------------------------------------
# The parser
# --------------------------------------------------------------------------


class _FileBuilder:
    __slots__ = (
        "a_path", "b_path", "minus", "plus", "rename_from", "rename_to",
        "is_new", "is_deleted", "is_rename", "is_copy", "binary",
        "old_mode", "new_mode", "hunks",
    )

    def __init__(self) -> None:
        self.a_path: str | None = None
        self.b_path: str | None = None
        self.minus: str | None = None
        self.plus: str | None = None
        self.rename_from: str | None = None
        self.rename_to: str | None = None
        self.is_new = False
        self.is_deleted = False
        self.is_rename = False
        self.is_copy = False
        self.binary = False
        self.old_mode: str | None = None
        self.new_mode: str | None = None
        self.hunks: list[Hunk] = []

    def finish(self) -> FileDiff | None:
        # --- path resolution, most-reliable source first -----------------
        new_side = self.rename_to or (self.plus if self.plus != _DEV_NULL else None) or self.b_path
        old_side = self.rename_from or (self.minus if self.minus != _DEV_NULL else None) or self.a_path

        if self.plus == _DEV_NULL or self.is_deleted:
            path = old_side
        else:
            path = new_side or old_side
        if path is None or path == _DEV_NULL:
            return None

        # --- status ------------------------------------------------------
        if self.is_deleted or self.plus == _DEV_NULL:
            status = "removed"
        elif self.is_new or self.minus == _DEV_NULL:
            status = "added"
        elif self.is_rename:
            status = "renamed"
        elif self.is_copy:
            status = "added"  # a copy creates a new file; keep the source in old_path
        else:
            status = "modified"

        old_path = None
        if status in ("renamed",) or self.is_copy:
            if old_side and old_side != path:
                old_path = old_side

        return FileDiff(
            path=path,
            old_path=old_path,
            status=status,
            additions=sum(h.additions for h in self.hunks),
            deletions=sum(h.deletions for h in self.hunks),
            hunks=self.hunks,
            binary=self.binary,
            old_mode=self.old_mode,
            new_mode=self.new_mode,
        )


def parse_diff(text: str) -> list[FileDiff]:
    """Parse a unified diff into files, hunks and typed lines.

    Handles added / deleted / renamed / copied files, mode changes and binary files
    (which have no hunks and must not crash).
    """
    if not text:
        return []

    lines, offsets, ends_nl = _split_lines(text)
    n_lines_total = len(lines)

    def byte_end(i: int) -> int:
        """Byte offset just past line ``i``, including its "\\n" if it has one."""
        end = offsets[i] + len(lines[i].encode("utf-8"))
        if i < n_lines_total - 1 or ends_nl:
            end += 1
        return end

    files: list[FileDiff] = []
    cur: _FileBuilder | None = None

    def close() -> None:
        nonlocal cur
        if cur is not None:
            fd = cur.finish()
            if fd is not None:
                files.append(fd)
            cur = None

    i = 0
    while i < n_lines_total:
        line = lines[i]

        if line.startswith("diff --git "):
            close()
            cur = _FileBuilder()
            cur.a_path, cur.b_path = _split_diff_git(line[len("diff --git ") :])
            i += 1
            continue

        # A bare "--- a/x" / "+++ b/x" pair with no "diff --git" (e.g. `diff -u` output).
        if cur is None and line.startswith("--- "):
            cur = _FileBuilder()

        if cur is None:
            i += 1
            continue

        if line.startswith("--- "):
            cur.minus = _strip_ab(line[4:].split("\t", 1)[0])
        elif line.startswith("+++ "):
            cur.plus = _strip_ab(line[4:].split("\t", 1)[0])
        elif line.startswith("new file mode "):
            cur.is_new = True
            cur.new_mode = line[len("new file mode ") :].strip()
        elif line.startswith("deleted file mode "):
            cur.is_deleted = True
            cur.old_mode = line[len("deleted file mode ") :].strip()
        elif line.startswith("old mode "):
            cur.old_mode = line[len("old mode ") :].strip()
        elif line.startswith("new mode "):
            cur.new_mode = line[len("new mode ") :].strip()
        elif line.startswith("rename from "):
            cur.is_rename = True
            cur.rename_from = _unquote(line[len("rename from ") :])
        elif line.startswith("rename to "):
            cur.is_rename = True
            cur.rename_to = _unquote(line[len("rename to ") :])
        elif line.startswith("copy from "):
            cur.is_copy = True
            cur.rename_from = _unquote(line[len("copy from ") :])
        elif line.startswith("copy to "):
            cur.is_copy = True
            cur.rename_to = _unquote(line[len("copy to ") :])
        elif line.startswith("Binary files ") or line.startswith("GIT binary patch"):
            cur.binary = True
        elif line.startswith("@@"):
            m = _HUNK_HEADER_RE.match(line)
            if m is None:  # not a hunk header after all — ignore it
                i += 1
                continue
            i = _consume_hunk(cur, lines, offsets, byte_end, i, m)
            continue

        i += 1

    close()
    return files


def _consume_hunk(
    cur: _FileBuilder,
    lines: list[str],
    offsets: list[int],
    byte_end,
    i: int,
    m: re.Match[str],
) -> int:
    """Consume one hunk starting at the ``@@`` line ``i``. Returns the next index.

    The body is bounded by the COUNTS declared in the @@ header, not by sniffing for the next
    marker. That is what makes a body line like ``--- foo`` (a deletion of ``-- foo``) or
    ``+++ bar`` parse as content instead of being mistaken for a file header.
    """
    header = lines[i]
    o = int(m.group(1))
    o_lines = int(m.group(2)) if m.group(2) is not None else 1
    n = int(m.group(3))
    n_lines = int(m.group(4)) if m.group(4) is not None else 1

    old_left, new_left = o_lines, n_lines
    body_start = i + 1
    j = body_start
    raw: list[str] = []
    typed: list[Line] = []
    old_no, new_no = o, n
    additions = deletions = 0

    while j < len(lines) and (old_left > 0 or new_left > 0):
        ln = lines[j]
        c = ln[:1]

        if c == "+":
            typed.append(Line("add", None, new_no, ln[1:]))
            new_no += 1
            new_left -= 1
            additions += 1
        elif c == "-":
            typed.append(Line("del", old_no, None, ln[1:]))
            old_no += 1
            old_left -= 1
            deletions += 1
        elif c == "\\":
            # "\ No newline at end of file" — a marker, not a line. Consumes no budget.
            typed.append(Line("nonewline", None, None, ln))
            _mark_no_newline(typed)
        elif c == " " or ln == "":
            # A bare "" is an empty context line (SCHEMA.md §6.4).
            text = ln[1:] if c == " " else ln
            typed.append(Line("ctx", old_no, new_no, text))
            old_no += 1
            new_no += 1
            old_left -= 1
            new_left -= 1
        else:
            break  # malformed: the hunk ended early

        raw.append(ln)
        j += 1

    # A trailing "\ No newline at end of file" can follow the last counted line.
    while j < len(lines) and lines[j].startswith("\\"):
        typed.append(Line("nonewline", None, None, lines[j]))
        _mark_no_newline(typed)
        raw.append(lines[j])
        j += 1

    if raw:
        b_off = offsets[body_start]
        b_len = byte_end(j - 1) - b_off
    else:  # a hunk with an empty body (degenerate, but do not crash)
        b_off = offsets[body_start] if body_start < len(lines) else byte_end(i)
        b_len = 0

    body = "\n".join(raw)
    cur.hunks.append(
        Hunk(
            id=f"h{len(cur.hunks) + 1}",  # h1..hN, per-file, diff order
            header=header,
            o=o,
            o_lines=o_lines,
            n=n,
            n_lines=n_lines,
            body=body,
            lines=typed,
            additions=additions,
            deletions=deletions,
            body_sha=body_sha(o, n, raw),
            body_offset=b_off,
            body_len=b_len,
        )
    )
    return j


def _mark_no_newline(typed: list[Line]) -> None:
    """Flag the line the marker refers to: the last real line before it."""
    for k in range(len(typed) - 2, -1, -1):
        if typed[k].kind != "nonewline":
            typed[k] = Line(
                kind=typed[k].kind,
                oldN=typed[k].oldN,
                newN=typed[k].newN,
                text=typed[k].text,
                no_newline=True,
            )
            return


# --------------------------------------------------------------------------
# Computed facts — never authored by the agent (SCHEMA.md §2.4, DESIGN.md)
# --------------------------------------------------------------------------


def compute_stats(files: list[FileDiff]) -> dict:
    """``{additions, deletions, files}`` — computed, never authored."""
    return {
        "additions": sum(f.additions for f in files),
        "deletions": sum(f.deletions for f in files),
        "files": len(files),
    }


def _bucket(path: str) -> str:
    """Bucket a path. First match wins, in this precedence order — ``tests/`` beats ``src/``."""
    segments = path.split("/")
    base = posixpath.basename(path)
    stem = segments[:-1]

    # 1. bench
    if any(s in ("bench", "benchmarks") for s in stem):
        return "bench"
    if base.startswith("bench_") or "_bench" in base:
        return "bench"
    # 2. tests  (run_tests.sh lands here: its basename contains "test")
    if any(s in ("test", "tests") for s in stem):
        return "tests"
    if base.startswith("test_") or base.endswith("_test.py") or "test" in base:
        return "tests"
    # 3. docs
    if any(s in ("doc", "docs") for s in stem):
        return "docs"
    if base.endswith((".md", ".rst", ".txt")):
        return "docs"
    # 4. src
    return "src"


def compute_shape(files: list[FileDiff]) -> dict:
    """``{src, tests, docs, bench}`` integer percentages summing to exactly 100.

    Each file is weighted by churn (additions + deletions), bucketed by path, then converted
    with the LARGEST-REMAINDER method so the four values sum to 100 and never to 99 or 101.

    For PR #23 this is ``{src: 19, tests: 81}`` — the sample schema's ``{src: 78, tests: 22}``
    is inverted, and an agent-supplied shape that disagrees with this computation is a hard
    error (AD-311), never a silent overwrite.
    """
    weights = {k: 0 for k in SHAPE_KEYS}
    for f in files:
        weights[_bucket(f.path)] += f.churn

    total = sum(weights.values())
    if total == 0:
        # No churn at all (pure rename / mode change / binary). Percentages of nothing.
        return {k: 0 for k in SHAPE_KEYS}

    exact = {k: weights[k] * 100 / total for k in SHAPE_KEYS}
    out = {k: int(exact[k]) for k in SHAPE_KEYS}  # floor
    remainder = 100 - sum(out.values())

    # Hand the leftover points to the largest fractional parts. Ties break by SHAPE_KEYS
    # order, which makes the result deterministic.
    order = sorted(
        SHAPE_KEYS,
        key=lambda k: (-(exact[k] - int(exact[k])), SHAPE_KEYS.index(k)),
    )
    for k in order[:remainder]:
        out[k] += 1
    return out
