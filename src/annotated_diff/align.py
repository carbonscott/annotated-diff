"""Row projection — ``unified[]`` and ``splitRows[]``.

This module is the core half of the fix for Defect 2 (the unaligned split view). The source
component built its two columns *conditionally and asymmetrically* — pushing to ``oldCol``
only on ``-`` and to ``newCol`` only on ``+`` (``PR-Review.dc.html:363``/``:366``) — so
``len(oldCol) = ctx + dels`` and ``len(newCol) = ctx + adds``. Those are equal only by
coincidence, and the moment they diverge the two sides stop corresponding.

The fix is a ROW-PAIRED model: walk the body, accumulate a run of consecutive ``-`` lines and
the run of consecutive ``+`` lines that follows, and ZIP them index-wise into ``change`` rows.
The surplus of the longer run becomes rows with ``None`` on the short side. A run of 3
deletions followed by 4 additions is 3 ``change`` rows + 1 ``add`` row — NOT 7 unpaired rows.

The two projections are INDEPENDENT. Never rebuild one from the other: flattening the split
rows back into a single stream interleaves a change block into ``-d1 +a1 -d2 +a2``, a diff that
never existed. Both are emitted; ``tests/test_align.py::test_unified_is_not_reconstructible_from_split``
proves the reconstruction is unsafe.
"""

from __future__ import annotations

from .diff import Hunk, Line

__all__ = ["unified_rows", "split_rows", "SIGN_ADD", "SIGN_DEL", "SIGN_CTX"]

# UI-SPEC §2.1: the sign glyphs are part of the core's semantic output.
# The COLORS of these rows are the client's business and are not emitted here.
SIGN_ADD = "+"
SIGN_DEL = "−"  # U+2212 MINUS SIGN — not a hyphen
SIGN_CTX = " "  # NBSP

_SIGNS = {"add": SIGN_ADD, "del": SIGN_DEL, "ctx": SIGN_CTX}


def _rows_of(hunk: Hunk) -> list[Line]:
    """The lines that are actually rows.

    ``nonewline`` markers are dropped: they carry no line number and advance no counter, so
    rendering one as a row would both invent a line and (in the source component's parseHunk)
    shift every line number after it.
    """
    return [ln for ln in hunk.lines if ln.kind != "nonewline"]


def unified_rows(hunk: Hunk) -> list[dict]:
    """One row per body line, in diff order.

    ``{kind, old_n, new_n, sign, text}`` with ``kind in {ctx, add, del}``.
    """
    return [
        {
            "kind": ln.kind,
            "old_n": ln.oldN,
            "new_n": ln.newN,
            "sign": _SIGNS[ln.kind],
            "text": ln.text,
            "no_newline": ln.no_newline,
        }
        for ln in _rows_of(hunk)
    ]


def _side(ln: Line | None) -> dict | None:
    """One side of a change/del/add row. ``None`` is a filler — never a copied line number.

    Only ever called with a ``del`` (which lives on the old side) or an ``add`` (new side);
    context rows are built inline because they populate BOTH sides from one line.
    """
    if ln is None:
        return None
    return {
        "n": ln.oldN if ln.kind == "del" else ln.newN,
        "text": ln.text,
        "no_newline": ln.no_newline,
    }


def split_rows(hunk: Hunk) -> list[dict]:
    """Row-paired projection: ``{kind, old, new}``.

    ``kind`` is one of:
      ``ctx``     both sides present, identical text
      ``change``  a deletion zipped with the addition that replaced it
      ``del``     a deletion with no counterpart (``new`` is None)
      ``add``     an addition with no counterpart (``old`` is None)

    A ``None`` side is a filler: the client renders an empty gutter and a neutral cell.
    """
    lines = _rows_of(hunk)
    rows: list[dict] = []
    i = 0
    n = len(lines)

    while i < n:
        ln = lines[i]

        if ln.kind == "ctx":
            side = {"n": ln.oldN, "text": ln.text, "no_newline": ln.no_newline}
            new_side = {"n": ln.newN, "text": ln.text, "no_newline": ln.no_newline}
            rows.append({"kind": "ctx", "old": side, "new": new_side})
            i += 1
            continue

        # A change block: the run of deletions, then the run of additions that follows.
        dels: list[Line] = []
        while i < n and lines[i].kind == "del":
            dels.append(lines[i])
            i += 1

        adds: list[Line] = []
        while i < n and lines[i].kind == "add":
            adds.append(lines[i])
            i += 1

        # Zip them index-wise. The surplus of the longer run gets a None on the short side.
        for k in range(max(len(dels), len(adds))):
            d = dels[k] if k < len(dels) else None
            a = adds[k] if k < len(adds) else None
            if d is not None and a is not None:
                kind = "change"
            elif d is not None:
                kind = "del"
            else:
                kind = "add"
            rows.append({"kind": kind, "old": _side(d), "new": _side(a)})

    return rows
