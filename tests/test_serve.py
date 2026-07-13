"""`ad serve` — the shim, exercised over a real socket.

The server runs in-process on an ephemeral 127.0.0.1 port; the tests talk to it with
`urllib` (test-side ONLY — the app itself imports no HTTP client, and `test_no_http_client`
proves it).

The two claims worth the socket:

* a 201 means the line is **in notes.jsonl on disk** — asserted by reading the file, not by
  trusting the response body;
* a rejected anchor means the file **did not grow** — a note that can never render must not
  be durably persisted (DESIGN.md#conceded-weakness).
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from annotated_diff import serve as serve_mod
from annotated_diff.ids import format_note_key
from tests._bundle import build_bundle


# --------------------------------------------------------------------------- #
# fixtures
# --------------------------------------------------------------------------- #


@pytest.fixture
def bundle(tmp_path: Path) -> Path:
    return build_bundle(tmp_path, "psdata-23")


@pytest.fixture
def base(bundle: Path):
    httpd = serve_mod.make_server([bundle], port=0, quiet=True)
    serve_mod.run_in_thread(httpd)
    yield f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()
    httpd.server_close()


def notes_lines(bundle: Path) -> list[dict]:
    p = bundle / "notes.jsonl"
    if not p.exists():
        return []
    return [json.loads(ln) for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]


def _request(method: str, url: str, payload=None):
    """-> (status, body). A 4xx is a RESULT here, not an exception."""
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data:
        req.add_header("content-type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, {"raw": raw.decode("utf-8", "replace")}


def GET(url):
    return _request("GET", url)


def POST(url, payload):
    return _request("POST", url, payload)


def _first_anchor(bundle: Path) -> tuple[str, str]:
    """A (path, hunk_id) that really exists — read from the skeleton, never guessed."""
    sk = json.loads((bundle / "skeleton.json").read_text())
    f = sk["files"][0]
    return f["path"], f["hunks"][0]["id"]


# --------------------------------------------------------------------------- #
# GET /view.json
# --------------------------------------------------------------------------- #


def test_get_view_json(base, bundle):
    status, doc = GET(f"{base}/view.json")
    assert status == 200
    assert doc["prs"], "the view document must carry the served PR"
    assert doc["prs"][0]["id"] == "psdata-23"
    assert doc["pr_count"] == 1
    # it is the CORE's document, not a re-derivation
    assert "unified" in doc["prs"][0]["files"][0]["hunks"][0]


def test_view_json_is_lazy(base, bundle):
    """No note in the doc, then a note on disk, then the note in the doc — with no rebuild
    command in between. The GET is what computes it."""
    _, before = GET(f"{base}/view.json")
    assert before["prs"][0]["note_count"] == 0

    path, hunk = _first_anchor(bundle)
    status, _ = POST(
        f"{base}/api/notes",
        {"pr": "psdata-23", "scope": "hunk", "path": path, "hunk": hunk, "text": "lazy"},
    )
    assert status == 201

    _, after = GET(f"{base}/view.json")
    assert after["prs"][0]["note_count"] == 1


def test_malformed_annotations_degrade_to_a_banner_not_a_500(base, bundle):
    """The agent is mid-`Write`. The reviewer gets the diff and a banner — never a 500, and
    never a saved note reported as failed."""
    (bundle / "annotations.json").write_text('{"summary": "half-writ')

    status, doc = GET(f"{base}/view.json")
    assert status == 200
    assert doc["degraded"] is True
    assert any("annotations.json" in b["text"] for b in doc["banners"])
    assert doc["prs"][0]["files"], "the DIFF still renders — only the judgment is missing"

    # and a note still saves while the document is broken
    path, hunk = _first_anchor(bundle)
    status, body = POST(
        f"{base}/api/notes",
        {"pr": "psdata-23", "scope": "hunk", "path": path, "hunk": hunk, "text": "mid-write"},
    )
    assert status == 201
    assert [n["text"] for n in notes_lines(bundle)] == ["mid-write"]


# --------------------------------------------------------------------------- #
# POST /api/notes — the happy path ends ON DISK
# --------------------------------------------------------------------------- #


def test_post_hunk_note_lands_in_notes_jsonl_on_disk(base, bundle):
    path, hunk = _first_anchor(bundle)
    status, body = POST(
        f"{base}/api/notes",
        {
            "pr": "psdata-23",
            "scope": "hunk",
            "path": path,
            "hunk": hunk,
            "text": "this pread is still inside the loop",
        },
    )
    assert status == 201
    assert body["status"] == "open"
    assert body["ts"] and body["id"]
    assert body["ref"] == f"psdata-23/{path}#{hunk}"
    # the note comes back in the CORE's shape — the client splices exactly what a reload
    # would have handed it, so the key is `ids.format_note_key`'s, not one invented here.
    assert body["note"]["note_key"] == format_note_key("psdata-23", path, hunk)
    assert body["note"]["scope"] == "HUNK"

    # THE CLAIM: it is on disk, in the append-only log, as one line.
    lines = notes_lines(bundle)
    assert len(lines) == 1
    ev = lines[0]
    assert ev["op"] == "add"
    assert ev["note_id"] == body["id"]
    assert ev["ref"] == f"psdata-23/{path}#{hunk}"
    assert ev["text"] == "this pread is still inside the loop"
    assert ev["body_sha"], "core stamps body_sha; a drifted anchor must be detectable later"


def test_pr_and_file_scoped_notes(base, bundle):
    path, _ = _first_anchor(bundle)
    assert POST(f"{base}/api/notes", {"pr": "psdata-23", "scope": "pr", "text": "ship it"})[0] == 201
    assert POST(
        f"{base}/api/notes",
        {"pr": "psdata-23", "scope": "file", "path": path, "text": "file note"},
    )[0] == 201

    refs = [e["ref"] for e in notes_lines(bundle)]
    assert refs == ["psdata-23", f"psdata-23/{path}"]


def test_appends_never_rewrite(base, bundle):
    """Three notes, three lines, first line unchanged. The log is append-only."""
    for i in range(3):
        POST(f"{base}/api/notes", {"pr": "psdata-23", "scope": "pr", "text": f"n{i}"})
    lines = notes_lines(bundle)
    assert [ln["text"] for ln in lines] == ["n0", "n1", "n2"]


# --------------------------------------------------------------------------- #
# POST /api/notes — the anchor is a foreign key, enforced HERE or nowhere
# --------------------------------------------------------------------------- #


def test_note_on_a_nonexistent_hunk_is_400_with_did_you_mean_and_does_not_grow_the_log(
    base, bundle
):
    path, _ = _first_anchor(bundle)
    status, body = POST(
        f"{base}/api/notes",
        {"pr": "psdata-23", "scope": "hunk", "path": path, "hunk": "h9", "text": "nope"},
    )
    assert status == 400
    assert "AD-302" in body["error"]
    assert "no such hunk h9" in body["error"]
    assert "did you mean" in body["error"]

    # THE CLAIM: nothing was persisted. A note that can render nowhere is not written.
    assert notes_lines(bundle) == []
    assert not (bundle / "notes.jsonl").exists()


def test_note_on_a_nonexistent_file_is_rejected(base, bundle):
    status, body = POST(
        f"{base}/api/notes",
        {"pr": "psdata-23", "scope": "file", "path": "src/nope.py", "text": "x"},
    )
    assert status == 400
    assert "AD-301" in body["error"]
    assert notes_lines(bundle) == []


def test_empty_note_is_rejected(base, bundle):
    status, body = POST(f"{base}/api/notes", {"pr": "psdata-23", "scope": "pr", "text": "   "})
    assert status == 400
    assert "empty" in body["error"]
    assert notes_lines(bundle) == []


def test_hunk_scope_without_a_hunk_is_rejected(base, bundle):
    path, _ = _first_anchor(bundle)
    status, _ = POST(
        f"{base}/api/notes", {"pr": "psdata-23", "scope": "hunk", "path": path, "text": "x"}
    )
    assert status == 400
    assert notes_lines(bundle) == []


def test_pr_scope_cannot_smuggle_an_anchor(base, bundle):
    """A `scope: pr` payload carrying a bogus hunk is normalized to a PR ref — the stray
    field can neither be persisted nor sneak past the anchor check."""
    status, body = POST(
        f"{base}/api/notes",
        {"pr": "psdata-23", "scope": "pr", "path": "../etc", "hunk": "h9", "text": "x"},
    )
    assert status == 201
    assert [e["ref"] for e in notes_lines(bundle)] == ["psdata-23"]


# --------------------------------------------------------------------------- #
# the two traversal holes
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "pr",
    [
        "../../../etc",
        "../psdata-23",
        "/etc/passwd",
        "psdata-23/../psdata-23",
        "psdata-24",
        "",
        None,
        123,
    ],
)
def test_post_with_a_traversing_or_unknown_pr_is_rejected(base, bundle, pr):
    """`pr` is routed by a DICT LOOKUP against the served set (SCHEMA.md §1). It is never
    joined onto a path, so there is no traversal to attempt."""
    status, body = POST(
        f"{base}/api/notes", {"pr": pr, "scope": "pr", "text": "traversal"}
    )
    assert status == 400
    assert "unknown pr" in body["error"]
    assert notes_lines(bundle) == []


@pytest.mark.parametrize(
    "path",
    [
        "/../../../../etc/passwd",
        "/fonts/../../../../etc/passwd",
        "/fonts/../app.js",
        "/fonts/%2e%2e%2fapp.js",
        "/../src/annotated_diff/serve.py",
        "/annotations.json",
        "/bundles/psdata-23/pr.diff",
        "/etc/passwd",
        "/app.js/../../../etc/passwd",
    ],
)
def test_get_traversal_is_rejected(base, path):
    """Assets are served from a WHITELIST — the request string is never concatenated onto a
    directory, so nothing outside `clients/web/` is reachable."""
    status, body = _request("GET", f"{base}{path}")
    assert status == 404, f"{path} must not be served (got {status})"
    assert "root:" not in json.dumps(body)


def test_whitelisted_assets_are_served_with_the_right_mime(base):
    for path, ctype in [
        ("/", "text/html"),
        ("/app.js", "text/javascript"),
        ("/style.css", "text/css"),
    ]:
        req = urllib.request.Request(f"{base}{path}")
        with urllib.request.urlopen(req, timeout=10) as r:
            assert r.status == 200
            assert ctype in r.headers["Content-Type"]
            assert r.read()


def test_fonts_are_served_as_font_woff2(base):
    fonts = sorted((serve_mod.CLIENT_DIR / "fonts").glob("*.woff2"))
    assert fonts, "the client must vendor its fonts — the app makes zero network calls"
    with urllib.request.urlopen(f"{base}/fonts/{fonts[0].name}", timeout=10) as r:
        assert r.status == 200
        assert r.headers["Content-Type"] == "font/woff2"
        assert r.read()[:4] == b"wOF2"


# --------------------------------------------------------------------------- #
# DELETE — a tombstone, not a rewrite
# --------------------------------------------------------------------------- #


def test_delete_appends_a_tombstone_and_keeps_the_add(base, bundle):
    _, body = POST(f"{base}/api/notes", {"pr": "psdata-23", "scope": "pr", "text": "oops"})
    note_id = body["id"]

    status, _ = _request("DELETE", f"{base}/api/notes/{note_id}")
    assert status == 200

    ops = [e["op"] for e in notes_lines(bundle)]
    assert ops == ["add", "delete"], "the add line is NEVER removed"

    _, doc = GET(f"{base}/view.json")
    assert doc["prs"][0]["note_count"] == 0, "but the fold drops it from the view"


def test_delete_of_an_unknown_note_is_404(base, bundle):
    status, _ = _request("DELETE", f"{base}/api/notes/n_nope")
    assert status == 404
    assert notes_lines(bundle) == []


# --------------------------------------------------------------------------- #
# the hard constraints
# --------------------------------------------------------------------------- #


def test_binds_loopback_only(bundle):
    httpd = serve_mod.make_server([bundle], port=0, quiet=True)
    try:
        assert httpd.server_address[0] == "127.0.0.1"
    finally:
        httpd.server_close()


def test_serve_refuses_an_unknown_bundle(tmp_path):
    with pytest.raises(serve_mod.ServeError):
        serve_mod.make_server([tmp_path / "nope"], port=0)


def test_no_http_client(bundle):
    """The app must not even IMPORT an HTTP client library (stdlib `http.server` only)."""
    src = (Path(serve_mod.__file__)).read_text()
    for banned in ("requests", "httpx", "urllib.request", "fastapi", "uvicorn", "flask"):
        assert banned not in src, f"serve.py must not use {banned}"


def test_served_assets_make_zero_network_calls(base):
    """done_when #7: grep the SERVED bytes for an absolute URL. There must be none."""
    for path in ("/", "/app.js", "/style.css"):
        with urllib.request.urlopen(f"{base}{path}", timeout=10) as r:
            body = r.read().decode("utf-8")
        assert "http://" not in body and "https://" not in body, f"{path} reaches the network"
