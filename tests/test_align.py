"""Row projection: the split-view zip, and the proof that both projections are needed."""

from __future__ import annotations

from annotated_diff.align import SIGN_CTX, SIGN_DEL, split_rows, unified_rows
from annotated_diff.diff import parse_diff

# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def hunk_from(body: str, o: int = 1, n: int = 1) -> object:
    """Build a one-file, one-hunk diff from a body written as raw diff lines."""
    lines = body.split("\n")
    o_lines = sum(1 for l in lines if l[:1] in (" ", "-") or l == "")
    n_lines = sum(1 for l in lines if l[:1] in (" ", "+") or l == "")
    text = (
        "diff --git a/f.py b/f.py\n"
        "index 111..222 100644\n"
        "--- a/f.py\n"
        "+++ b/f.py\n"
        f"@@ -{o},{o_lines} +{n},{n_lines} @@\n" + body + "\n"
    )
    return parse_diff(text)[0].hunks[0]


def kinds(rows):
    return [r["kind"] for r in rows]


# ---------------------------------------------------------------------------
# the zip
# ---------------------------------------------------------------------------


def test_three_dels_then_four_adds_zip_into_three_changes_and_one_add():
    """The headline requirement: a run of 3 dels + 4 adds is 4 rows, not 7."""
    h = hunk_from("-d1\n-d2\n-d3\n+a1\n+a2\n+a3\n+a4")
    rows = split_rows(h)

    assert len(rows) == 4
    assert kinds(rows) == ["change", "change", "change", "add"]

    # the three change rows are index-wise zipped...
    assert [(r["old"]["text"], r["new"]["text"]) for r in rows[:3]] == [
        ("d1", "a1"),
        ("d2", "a2"),
        ("d3", "a3"),
    ]
    # ...and the surplus addition gets a filler on the old side. NEVER a copied line number.
    assert rows[3]["old"] is None
    assert rows[3]["new"]["text"] == "a4"


def test_four_dels_then_three_adds_leaves_a_surplus_deletion():
    h = hunk_from("-d1\n-d2\n-d3\n-d4\n+a1\n+a2\n+a3")
    rows = split_rows(h)
    assert kinds(rows) == ["change", "change", "change", "del"]
    assert rows[3]["new"] is None
    assert rows[3]["old"]["text"] == "d4"


def test_equal_runs_are_all_change_rows():
    h = hunk_from("-d1\n-d2\n+a1\n+a2")
    rows = split_rows(h)
    assert kinds(rows) == ["change", "change"]
    assert all(r["old"] and r["new"] for r in rows)


def test_pure_add_hunk_has_no_old_side_at_all():
    """PR #23's test_perf01 file is a +349/-0 hunk. Every row must have old=None."""
    h = hunk_from("+a1\n+a2\n+a3", o=0, n=1)
    rows = split_rows(h)
    assert kinds(rows) == ["add", "add", "add"]
    assert all(r["old"] is None for r in rows)
    assert [r["new"]["n"] for r in rows] == [1, 2, 3]


def test_pure_delete_hunk_has_no_new_side_at_all():
    h = hunk_from("-d1\n-d2", o=5, n=4)
    rows = split_rows(h)
    assert kinds(rows) == ["del", "del"]
    assert all(r["new"] is None for r in rows)
    assert [r["old"]["n"] for r in rows] == [5, 6]


def test_context_rows_carry_both_sides_with_independent_line_numbers():
    h = hunk_from(" ctx\n-d1\n+a1\n ctx2", o=10, n=20)
    rows = split_rows(h)
    assert kinds(rows) == ["ctx", "change", "ctx"]
    assert rows[0]["old"] == {"n": 10, "text": "ctx", "no_newline": False}
    assert rows[0]["new"] == {"n": 20, "text": "ctx", "no_newline": False}

    # The change row consumed old line 11 and new line 21 ...
    assert rows[1]["old"]["n"] == 11
    assert rows[1]["new"]["n"] == 21
    # ... so the trailing context line is old 12 / new 22. The two sides advance
    # independently and are offset by the 10 lines that precede this hunk.
    assert rows[2]["old"]["n"] == 12 and rows[2]["new"]["n"] == 22


def test_two_separate_change_blocks_do_not_zip_across_the_context_between_them():
    h = hunk_from("-d1\n+a1\n ctx\n-d2\n+a2")
    rows = split_rows(h)
    assert kinds(rows) == ["change", "ctx", "change"]
    assert rows[0]["old"]["text"] == "d1" and rows[0]["new"]["text"] == "a1"
    assert rows[2]["old"]["text"] == "d2" and rows[2]["new"]["text"] == "a2"


def test_adds_before_dels_are_not_falsely_paired():
    """Unusual ordering (+ then -) must not be zipped into a change that never happened."""
    h = hunk_from("+a1\n-d1")
    rows = split_rows(h)
    assert kinds(rows) == ["add", "del"]
    assert rows[0]["old"] is None
    assert rows[1]["new"] is None


# ---------------------------------------------------------------------------
# the \ No newline marker
# ---------------------------------------------------------------------------


def test_trailing_no_newline_marker_is_not_a_row_and_shifts_no_line_number():
    """The marker is a property of the line before it — never a context row.

    The source component's parseHunk would fall into its `else` branch and treat this as a
    context line, advancing BOTH counters and corrupting every line number after it.
    """
    h = hunk_from(" ctx\n-old\n+new\n\\ No newline at end of file", o=1, n=1)

    # It survives in hunk.lines (so the body round-trips and hashes exactly) ...
    assert [l.kind for l in h.lines] == ["ctx", "del", "add", "nonewline"]
    assert "\\ No newline at end of file" in h.body

    # ... but it is not a row in either projection.
    u = unified_rows(h)
    s = split_rows(h)
    assert kinds(u) == ["ctx", "del", "add"]
    assert kinds(s) == ["ctx", "change"]

    # ... and it advanced nothing: the add is still new line 2.
    assert u[2]["new_n"] == 2
    assert u[2]["old_n"] is None

    # ... and the line it refers to is flagged.
    assert u[2]["no_newline"] is True
    assert s[1]["new"]["no_newline"] is True
    assert s[1]["old"]["no_newline"] is False


def test_mid_hunk_no_newline_marker_does_not_corrupt_following_line_numbers():
    """The marker can appear mid-hunk (old file had no trailing newline, new one does)."""
    h = hunk_from("-old\n\\ No newline at end of file\n+new\n+more", o=7, n=7)
    u = unified_rows(h)
    assert kinds(u) == ["del", "add", "add"]
    assert u[0]["old_n"] == 7
    assert [r["new_n"] for r in u[1:]] == [7, 8]  # NOT 8, 9
    assert u[0]["no_newline"] is True


# ---------------------------------------------------------------------------
# the two projections are independent
# ---------------------------------------------------------------------------


def test_unified_is_not_reconstructible_from_split():
    """DESIGN.md defect 2: rebuilding unified from split pairs INTERLEAVES.

    A change block of 2 dels + 2 adds is, in the real diff:   -d1 -d2 +a1 +a2
    Flattening the split rows (which pair d1/a1 and d2/a2) gives: -d1 +a1 -d2 +a2
    — a diff that never existed. This is why the core emits BOTH projections and the client
    rebuilds neither.
    """
    h = hunk_from("-d1\n-d2\n+a1\n+a2")

    unified_texts = [r["text"] for r in unified_rows(h)]
    assert unified_texts == ["d1", "d2", "a1", "a2"]

    flattened = []
    for r in split_rows(h):
        if r["old"]:
            flattened.append(r["old"]["text"])
        if r["new"]:
            flattened.append(r["new"]["text"])
    assert flattened == ["d1", "a1", "d2", "a2"]

    # The load-bearing assertion: you CANNOT get one from the other.
    assert flattened != unified_texts


def test_split_is_not_reconstructible_from_unified_row_count():
    """And the reverse: the row COUNTS differ, so neither is a re-slicing of the other."""
    h = hunk_from("-d1\n-d2\n-d3\n+a1\n+a2\n+a3\n+a4")
    assert len(unified_rows(h)) == 7  # one row per body line
    assert len(split_rows(h)) == 4  # zipped pairs + surplus
    assert len(unified_rows(h)) != len(split_rows(h))


def test_both_projections_are_emitted_for_every_real_hunk_of_pr23(gh_text):
    for f in parse_diff(gh_text):
        for h in f.hunks:
            u, s = unified_rows(h), split_rows(h)
            # unified has exactly one row per body line (markers excluded)
            assert len(u) == h.additions + h.deletions + sum(
                1 for l in h.lines if l.kind == "ctx"
            )
            # split never has more rows than unified, and never fewer than max(old,new) side
            assert len(s) <= len(u)
            # every side that exists carries a line number
            for r in s:
                if r["old"]:
                    assert isinstance(r["old"]["n"], int)
                if r["new"]:
                    assert isinstance(r["new"]["n"], int)
                assert r["old"] is not None or r["new"] is not None


def test_unified_signs_use_u2212_minus_and_nbsp_context(gh_text):
    f = next(f for f in parse_diff(gh_text) if f.path == "src/psdata/index.py")
    rows = unified_rows(f.hunks[1])  # h2 is +35/-5
    signs = {r["kind"]: r["sign"] for r in rows}
    assert signs["add"] == "+"
    assert signs["del"] == SIGN_DEL == "−"  # MINUS SIGN, not a hyphen
    assert signs["ctx"] == SIGN_CTX == " "  # NBSP


def test_the_core_emits_no_colors(gh_text):
    """UI-SPEC §2.3: no color/bg/border/font may cross the core->client boundary."""
    f = parse_diff(gh_text)[1]
    for h in f.hunks:
        for row in unified_rows(h) + split_rows(h):
            keys = set(row)
            assert not (keys & {"bg", "color", "signColor", "fontSize", "style"})
