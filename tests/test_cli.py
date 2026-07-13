"""`ad` — exit codes are the contract.

The two gates that stop an unattended round trip from silently no-op'ing are
`ad coverage --fail-under` and `ad notes list --open --fail-if-any`; both are asserted
here on their exit code, not on their prose.
"""

from __future__ import annotations

import json

import pytest

from annotated_diff import notes as notes_mod
from annotated_diff.cli import main

from _bundle import build_bundle, clean_annotations, write_annotations


@pytest.fixture()
def bundle(tmp_path):
    return build_bundle(tmp_path)


@pytest.fixture()
def annotated(bundle):
    write_annotations(bundle, clean_annotations())
    return bundle


# --------------------------------------------------------------------------- #
# validate
# --------------------------------------------------------------------------- #


def test_validate_is_green_on_a_clean_bundle(annotated):
    assert main(["validate", str(annotated)]) == 0


def test_validate_exits_1_on_a_hallucinated_anchor(bundle, capsys):
    doc = clean_annotations()
    doc["files"][0]["path"] = "src/psdata/indx.py"  # a file that does not exist
    write_annotations(bundle, doc)
    code = main(["validate", str(bundle)])
    out = capsys.readouterr().out
    assert code == 1
    assert "AD-301" in out and "did you mean" in out


def test_validate_exits_2_when_it_cannot_run(tmp_path):
    assert main(["validate", str(tmp_path / "nope")]) == 2


# --------------------------------------------------------------------------- #
# coverage — the silent-no-op gate (SCHEMA.md §7.5)
# --------------------------------------------------------------------------- #


def test_coverage_fails_under_the_threshold_when_nothing_was_written(bundle, capsys):
    code = main(["coverage", str(bundle), "--fail-under", "100"])
    assert code == 1, "an annotate run that wrote nothing must NOT look fine"
    assert "0/4" in capsys.readouterr().out


def test_coverage_passes_at_100_when_every_slot_is_filled(annotated, capsys):
    code = main(["coverage", str(annotated), "--fail-under", "100"])
    out = capsys.readouterr().out
    assert code == 0
    assert "files: 4/4" in out and "hunks: 9/9" in out and "missing: []" in out


def test_coverage_names_what_is_missing(bundle, capsys):
    doc = clean_annotations()
    doc["files"][2]["hunks"] = [h for h in doc["files"][2]["hunks"] if h["id"] != "h4"]
    write_annotations(bundle, doc)
    code = main(["coverage", str(bundle), "--fail-under", "100", "--json"])
    cov = json.loads(capsys.readouterr().out)
    assert code == 1
    assert cov["missing"] == ["psdata-23/tests/test_batch_us009.py#h4"]
    assert cov["hunks"] == "8/9"


def test_coverage_without_a_threshold_never_fails(bundle):
    assert main(["coverage", str(bundle)]) == 0


# --------------------------------------------------------------------------- #
# notes — the write path is gated, the read path is pre-joined
# --------------------------------------------------------------------------- #


def test_notes_add_appends_one_event_and_stamps_the_body_sha(annotated, capsys):
    code = main(
        ["notes", "add", str(annotated), "psdata-23/src/psdata/index.py#h2", "why?"]
    )
    assert code == 0
    note_id = capsys.readouterr().out.strip()

    lines = (annotated / "notes.jsonl").read_text().splitlines()
    assert len(lines) == 1
    event = json.loads(lines[0])
    assert event["op"] == "add" and event["note_id"] == note_id
    # the staleness witness is stamped by core, never typed by the human (§4.2)
    assert event["body_sha"] == "sha256:ade8e6b6f28dfc47"


def test_a_bad_anchor_is_refused_and_leaves_no_trace(annotated, capsys):
    code = main(
        ["notes", "add", str(annotated), "psdata-23/src/psdata/index.py#h9", "bogus"]
    )
    assert code == 1
    assert "AD-302" in capsys.readouterr().err
    assert not (annotated / "notes.jsonl").exists(), "a rejected note must not be appended"


def test_an_empty_note_is_refused(annotated):
    assert main(["notes", "add", str(annotated), "psdata-23", "   "]) == 2
    assert not (annotated / "notes.jsonl").exists()


def test_notes_list_open_fail_if_any_is_the_return_leg_gate(annotated, capsys):
    nid = notes_mod.add_note(annotated, "psdata-23", "answer me")
    assert main(["notes", "list", str(annotated), "--open", "--fail-if-any"]) == 1

    capsys.readouterr()
    assert main(["notes", "resolve", str(annotated), nid, "--action", "acted",
                 "--text", "done"]) == 0
    assert main(["notes", "list", str(annotated), "--open", "--fail-if-any"]) == 0


def test_notes_resolve_refuses_an_unknown_note(annotated):
    assert main(["notes", "resolve", str(annotated), "n-000000"]) == 2


def test_for_agent_pre_joins_the_note_to_its_code(annotated, capsys):
    notes_mod.add_note(
        annotated, "psdata-23/src/psdata/index.py#h2", "check the cap",
        body_sha="sha256:ade8e6b6f28dfc47",
    )
    main(["notes", "list", str(annotated), "--open", "--for-agent"])
    joined = json.loads(capsys.readouterr().out)[0]
    assert joined["header"].startswith("@@ -1081,11 +1147,41 @@")
    assert "os.pread(fd, span, start)" in joined["code"]
    assert joined["stale"] is False


def test_for_agent_refuses_to_pre_join_a_drifted_anchor(annotated, capsys):
    """Pre-joining a drifted anchor hands the agent confidently wrong code (§4.5)."""
    notes_mod.add_note(
        annotated, "psdata-23/src/psdata/index.py#h2", "old note",
        body_sha="sha256:0000000000000000",
    )
    main(["notes", "list", str(annotated), "--for-agent"])
    joined = json.loads(capsys.readouterr().out)[0]
    assert joined["stale"] is True
    assert "code" not in joined, "a stale note must not carry code"


# --------------------------------------------------------------------------- #
# build / show / serve
# --------------------------------------------------------------------------- #


def test_build_writes_the_view_document(annotated, tmp_path, capsys):
    out = tmp_path / "view.json"
    assert main(["build", str(annotated), "-o", str(out)]) == 0
    doc = json.loads(out.read_text())
    assert doc["prs"][0]["hunk_count"] == 9
    assert doc["prs"][0]["files"][1]["hunks"][1]["rows"]


def test_build_to_stdout_is_valid_json(annotated, capsys):
    assert main(["build", str(annotated)]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["pr_count"] == 1


def test_show_renders_the_bundle_as_text(annotated, capsys):
    assert main(["show", str(annotated)]) == 0
    out = capsys.readouterr().out
    assert "psdata-23" in out
    assert "src/psdata/index.py" in out
    assert "index.py#h2" in out
    assert "ripple i1 → tests/test_batch_us009.py" in out


# --------------------------------------------------------------------------- #
# bare-id resolution — the skill drives every verb by id, never by path
# --------------------------------------------------------------------------- #


def test_a_bare_id_resolves_under_the_default_root(tmp_path, monkeypatch):
    """`ad validate psdata-23` run from a repo finds the review this tool filed for it."""
    root = tmp_path / ".ai" / "annotated-diff" / "bundles"
    write_annotations(build_bundle(root), clean_annotations())
    monkeypatch.chdir(tmp_path)

    assert main(["validate", "psdata-23"]) == 0


def test_a_bare_id_still_resolves_under_the_legacy_root(tmp_path, monkeypatch):
    write_annotations(build_bundle(tmp_path / "bundles"), clean_annotations())
    monkeypatch.chdir(tmp_path)

    assert main(["validate", "psdata-23"]) == 0


def test_ad_bundle_root_overrides_where_a_bare_id_is_looked_up(tmp_path, monkeypatch):
    write_annotations(build_bundle(tmp_path / "reviews"), clean_annotations())
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AD_BUNDLE_ROOT", "reviews")

    assert main(["validate", "psdata-23"]) == 0


def test_a_bare_id_that_misses_names_the_roots_it_looked_in(tmp_path, monkeypatch, capsys):
    """A bare id is cwd-relative, so `no such bundle` alone is unactionable — it does not
    say where the tool looked, and the reviewer re-runs it verbatim from the wrong cwd."""
    monkeypatch.chdir(tmp_path)

    assert main(["validate", "psdata-23"]) == 2
    err = capsys.readouterr().err
    assert ".ai/annotated-diff/bundles/" in err and "bundles/" in err


def test_serve_refuses_a_bundle_that_does_not_validate(bundle, capsys):
    """SCHEMA.md §7: `ad serve` refuses to run if `ad validate` would exit non-zero.

    The gate runs BEFORE the socket is bound, so a bundle with a hallucinated anchor never
    gets a port — it is not half-rendered with the bad anchor silently dropped. (The socket
    itself is exercised in `test_serve.py`.)"""
    doc = clean_annotations()
    doc["files"][0]["hunks"][0]["id"] = "h9"  # run_tests.sh has one hunk, h1
    write_annotations(bundle, doc)

    assert main(["serve", str(bundle)]) == 2
    err = capsys.readouterr().err
    assert "AD-302" in err and "did you mean" in err
    assert "refusing to serve" in err
