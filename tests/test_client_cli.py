"""The thin text client (`clients/cli/show.py`).

Two things are proven here:

1. It renders the WHOLE PR — all 4 files, all 9 hunks, every diff row the core emitted,
   in both the unified and the row-paired split projection.
2. It contains NO diff-parsing and NO annotation logic (done_when #4). The client owns
   pixels and keystrokes; every structural fact comes from `build_view`. That is asserted
   by grepping the client's own source for the tells: a hunk header being parsed, a sign
   being sniffed off the head of a line, line numbers being re-derived.
"""

from __future__ import annotations

import importlib.util
import io
import re
from pathlib import Path

import pytest

from annotated_diff.notes import append_event, make_add
from annotated_diff.view import build_view

REPO_ROOT = Path(__file__).resolve().parents[1]
CLIENT = REPO_ROOT / "clients" / "cli" / "show.py"
BUNDLE = REPO_ROOT / "bundles" / "psdata-23"


def _load():
    spec = importlib.util.spec_from_file_location("ad_cli_client_show", CLIENT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


show = _load()


@pytest.fixture(scope="module")
def doc() -> dict:
    return build_view([BUNDLE])


@pytest.fixture(scope="module")
def text(doc) -> str:
    return show.render(doc, color=False, width=100)


# --------------------------------------------------------------------------- #
# it is the same core
# --------------------------------------------------------------------------- #


def test_client_imports_the_core_verbatim():
    """done_when #4: the import line that binds this client to the core the web one uses."""
    src = CLIENT.read_text(encoding="utf-8")
    assert "from annotated_diff.view import build_view" in src
    assert show.build_view is build_view  # ... and it is load-bearing, not decorative


def test_renders_all_four_files_and_all_nine_hunks(doc, text):
    pr = doc["prs"][0]
    assert pr["stats"]["files"] == 4 and pr["hunk_count"] == 9

    for f in pr["files"]:
        assert f["path"] in text
        assert f["summary"][:60] in text
    for f in pr["files"]:
        for h in f["hunks"]:
            assert h["header"] in text  # the @@ header, printed — never parsed
            assert h["ref_short"] in text
            if h["note"]:
                assert h["note"].splitlines()[0] in text

    assert sum(len(f["hunks"]) for f in pr["files"]) == 9


def test_renders_the_header_the_summary_the_intent_and_the_flags(doc, text):
    pr = doc["prs"][0]
    assert f"{pr['repo']}#{pr['number']}" in text
    assert pr["title"] in text
    assert pr["author"] in text and pr["state"] in text
    assert f"+{pr['stats']['additions']}" in text
    assert pr["summary"] in text
    # the intent, VERBATIM — every line of it, unreflowed
    for ln in pr["intent"].splitlines():
        assert ln in text
    for seg in pr["shape_segments"]:
        assert seg["title"] in text  # the shape bar's legend
    assert "█" in text  # ... and the bar itself
    for fl in pr["flags"]:
        assert fl["label"] in text


def test_renders_every_diff_row_and_every_impact(doc, text):
    pr = doc["prs"][0]
    rows = impacts = 0
    for f in pr["files"]:
        for h in f["hunks"]:
            for r in h["unified"]:
                if r["text"].strip():
                    assert r["text"].strip()[:40] in text
                    rows += 1
            for imp in h["impacts"]:
                assert imp["impact_id"] in text and imp["target"] in text
                impacts += 1
    assert rows > 400
    assert impacts == 8  # the DOCUMENT-UNIQUE impact ids i1..i8


def test_split_renders_the_cores_row_pairing_not_a_reflattening(doc):
    pr = doc["prs"][0]
    out = show.render(doc, color=False, width=160, split=True).splitlines()
    # one output line per core row, plus the chrome. A change row prints BOTH sides on
    # ONE line — a client that re-paired the columns itself would print two.
    h = pr["files"][1]["hunks"][1]
    change = [r for r in h["rows"] if r["kind"] == "change"]
    assert change, "the fixture has change rows"
    for r in change:
        hit = [ln for ln in out if r["old"]["text"][:30] in ln and r["new"]["text"][:30] in ln]
        assert hit, f"change row not rendered as one two-column line: {r['old']['text'][:40]!r}"


def test_notes_are_rendered_with_their_refs(tmp_path, doc):
    import shutil

    bundle = tmp_path / "psdata-23"
    shutil.copytree(BUNDLE, bundle)
    pr = doc["prs"][0]
    hunk_ref = pr["files"][0]["hunks"][0]["ref_full"]

    # The shipped bundle already carries real reviewer notes; count from that baseline
    # rather than assuming an empty log, so the assertion tracks THIS test's two notes.
    before = build_view([bundle])["prs"][0]["note_count_for_pr"]
    append_event(bundle, make_add("psdata-23", "the PR-level note", author="wang"))
    append_event(bundle, make_add(hunk_ref, "the hunk-level note", author="wang"))

    text = show.render(build_view([bundle]), color=False, width=100)
    assert "the PR-level note" in text
    assert "the hunk-level note" in text
    assert hunk_ref in text  # the note carries its ref
    assert f"{before + 2} notes" in text


# --------------------------------------------------------------------------- #
# color is presentation; presentation is the client's, and only when asked
# --------------------------------------------------------------------------- #


def test_no_color_by_default_and_when_not_a_tty(doc, text):
    assert "\x1b[" not in text

    buf = io.StringIO()  # not a TTY
    assert show.main([str(BUNDLE), "--width", "100"], stdout=buf) == 0
    assert "\x1b[" not in buf.getvalue()
    assert buf.getvalue() == text


def test_color_when_asked(doc):
    colored = show.render(doc, color=True, width=100)
    assert "\x1b[" in colored
    buf = io.StringIO()
    show.main([str(BUNDLE), "--color", "--width", "100"], stdout=buf)
    assert "\x1b[" in buf.getvalue()

    buf = io.StringIO()
    show.main([str(BUNDLE), "--color", "--no-color", "--width", "100"], stdout=buf)
    assert "\x1b[" not in buf.getvalue()  # --no-color wins


# --------------------------------------------------------------------------- #
# THE RULE: no diff-parsing, no annotation logic, in the client
# --------------------------------------------------------------------------- #

#: (label, pattern) — each is a tell that the client is re-deriving what the core emits.
FORBIDDEN = [
    ("hunk-header parsing", r"@@"),
    ("hunk-header regex", r"-\s*\(\\d\+\)|\\d\+,\\d\+"),
    ("sign sniffing (index)", r"\[\s*0\s*\]\s*(==|!=|in)\s*[\"'][-+ ]"),
    ("sign sniffing (startswith)", r"startswith\(\s*[\"'][-+ ]"),
    ("sign sniffing (slice)", r"\[\s*:\s*1\s*\]\s*(==|!=|in)\s*[\"'][-+ ]"),
    ("line-number arithmetic", r"\b(old_n|new_n|old_start|new_start|oldN|newN)\b\s*[-+]\s*\w"),
    ("line-number arithmetic", r"\b(o_lines|n_lines)\b"),
    ("re-pairing the split view", r"\bzip\s*\(|\boldCol\b|\bnewCol\b|old_col|new_col"),
    ("re-parsing the diff", r"\bparse_diff\b|\bsplit_rows\b|\bunified_rows\b|pr\.diff|diff_bytes"),
    ("re-folding the note log", r"\bnotes\.jsonl\b|\bfold\s*\(|append_event"),
    ("re-deriving staleness", r"body_sha\s*(==|!=)"),
    ("network", r"https?://\S"),
]


def test_client_source_contains_no_diff_parsing_or_annotation_logic():
    src = CLIENT.read_text(encoding="utf-8")
    hits = []
    for label, pattern in FORBIDDEN:
        for m in re.finditer(pattern, src):
            line = src[: m.start()].count("\n") + 1
            hits.append(f"{CLIENT.name}:{line}: [{label}] {m.group(0)!r}")
    assert not hits, "the client is doing the core's job:\n" + "\n".join(hits)


def test_the_pattern_list_actually_catches_the_tells():
    """A grep that catches nothing is not a proof. Show that these patterns bite."""
    bad = [
        'header = "@@ -1,2 +3,4 @@"',
        "if line[0] == '+':",
        'if line.startswith("-"):',
        "n = old_start + i",
        "for d, a in zip(dels, adds):",
        "rows = parse_diff(text)",
        'requests.get("https://api.github.com/x")',
    ]
    for snippet in bad:
        assert any(re.search(p, snippet) for _, p in FORBIDDEN), snippet
