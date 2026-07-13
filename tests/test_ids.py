"""The typed Ref (SCHEMA.md §5). Round-trip is total; AD-201 is the only error."""

from __future__ import annotations

import pytest

from annotated_diff.ids import (
    Ref,
    RefError,
    format_note_key,
    format_ref,
    parse_note_key,
    parse_ref,
)


def test_the_ref_is_byte_for_byte_what_the_uis_copyRef_emits():
    """PR-Review.dc.html:465 builds `${sel.id}/${f.path}#${h.id}`. We adopt it unchanged."""
    assert (
        format_ref("psdata-23", "src/psdata/index.py", "h2")
        == "psdata-23/src/psdata/index.py#h2"
    )


def test_three_levels():
    assert format_ref("psdata-23") == "psdata-23"
    assert format_ref("psdata-23", "src/psdata/index.py") == "psdata-23/src/psdata/index.py"
    assert (
        format_ref("psdata-23", "src/psdata/index.py", "h2")
        == "psdata-23/src/psdata/index.py#h2"
    )
    assert parse_ref("psdata-23").level == "pr"
    assert parse_ref("psdata-23/a.py").level == "file"
    assert parse_ref("psdata-23/a.py#h1").level == "hunk"


def test_parse_splits_pr_path_and_hunk():
    r = parse_ref("psdata-23/src/psdata/index.py#h2")
    assert r == Ref("psdata-23", "psdata", 23, "src/psdata/index.py", "h2")
    assert r.repo == "psdata" and r.number == 23


def test_pr_id_splits_at_the_rightmost_dash_followed_by_digits():
    """`lab-notebook-7` is repo `lab-notebook`, number 7 — not repo `lab`."""
    r = parse_ref("lab-notebook-7/a.py")
    assert (r.repo, r.number, r.pr_id) == ("lab-notebook", 7, "lab-notebook-7")


@pytest.mark.parametrize(
    "s",
    [
        "psdata-23",
        "psdata-23/a.py",
        "psdata-23/src/psdata/index.py#h2",
        "psdata-23/a-b_c.d/e.py#h10",
        "lab-notebook-7/x.py#h1",
        "make-goal-1/y.py",
        "p9-1/z",
    ],
)
def test_round_trip_is_total(s):
    r = parse_ref(s)
    assert format_ref(r.pr_id, r.path, r.hunk_id) == s
    assert str(r) == s
    assert parse_ref(str(r)) == r


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "psdata",  # no number
        "psdata-",  # no number
        "psdata-0/a.py",  # number must be [1-9][0-9]*
        "psdata-2x/a.py",
        "PSData-23/a.py",  # repo is lowercase
        "-23/a.py",  # repo must start [a-z0-9]
        "/psdata-23/a.py",  # leading slash
        "psdata-23/",  # empty path
        "psdata-23#h1",  # hunk without a path
        "psdata-23/a.py#h0",  # hunk ids are h1..hN
        "psdata-23/a.py#h",
        "psdata-23/a.py#x1",
        "psdata-23/a.py#h1#h2",  # the leftover "#" lands in the path, which forbids "#"
        "psdata-23/../etc/passwd",  # .. segment
        "psdata-23/a/../b.py",
        "psdata-23/..",
        "psdata-23/a.py\n",  # newline
    ],
)
def test_invalid_refs_raise_ad_201(bad):
    with pytest.raises(RefError) as e:
        parse_ref(bad)
    assert e.value.code == "AD-201"
    assert str(e.value).startswith("ERROR AD-201:")
    assert "is not a valid ref (expected <pr>/<path>[#hN])" in str(e.value)


def test_the_ad_201_message_is_verbatim_from_schema_md():
    with pytest.raises(RefError) as e:
        parse_ref("psdata-23#h1")
    assert (
        str(e.value)
        == "ERROR AD-201: 'psdata-23#h1' is not a valid ref (expected <pr>/<path>[#hN])"
    )


def test_a_path_traversal_ref_cannot_be_formatted_either():
    """`pr: "../../../etc"` must never become a filesystem path."""
    with pytest.raises(RefError):
        format_ref("psdata-23", "../../../etc/passwd")
    with pytest.raises(RefError):
        format_ref("../..", "a.py")


def test_format_rejects_a_hunk_without_a_path():
    with pytest.raises(RefError):
        format_ref("psdata-23", None, "h1")


# --- note keys (UI-SPEC R21 / PR-Review.dc.html:377-381) --------------------


def test_note_key_grammar():
    assert format_note_key("psdata-23") == "pr|psdata-23"
    assert format_note_key("psdata-23", "src/psdata/index.py") == "file|psdata-23|src/psdata/index.py"
    assert (
        format_note_key("psdata-23", "src/psdata/index.py", "h2")
        == "hunk|psdata-23|src/psdata/index.py|h2"
    )


@pytest.mark.parametrize(
    "pr,path,hunk",
    [("psdata-23", None, None), ("psdata-23", "a/b.py", None), ("psdata-23", "a/b.py", "h3")],
)
def test_note_key_round_trips_through_the_ref_grammar(pr, path, hunk):
    key = format_note_key(pr, path, hunk)
    r = parse_note_key(key)
    assert (r.pr_id, r.path, r.hunk_id) == (pr, path, hunk)
    assert format_note_key(r.pr_id, r.path, r.hunk_id) == key


def test_bad_note_key_raises():
    with pytest.raises(RefError):
        parse_note_key("bogus|psdata-23")
    with pytest.raises(RefError):
        parse_note_key("hunk|psdata-23|a.py")  # missing hunk id
