"""THE anti-regression for the entire staleness feature.

DESIGN.md and SCHEMA.md §6.2 both rest on one measured claim:

    `gh pr diff 23` and the portfolio's `pr.diff` are the same 627-line diff of the same PR,
    and they differ on exactly 5 lines — all of them `@@` headers, all of them only in git's
    trailing `xfuncname` context label.

So hashing header+body would falsely mark 5 of 9 hunks STALE merely by switching ingest
adapter — the staleness detector would fire on its own ingest adapter, and every reviewer note
on those hunks would be flagged as drifted while the code under it had not changed by one byte.
Hashing body + o/n gives 0 of 9 false positives.

If someone ever "simplifies" body_sha to include the header, THIS file is what fails.
"""

from __future__ import annotations

import hashlib

from annotated_diff.diff import parse_diff

# SCHEMA.md §2.2 — measured from the real PR, not invented.
MEASURED_BODY_SHAS = [
    ("run_tests.sh", "h1", "sha256:960f8ab70c70b705"),
    ("src/psdata/index.py", "h1", "sha256:45bff103b8e0c8a4"),
    ("src/psdata/index.py", "h2", "sha256:ade8e6b6f28dfc47"),
    ("tests/test_batch_us009.py", "h1", "sha256:7c23a7619960297c"),
    ("tests/test_batch_us009.py", "h2", "sha256:72789d186561c416"),
    ("tests/test_batch_us009.py", "h3", "sha256:be642df01425367b"),
    ("tests/test_batch_us009.py", "h4", "sha256:415ba6d50bb6eb33"),
    ("tests/test_batch_us009.py", "h5", "sha256:d148cc7ccbb133e8"),
    ("tests/test_perf01_coalesced_reads.py", "h1", "sha256:75bcbfc6f804dcf2"),
]


def _flat(text: str) -> list[tuple[str, str, str]]:
    """(path, hunk_id, body_sha) for every hunk, in diff order."""
    return [
        (f.path, h.id, h.body_sha) for f in parse_diff(text) for h in f.hunks
    ]


def _headers(text: str) -> list[tuple[str, str, str]]:
    return [(f.path, h.id, h.header) for f in parse_diff(text) for h in f.hunks]


def test_the_two_sources_are_the_same_627_line_diff(gh_text, portfolio_text):
    assert len(gh_text.splitlines()) == 627
    assert len(portfolio_text.splitlines()) == 627


def test_exactly_five_of_nine_headers_differ_across_the_two_sources(gh_text, portfolio_text):
    """The premise of the whole rule. If this drifts, the rest of the file proves nothing."""
    gh_h = _headers(gh_text)
    pf_h = _headers(portfolio_text)
    assert len(gh_h) == len(pf_h) == 9

    differing = [(g[0], g[1]) for g, p in zip(gh_h, pf_h) if g[2] != p[2]]
    assert differing == [
        ("src/psdata/index.py", "h1"),
        ("src/psdata/index.py", "h2"),
        ("tests/test_batch_us009.py", "h1"),
        ("tests/test_batch_us009.py", "h4"),
        ("tests/test_batch_us009.py", "h5"),
    ]
    assert len(differing) == 5

    # ...and every difference is confined to the header's trailing xfuncname label: the
    # `-o,+n` ranges are identical in every case.
    for g, p in zip(gh_h, pf_h):
        assert g[2].split("@@")[1] == p[2].split("@@")[1], (g, p)


def test_all_nine_body_shas_match_across_the_two_sources(gh_text, portfolio_text):
    """0 of 9 false positives — the measurement the architecture is built on."""
    gh = _flat(gh_text)
    pf = _flat(portfolio_text)
    assert gh == pf
    assert len(gh) == 9


def test_body_shas_match_the_values_measured_in_schema_md(gh_text, portfolio_text):
    assert _flat(gh_text) == MEASURED_BODY_SHAS
    assert _flat(portfolio_text) == MEASURED_BODY_SHAS


def test_hashing_the_header_would_falsely_mark_five_of_nine_stale(gh_text, portfolio_text):
    """The counterfactual, executed. This is the receipt for the design decision.

    Reproduces the scheme the winning proposal originally shipped — sha1(header + body) — and
    shows it marks 5 of 9 hunks stale across two renderings of an identical PR.
    """

    def naive(text):
        return [
            hashlib.sha1((h.header + "\n" + h.body).encode()).hexdigest()[:8]
            for f in parse_diff(text)
            for h in f.hunks
        ]

    naive_gh, naive_pf = naive(gh_text), naive(portfolio_text)
    false_stale = sum(1 for a, b in zip(naive_gh, naive_pf) if a != b)
    assert false_stale == 5, "the header-hashing scheme should false-positive on 5 of 9"

    # The scheme we actually ship false-positives on none of them.
    real_stale = sum(
        1 for a, b in zip(_flat(gh_text), _flat(portfolio_text)) if a[2] != b[2]
    )
    assert real_stale == 0


def test_bodies_are_byte_identical_across_the_two_sources(gh_text, portfolio_text):
    """SCHEMA.md §6.2: strip the @@ lines and the two files hash the same."""

    def non_at_at(text):
        body = "\n".join(l for l in text.splitlines() if not l.startswith("@@"))
        return hashlib.md5(body.encode()).hexdigest()

    assert non_at_at(gh_text) == non_at_at(portfolio_text)
