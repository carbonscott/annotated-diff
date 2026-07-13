"""parse_diff edge cases: added, deleted, renamed, mode change, binary — and the hash rules."""

from __future__ import annotations

import pytest

from annotated_diff.diff import (
    body_sha,
    canonical_body_lines,
    compute_shape,
    compute_stats,
    parse_diff,
)

ADDED = """\
diff --git a/new.py b/new.py
new file mode 100644
index 0000000..63ac037
--- /dev/null
+++ b/new.py
@@ -0,0 +1,2 @@
+import os
+print(os)
"""

DELETED = """\
diff --git a/gone.py b/gone.py
deleted file mode 100644
index 63ac037..0000000
--- a/gone.py
+++ /dev/null
@@ -1,2 +0,0 @@
-import os
-print(os)
"""

RENAMED = """\
diff --git a/old/name.py b/new/name.py
similarity index 87%
rename from old/name.py
rename to new/name.py
index 4624c80..25b089e 100644
--- a/old/name.py
+++ b/new/name.py
@@ -1,3 +1,3 @@
 import os
-print("old")
+print("new")
"""

PURE_RENAME = """\
diff --git a/a.py b/b.py
similarity index 100%
rename from a.py
rename to b.py
"""

MODE_CHANGE = """\
diff --git a/run.sh b/run.sh
old mode 100644
new mode 100755
"""

BINARY = """\
diff --git a/logo.png b/logo.png
index 1234567..89abcde 100644
Binary files a/logo.png and b/logo.png differ
"""

BINARY_PATCH = """\
diff --git a/blob.bin b/blob.bin
new file mode 100644
index 0000000..1234567
GIT binary patch
literal 12
QcmZQzU|?VYU|;|U0000
"""


def test_added_file():
    f = parse_diff(ADDED)[0]
    assert (f.path, f.status, f.old_path) == ("new.py", "added", None)
    assert (f.additions, f.deletions) == (2, 0)
    assert f.hunks[0].o == 0 and f.hunks[0].o_lines == 0


def test_deleted_file_keeps_the_old_path_as_its_path():
    f = parse_diff(DELETED)[0]
    assert (f.path, f.status) == ("gone.py", "removed")  # SCHEMA enum says "removed"
    assert (f.additions, f.deletions) == (0, 2)
    assert f.hunks[0].n == 0 and f.hunks[0].n_lines == 0


def test_rename_records_old_path():
    f = parse_diff(RENAMED)[0]
    assert (f.path, f.old_path, f.status) == ("new/name.py", "old/name.py", "renamed")
    assert (f.additions, f.deletions) == (1, 1)


def test_pure_rename_has_no_hunks_and_does_not_crash():
    f = parse_diff(PURE_RENAME)[0]
    assert (f.path, f.old_path, f.status) == ("b.py", "a.py", "renamed")
    assert f.hunks == [] and f.no_hunks
    assert (f.additions, f.deletions) == (0, 0)


def test_mode_change_only():
    f = parse_diff(MODE_CHANGE)[0]
    assert (f.path, f.status) == ("run.sh", "modified")
    assert (f.old_mode, f.new_mode) == ("100644", "100755")
    assert f.mode_changed
    assert f.hunks == []


def test_binary_file_has_no_hunks_and_must_not_crash():
    f = parse_diff(BINARY)[0]
    assert (f.path, f.status, f.binary) == ("logo.png", "modified", True)
    assert f.hunks == []
    assert (f.additions, f.deletions) == (0, 0)


def test_git_binary_patch_is_binary_and_added():
    f = parse_diff(BINARY_PATCH)[0]
    assert (f.path, f.status, f.binary) == ("blob.bin", "added", True)
    assert f.hunks == []


def test_a_multi_file_diff_mixing_every_status():
    files = parse_diff(ADDED + DELETED + RENAMED + BINARY + MODE_CHANGE)
    assert [(f.path, f.status) for f in files] == [
        ("new.py", "added"),
        ("gone.py", "removed"),
        ("new/name.py", "renamed"),
        ("logo.png", "modified"),
        ("run.sh", "modified"),
    ]
    assert compute_stats(files) == {"additions": 3, "deletions": 3, "files": 5}


def test_empty_and_garbage_input_do_not_crash():
    assert parse_diff("") == []
    assert parse_diff("\n\n") == []
    assert parse_diff("this is not a diff at all") == []


# ---------------------------------------------------------------------------
# The counted-body rule
# ---------------------------------------------------------------------------


def test_a_body_line_that_looks_like_a_file_header_is_content_not_a_header():
    """The body is bounded by the @@ counts, so `--- x` inside a body is a DELETION of `-- x`."""
    text = (
        "diff --git a/doc.md b/doc.md\n"
        "--- a/doc.md\n"
        "+++ b/doc.md\n"
        "@@ -1,2 +1,2 @@\n"
        "--- old underline\n"
        "+++ new underline\n"
    )
    files = parse_diff(text)
    assert len(files) == 1
    f = files[0]
    assert (f.additions, f.deletions) == (1, 1)
    assert [(l.kind, l.text) for l in f.hunks[0].lines] == [
        ("del", "-- old underline"),
        ("add", "++ new underline"),
    ]


def test_hunk_header_without_counts_defaults_to_one_line():
    text = (
        "diff --git a/x b/x\n--- a/x\n+++ b/x\n@@ -3 +3 @@\n-a\n+b\n"
    )
    h = parse_diff(text)[0].hunks[0]
    assert (h.o, h.o_lines, h.n, h.n_lines) == (3, 1, 3, 1)


def test_hunk_ids_are_per_file_h1_to_hN_in_diff_order():
    text = (
        "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n"
        "@@ -1,1 +1,1 @@\n-a\n+b\n"
        "@@ -9,1 +9,1 @@\n-c\n+d\n"
        "diff --git a/b.py b/b.py\n--- a/b.py\n+++ b/b.py\n"
        "@@ -1,1 +1,1 @@\n-e\n+f\n"
    )
    files = parse_diff(text)
    assert [h.id for h in files[0].hunks] == ["h1", "h2"]
    assert [h.id for h in files[1].hunks] == ["h1"]  # per-FILE, so it restarts


def test_form_feed_in_a_body_line_does_not_tear_the_line_in_two():
    """str.splitlines() splits on \\x0c. We split on "\\n" only, so a form feed is content."""
    text = (
        "diff --git a/c.c b/c.c\n--- a/c.c\n+++ b/c.c\n"
        "@@ -1,1 +1,1 @@\n"
        "-void f(void) {\x0c}\n"
        "+void g(void) {\x0c}\n"
    )
    f = parse_diff(text)[0]
    assert (f.additions, f.deletions) == (1, 1)
    assert f.hunks[0].lines[0].text == "void f(void) {\x0c}"


# ---------------------------------------------------------------------------
# Canonicalization (SCHEMA.md §6.4)
# ---------------------------------------------------------------------------


def test_bare_empty_body_line_is_an_empty_context_line():
    """Some renderers emit "" where others emit " ". They must hash the same."""
    assert canonical_body_lines(["", " x"]) == [" ", " x"]
    assert body_sha(1, 1, ["", " x"]) == body_sha(1, 1, [" ", " x"])


def test_a_trailing_blank_context_line_is_kept_not_stripped():
    """h1/h2/h5 of test_batch_us009.py END on a real blank context line (" ").

    "Strip trailing blank lines" means the EMPTY STRING, never "whitespace-only". Stripping
    whitespace-only lines changes the preimage and breaks 3 of the 9 measured body_shas.
    """
    assert canonical_body_lines([" a", " "]) == [" a", " "]
    assert body_sha(1, 1, [" a", " "]) != body_sha(1, 1, [" a"])


def test_whitespace_is_never_normalized_away():
    """A whitespace-only change IS a change."""
    assert body_sha(1, 1, ["-x"]) != body_sha(1, 1, ["-x "])
    assert body_sha(1, 1, ["-\tx"]) != body_sha(1, 1, ["-    x"])


def test_body_sha_ignores_the_at_at_header_but_not_o_and_n():
    body = [" ctx", "-old", "+new"]
    assert body_sha(1, 1, body) == body_sha(1, 1, body)
    assert body_sha(1, 1, body) != body_sha(2, 1, body)  # o is hashed
    assert body_sha(1, 1, body) != body_sha(1, 2, body)  # n is hashed


def test_body_sha_shape():
    s = body_sha(1, 1, [" x"])
    assert s.startswith("sha256:") and len(s) == len("sha256:") + 16


# ---------------------------------------------------------------------------
# shape
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path,bucket",
    [
        ("benchmarks/run.py", "bench"),
        ("bench/x.py", "bench"),
        ("src/bench_loop.py", "bench"),
        ("src/loop_bench.py", "bench"),
        ("tests/test_x.py", "tests"),
        ("test/x.py", "tests"),
        ("run_tests.sh", "tests"),
        ("src/thing_test.py", "tests"),
        ("docs/guide.md", "docs"),
        ("README.md", "docs"),
        ("notes.rst", "docs"),
        ("src/psdata/index.py", "src"),
        ("Makefile", "src"),
    ],
)
def test_shape_buckets_by_precedence(path, bucket):
    from annotated_diff.diff import _bucket

    assert _bucket(path) == bucket


def test_bench_beats_tests_and_tests_beats_src():
    from annotated_diff.diff import _bucket

    # a benchmark that lives under tests/ is still a benchmark (bench is checked first)
    assert _bucket("tests/bench_read.py") == "bench"
    # a test that lives under src/ is still a test
    assert _bucket("src/test_helpers.py") == "tests"


def test_shape_always_sums_to_one_hundred_via_largest_remainder():
    """Three equal thirds must not sum to 99."""

    class F:
        def __init__(self, path, churn):
            self.path = path
            self.additions = churn
            self.deletions = 0

        @property
        def churn(self):
            return self.additions + self.deletions

    files = [F("src/a.py", 1), F("tests/t.py", 1), F("docs/d.md", 1)]
    shape = compute_shape(files)
    assert sum(shape.values()) == 100
    assert sorted(shape.values()) == [0, 33, 33, 34]


def test_shape_of_a_zero_churn_diff_is_all_zeros():
    files = parse_diff(MODE_CHANGE + PURE_RENAME)
    assert compute_shape(files) == {"src": 0, "tests": 0, "docs": 0, "bench": 0}
