"""``ad serve`` — the shim between the browser and the bundle.

It is deliberately tiny and deliberately stdlib (`http.server`, nothing else). It does
**four** things and refuses to grow a fifth:

1. hands the browser the vendored client (`index.html`, `app.js`, `style.css`, `fonts/*`)
   from a **whitelist** — never a path join against a request string;
2. computes `view.json` **lazily on GET** by calling :func:`annotated_diff.view.build_view`,
   the one core/client boundary. The shim never parses a diff and never invents a field;
3. takes the reviewer's note on `POST /api/notes`, **validates the anchor first**
   (:func:`annotated_diff.schema.validate_anchor`), then appends it with the single
   `O_APPEND` + `fsync` primitive;
4. takes a retraction on `DELETE /api/notes/<id>` (an append-only tombstone — the log is
   never rewritten).

Three rules carry most of the weight:

**The served set is the router.** `payload.pr` is an untrusted string from a browser. It is
looked up in a dict of `{pr_id: bundle_dir}` built at startup (SCHEMA.md §1). It is never
joined onto a path, so `pr: "../../../etc"` is a 400, not a filesystem walk.

**The anchor is checked before the append, not after.** DESIGN.md#conceded-weakness: the
bundle has no write-time foreign keys, so this endpoint is where they live. A note anchored
to `h9` of a 2-hunk file is rejected 400 with the did-you-mean — never durably persisted
somewhere it can render nowhere and be found by nothing.

**A durable note is never reported as a failure.** The note is on disk (append + fsync)
*before* the response is composed, and the view is rebuilt only on the next GET. If
`annotations.json` is mid-`Write` by the agent and unparseable, `GET /view.json` degrades to
*the diff with no annotations plus a banner* — it does not 500. A reviewer must never be
told their note failed when it is already on disk (SCHEMA.md §4.1).
"""

from __future__ import annotations

import json
import re
import socket
import sys
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

from . import notes as notes_mod
from . import schema as schema_mod
from . import view as view_mod
from .ids import RefError, format_ref

__all__ = ["ServeError", "ServedSet", "make_server", "serve", "CLIENT_DIR"]

HOST = "127.0.0.1"
DEFAULT_PORT = 8765

#: The vendored client. The ONLY directory this process will ever read a byte of asset from.
CLIENT_DIR = Path(__file__).resolve().parents[2] / "clients" / "web"

#: The whitelist. A request path is a KEY in this table or it is a 404 — the request string
#: is never concatenated onto a directory. (`fonts/*` is the one wildcard, and it is bounded
#: by `_FONT_RE` plus a resolved-parent check; see `_font`.)
ASSETS: dict[str, str] = {
    "/": "index.html",
    "/index.html": "index.html",
    "/app.js": "app.js",
    "/style.css": "style.css",
}

_FONT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\.woff2$")

MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".woff2": "font/woff2",
}

SCOPES = ("pr", "file", "hunk")
MAX_BODY_BYTES = 64 * 1024
MAX_TEXT = 2000
MAX_AUTHOR = 64


class ServeError(Exception):
    """The shim cannot start (bad bundle, port in use)."""


# --------------------------------------------------------------------------- #
# the served set — the router, and the reason `pr` is never a path
# --------------------------------------------------------------------------- #


class ServedSet:
    """`{pr_id: bundle_dir}`, resolved once at startup.

    Routing a POST is a **dict lookup**. An unknown `pr` is a 400 with the served ids
    listed; it is never a `Path(bundle_root) / payload["pr"]`.
    """

    def __init__(self, bundle_dirs: list[Path | str]) -> None:
        self.by_id: dict[str, Path] = {}
        for d in bundle_dirs:
            p = Path(d)
            if not p.is_dir():
                raise ServeError(f"no such bundle: {p}")
            try:
                pr_id = schema_mod.load_skeleton(p).get("pr_id") or p.name
            except (OSError, json.JSONDecodeError) as exc:
                raise ServeError(f"{p}/skeleton.json is not readable: {exc}") from exc
            if pr_id in self.by_id:
                raise ServeError(f"two bundles both claim pr_id {pr_id!r}")
            self.by_id[pr_id] = p
        if not self.by_id:
            raise ServeError("serve needs at least one bundle")

    @property
    def dirs(self) -> list[Path]:
        return list(self.by_id.values())

    def resolve(self, pr: object) -> Path:
        """Route `payload.pr`. Raises `KeyError` — never touches the filesystem."""
        if not isinstance(pr, str) or pr not in self.by_id:
            raise KeyError(pr)
        return self.by_id[pr]

    def ids(self) -> str:
        return ", ".join(sorted(self.by_id))


# --------------------------------------------------------------------------- #
# GET /view.json — lazy, and degrading rather than 500ing
# --------------------------------------------------------------------------- #


def _annotation_banners(served: ServedSet) -> list[dict]:
    """A banner per bundle whose `annotations.json` will not parse.

    `build_view` already treats an unparseable document as *absent* (it renders the diff
    with no annotations), which is the right degrade — but silently. The reviewer is owed
    the reason, so we detect the same condition here and say it out loud.
    """
    banners = []
    for pr_id, d in served.by_id.items():
        p = d / "annotations.json"
        if not p.exists():
            continue
        try:
            json.loads(p.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            banners.append(
                {
                    "kind": "warn",
                    "pr": pr_id,
                    "text": (
                        f"{pr_id}: annotations.json is not readable right now "
                        f"({type(exc).__name__}) — showing the diff without annotations. "
                        f"Your notes are unaffected. If Claude Code is mid-write, reload."
                    ),
                }
            )
    return banners


def build_document(served: ServedSet) -> dict:
    """`build_view` over the served set, with the two degrade paths bolted on.

    NEVER raises: a `GET /view.json` that 500s while a note sits durably on disk is the one
    failure mode this endpoint is not allowed to have.
    """
    banners = _annotation_banners(served)
    try:
        doc = view_mod.build_view(served.dirs)
    except Exception as exc:  # noqa: BLE001 — a broken bundle must not take the page down
        prs = []
        for pr_id, d in served.by_id.items():
            try:
                prs.append(view_mod.build_pr_view(d))
            except Exception as inner:  # noqa: BLE001
                banners.append(
                    {
                        "kind": "error",
                        "pr": pr_id,
                        "text": f"{pr_id}: cannot be rendered — {inner}",
                    }
                )
        doc = {
            "schema_version": 1,
            "window": "window · unscoped",
            "generated_at": notes_mod.utc_now(),
            "pr_count": len(prs),
            "annotated_count": sum(1 for p in prs if p.get("note_count")),
            "prs": prs,
        }
        if not prs:
            banners.append({"kind": "error", "pr": None, "text": f"view: {exc}"})

    if banners:
        doc["banners"] = banners
        doc["degraded"] = True
    return doc


# --------------------------------------------------------------------------- #
# POST /api/notes — the return leg
# --------------------------------------------------------------------------- #


class _Rejected(Exception):
    """A 4xx with a message the reviewer can act on."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def _field(payload: dict, name: str) -> str | None:
    v = payload.get(name)
    if v is None or v == "":
        return None
    if not isinstance(v, str):
        raise _Rejected(400, f"'{name}' must be a string")
    return v


def _anchor(payload: dict) -> tuple[str, str | None, str | None]:
    """`(scope, path, hunk)` — normalized, so a `scope: pr` payload carrying a stray
    `hunk` cannot smuggle an anchor past the check below."""
    scope = payload.get("scope") or "pr"
    if scope not in SCOPES:
        raise _Rejected(400, f"scope must be one of {'|'.join(SCOPES)} (got {scope!r})")

    path = _field(payload, "path")
    hunk = _field(payload, "hunk")
    if scope == "pr":
        return "pr", None, None
    if not path:
        raise _Rejected(400, f"a {scope}-scoped note needs a 'path'")
    if scope == "file":
        return "file", path, None
    if not hunk:
        raise _Rejected(400, "a hunk-scoped note needs a 'hunk'")
    return "hunk", path, hunk


def _folded(bundle_dir: Path, pr_id: str, note_id: str) -> dict | None:
    """The note as **the core** renders it — read back out of `build_pr_view`, never
    re-shaped here. The client then splices exactly what a reload would have given it."""
    try:
        pr = view_mod.build_pr_view(bundle_dir)
    except Exception:  # noqa: BLE001 — the note is already on disk; a fold failure is not its problem
        return None
    for item in pr.get("thread") or []:
        if item.get("id") == note_id:
            return item
    return None


def post_note(served: ServedSet, payload: dict) -> dict:
    """Validate → append → fold. Raises `_Rejected` for every 4xx.

    The order is the contract (SCHEMA.md §4.1 + §7.4): the anchor is resolved against
    `skeleton.json` BEFORE a byte is written, and the note is `fsync`'d BEFORE the response
    is composed.
    """
    if not isinstance(payload, dict):
        raise _Rejected(400, "body must be a JSON object")

    # 1. ROUTE BY THE SERVED SET. `pr` is an untrusted string and stays one.
    try:
        bundle_dir = served.resolve(payload.get("pr"))
    except KeyError:
        raise _Rejected(
            400, f"unknown pr {payload.get('pr')!r} — this server serves: {served.ids()}"
        ) from None
    pr_id = payload["pr"]

    text = (_field(payload, "text") or "").strip()
    if not text:
        raise _Rejected(400, "refusing to append an empty note")
    if len(text) > MAX_TEXT:
        raise _Rejected(400, f"note is {len(text)} characters (maximum {MAX_TEXT})")
    author = (_field(payload, "author") or "")[:MAX_AUTHOR] or None

    scope, path, hunk = _anchor(payload)

    # 2. THE FOREIGN KEY. There is no write-time one, so it is enforced here or nowhere.
    err = schema_mod.validate_anchor(bundle_dir, path, hunk)
    if err:
        raise _Rejected(400, err)  # carries the AD-3xx did-you-mean verbatim

    try:
        ref = format_ref(pr_id, path, hunk)
    except RefError as exc:
        raise _Rejected(400, f"ERROR AD-201: {exc} is not a valid ref") from None

    # 3. THE APPEND. One O_APPEND + fsync. Never a read-modify-write.
    body_sha = schema_mod.stamp_body_sha(bundle_dir, path, hunk)
    try:
        note_id = notes_mod.add_note(
            bundle_dir, ref, text, body_sha=body_sha, author=author
        )
    except (OSError, ValueError) as exc:
        raise _Rejected(500, f"the note did not reach disk: {exc}") from None

    # 4. It is durable. Everything from here on is best-effort and must not un-save it.
    note = _folded(bundle_dir, pr_id, note_id) or {
        "id": note_id,
        "ref": ref,
        "scope": scope.upper(),
        "text": text,
        "author": author,
        "ts": notes_mod.utc_now(),
        "status": "open",
        "stale": False,
    }
    return {
        "note": note,
        "id": note["id"],
        "ref": note["ref"],
        "ts": note.get("ts"),
        "status": note.get("status", "open"),
    }


def delete_note(served: ServedSet, note_id: str) -> dict:
    """A tombstone, appended. The `add` line is never removed (SCHEMA.md §4.1)."""
    for pr_id, d in served.by_id.items():
        if any(n.id == note_id for n in notes_mod.fold(d)):
            try:
                notes_mod.delete_note(d, note_id)
            except (OSError, ValueError) as exc:
                raise _Rejected(500, f"the tombstone did not reach disk: {exc}") from None
            return {"ok": True, "id": note_id, "pr": pr_id}
    raise _Rejected(404, f"unknown note {note_id!r}")


# --------------------------------------------------------------------------- #
# the handler
# --------------------------------------------------------------------------- #


def _font(name: str) -> Path | None:
    """Resolve `fonts/<name>` — the one wildcard, and the only place traversal could hide.

    Three locks: the name must be a bare woff2 basename (`_FONT_RE` admits no `/`, no `.`
    segment, no `%2e%2e`), the resolved path's parent must BE the fonts directory, and the
    file must exist. `../../../etc/passwd`, `..%2fapp.js` and a symlink out of the tree all
    fail at least one.
    """
    if not _FONT_RE.match(name):
        return None
    root = (CLIENT_DIR / "fonts").resolve()
    p = (root / name).resolve()
    if p.parent != root or not p.is_file():
        return None
    return p


def _asset(path: str) -> Path | None:
    if ".." in path:
        return None
    if path in ASSETS:
        p = CLIENT_DIR / ASSETS[path]
        return p if p.is_file() else None
    if path.startswith("/fonts/"):
        return _font(path[len("/fonts/") :])
    return None


class _Handler(BaseHTTPRequestHandler):
    server_version = "ad-serve"
    sys_version = ""
    protocol_version = "HTTP/1.1"

    # -- plumbing ---------------------------------------------------------- #

    @property
    def served(self) -> ServedSet:
        return self.server.served  # type: ignore[attr-defined]

    def log_message(self, fmt, *args):  # noqa: A002
        if getattr(self.server, "quiet", False):
            return
        sys.stderr.write(f"  {self.address_string()} {fmt % args}\n")

    def _send(self, status: int, body: bytes, ctype: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        # The app is local-only and makes zero network calls; say so to the browser too.
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status: int, obj: dict) -> None:
        self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   MIME[".json"])

    def _error(self, status: int, message: str) -> None:
        self._json(status, {"error": message})

    def _read_body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise _Rejected(400, "bad Content-Length") from None
        if length <= 0:
            raise _Rejected(400, "empty request body")
        if length > MAX_BODY_BYTES:
            raise _Rejected(413, f"body is {length} bytes (maximum {MAX_BODY_BYTES})")
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise _Rejected(400, f"body is not JSON: {exc}") from None

    def _path(self) -> str:
        return unquote(urlparse(self.path).path)

    # -- verbs -------------------------------------------------------------- #

    def do_GET(self) -> None:  # noqa: N802
        path = self._path()

        if path == "/view.json":
            doc = build_document(self.served)
            self._send(
                HTTPStatus.OK,
                json.dumps(doc, ensure_ascii=False).encode("utf-8"),
                MIME[".json"],
            )
            return

        asset = _asset(path)
        if asset is None:
            self._error(HTTPStatus.NOT_FOUND, f"not found: {path}")
            return
        try:
            body = asset.read_bytes()
        except OSError as exc:
            self._error(HTTPStatus.NOT_FOUND, f"not readable: {exc}")
            return
        self._send(HTTPStatus.OK, body, MIME.get(asset.suffix, "application/octet-stream"))

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def do_POST(self) -> None:  # noqa: N802
        if self._path() != "/api/notes":
            self._error(HTTPStatus.NOT_FOUND, f"not found: {self._path()}")
            return
        try:
            result = post_note(self.served, self._read_body())
        except _Rejected as r:
            self._error(r.status, r.message)
            return
        self._json(HTTPStatus.CREATED, result)

    def do_DELETE(self) -> None:  # noqa: N802
        path = self._path()
        prefix = "/api/notes/"
        if not path.startswith(prefix) or "/" in path[len(prefix) :]:
            self._error(HTTPStatus.NOT_FOUND, f"not found: {path}")
            return
        try:
            self._json(HTTPStatus.OK, delete_note(self.served, path[len(prefix) :]))
        except _Rejected as r:
            self._error(r.status, r.message)


# --------------------------------------------------------------------------- #
# the server
# --------------------------------------------------------------------------- #


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, handler, served: ServedSet, quiet: bool = False) -> None:
        self.served = served
        self.quiet = quiet
        super().__init__(addr, handler)


def make_server(bundle_dirs: list[Path | str], port: int = 0, *, quiet: bool = False):
    """A bound-but-not-serving server on **127.0.0.1** (`port=0` → ephemeral, for tests).

    Loopback only, always. There is no flag to widen it: the bundle is the reviewer's
    unpublished judgment about someone else's code, and this process has no auth.
    """
    served = ServedSet(bundle_dirs)
    try:
        return _Server((HOST, port), _Handler, served, quiet=quiet)
    except OSError as exc:
        raise ServeError(f"cannot bind {HOST}:{port} — {exc}") from None


def serve(bundle_dirs: list[Path | str], port: int = DEFAULT_PORT) -> int:
    httpd = make_server(bundle_dirs, port)
    served: ServedSet = httpd.served  # type: ignore[attr-defined]
    url = f"http://{HOST}:{httpd.server_port}/"
    print(f"ad serve · {url}", file=sys.stderr)
    print(f"  serving {len(served.by_id)} bundle(s): {served.ids()}", file=sys.stderr)
    print(f"  client  {CLIENT_DIR}", file=sys.stderr)
    print("  ctrl-c to stop", file=sys.stderr)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nad serve · stopped", file=sys.stderr)
    finally:
        httpd.server_close()
    return 0


def run_in_thread(httpd) -> threading.Thread:
    """Test helper: `serve_forever` on a daemon thread."""
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    return t


def _unused_port() -> int:  # pragma: no cover — convenience only
    with socket.socket() as s:
        s.bind((HOST, 0))
        return s.getsockname()[1]
