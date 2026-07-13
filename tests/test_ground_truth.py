"""PR #23 as measured, not as imagined.

Every number here comes from SCHEMA.md §0 / §2.2, which came from the real
`carbonscott/psdata` PR #23. Per-file +/- reproduce GitHub's own `files[].additions/deletions`
exactly — that arithmetic check is what proves the hunk split is right.
"""

from __future__ import annotations

import pytest

from annotated_diff.diff import (
    compute_shape,
    compute_stats,
    parse_diff,
    skeleton_sha,
)
from annotated_diff.ids import format_ref

# file -> (status, additions, deletions, hunk_count)
CENSUS = [
    ("run_tests.sh", "modified", 1, 0, 1),
    ("src/psdata/index.py", "modified", 101, 5, 2),
    ("tests/test_batch_us009.py", "modified", 70, 22, 5),
    ("tests/test_perf01_coalesced_reads.py", "added", 349, 0, 1),
]


@pytest.fixture(params=["gh", "portfolio"])
def files(request, gh_text, portfolio_text):
    """Both ingest adapters must produce the same skeleton. That is what proves the port is clean."""
    return parse_diff(gh_text if request.param == "gh" else portfolio_text)


def test_four_files_in_diff_order(files):
    assert [f.path for f in files] == [c[0] for c in CENSUS]


def test_nine_hunks_with_the_right_ids_per_file(files):
    assert sum(len(f.hunks) for f in files) == 9
    got = {f.path: [h.id for h in f.hunks] for f in files}
    assert got == {
        "run_tests.sh": ["h1"],
        "src/psdata/index.py": ["h1", "h2"],
        "tests/test_batch_us009.py": ["h1", "h2", "h3", "h4", "h5"],
        "tests/test_perf01_coalesced_reads.py": ["h1"],
    }


def test_per_file_additions_and_deletions_reproduce_githubs_numbers(files):
    got = [(f.path, f.status, f.additions, f.deletions, len(f.hunks)) for f in files]
    assert got == CENSUS


def test_stats_are_521_over_27_across_4_files(files):
    assert compute_stats(files) == {"additions": 521, "deletions": 27, "files": 4}
    # The arithmetic check from SCHEMA.md §0.1.
    assert sum(f.additions for f in files) == 1 + 101 + 70 + 349 == 521
    assert sum(f.deletions for f in files) == 0 + 5 + 22 + 0 == 27


def test_shape_is_tests_81_src_19_not_the_samples_inverted_78_22(files):
    """The sample schema claims src 78 / tests 22. It is inverted; one test file alone is +349."""
    shape = compute_shape(files)
    assert shape == {"src": 19, "tests": 81, "docs": 0, "bench": 0}
    assert sum(shape.values()) == 100
    assert shape["tests"] > shape["src"]


def test_run_tests_sh_buckets_as_tests_because_its_basename_contains_test(files):
    """SCHEMA.md §2.4's bucket table: run_tests.sh -> tests, churn 1."""
    from annotated_diff.diff import _bucket

    assert _bucket("run_tests.sh") == "tests"
    assert _bucket("src/psdata/index.py") == "src"
    assert _bucket("tests/test_batch_us009.py") == "tests"
    assert _bucket("tests/test_perf01_coalesced_reads.py") == "tests"

    churn = {f.path: f.churn for f in files}
    assert churn == {
        "run_tests.sh": 1,
        "src/psdata/index.py": 106,
        "tests/test_batch_us009.py": 92,
        "tests/test_perf01_coalesced_reads.py": 349,
    }
    assert sum(churn.values()) == 548


def test_hunk_ranges_match_the_skeleton_in_schema_md(files):
    got = [(f.path, h.id, h.o, h.o_lines, h.n, h.n_lines, h.additions, h.deletions)
           for f in files for h in f.hunks]
    assert got == [
        ("run_tests.sh", "h1", 71, 6, 71, 7, 1, 0),
        ("src/psdata/index.py", "h1", 952, 6, 952, 72, 66, 0),
        ("src/psdata/index.py", "h2", 1081, 11, 1147, 41, 35, 5),
        ("tests/test_batch_us009.py", "h1", 18, 9, 18, 11, 5, 3),
        ("tests/test_batch_us009.py", "h2", 226, 9, 228, 11, 5, 3),
        ("tests/test_batch_us009.py", "h3", 254, 12, 258, 12, 2, 2),
        ("tests/test_batch_us009.py", "h4", 274, 11, 278, 61, 55, 5),
        ("tests/test_batch_us009.py", "h5", 287, 16, 341, 10, 3, 9),
        ("tests/test_perf01_coalesced_reads.py", "h1", 0, 0, 1, 349, 349, 0),
    ]


def test_hunk_line_counts_agree_with_the_at_at_header(files):
    """ctx+del == o_lines and ctx+add == n_lines, for all 9 hunks. The parser's own audit."""
    for f in files:
        for h in f.hunks:
            ctx = sum(1 for l in h.lines if l.kind == "ctx")
            adds = sum(1 for l in h.lines if l.kind == "add")
            dels = sum(1 for l in h.lines if l.kind == "del")
            assert ctx + dels == h.o_lines, (f.path, h.id)
            assert ctx + adds == h.n_lines, (f.path, h.id)
            assert adds == h.additions and dels == h.deletions


def test_skeleton_sha_is_the_measured_value(files):
    """SCHEMA.md §2.3, measured: sha256:1e1f8b30026fa830. Same from BOTH ingest adapters."""
    assert skeleton_sha(files) == "sha256:1e1f8b30026fa830"


def test_refs_match_what_the_uis_copyRef_already_emits(files):
    refs = [format_ref("psdata-23", f.path, h.id) for f in files for h in f.hunks]
    assert "psdata-23/src/psdata/index.py#h2" in refs
    assert refs[0] == "psdata-23/run_tests.sh#h1"
    assert len(refs) == 9


def test_body_offset_and_len_slice_the_body_back_out_of_the_diff(gh_text):
    """No diff text is ever duplicated into another file — build_view slices it from pr.diff."""
    raw = gh_text.encode("utf-8")
    for f in parse_diff(gh_text):
        for h in f.hunks:
            sliced = raw[h.body_offset : h.body_offset + h.body_len].decode("utf-8")
            assert sliced == h.body + "\n", (f.path, h.id)
            # and the header is NOT inside that span
            assert not sliced.startswith("@@")


def test_the_added_file_is_a_pure_add_hunk(files):
    """tests/test_perf01_coalesced_reads.py is +349/-0 — o=0, o_lines=0."""
    f = next(f for f in files if f.path == "tests/test_perf01_coalesced_reads.py")
    assert f.status == "added"
    assert f.old_path is None
    h = f.hunks[0]
    assert (h.o, h.o_lines) == (0, 0)
    assert h.deletions == 0 and h.additions == 349
    assert all(l.kind == "add" for l in h.lines)
    assert all(l.oldN is None for l in h.lines)
