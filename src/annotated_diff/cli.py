"""``ad`` — the command line.

Exit codes are the contract, not decoration (DESIGN.md: *a run that silently wrote
nothing must not look fine*):

======  ==========================================================================
  0     the verb did what it said
  1     the verb ran and the answer is NO — `validate` found an ERROR, `coverage`
        came in under `--fail-under`, `notes list --open --fail-if-any` found an
        open note
  2     the verb could not run at all — no bundle, unreadable skeleton, bad usage,
        an ingest that failed
======  ==========================================================================

`ad coverage --fail-under` and `ad notes list --open --fail-if-any` are the two gates
that make an unattended round trip fail loudly instead of no-op'ing.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import notes as notes_mod
from . import schema as schema_mod
from . import view as view_mod
from .ids import RefError, parse_ref

__all__ = ["main"]

EXIT_OK = 0
EXIT_NO = 1
EXIT_CANNOT_RUN = 2

#: Where reviews collect, relative to cwd, when nothing says otherwise. A review driven
#: from the repo under review lands beside it rather than in this tool's tree; `$AD_BUNDLE_ROOT`
#: overrides. `bundles/` stays a lookup root so the ids DESIGN.md and SCHEMA.md spell keep
#: resolving in this repo.
BUNDLE_ROOT = ".ai/annotated-diff/bundles"
LEGACY_ROOT = "bundles"


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #


def _default_root() -> Path:
    return Path(os.environ.get("AD_BUNDLE_ROOT") or BUNDLE_ROOT)


def _roots() -> list[Path]:
    """Where a bare bundle id is looked up, in order."""
    roots = [_default_root()]
    for extra in (Path(BUNDLE_ROOT), Path(LEGACY_ROOT)):
        if extra not in roots:
            roots.append(extra)
    return roots


def _bundle(path: str) -> Path:
    """Resolve a bundle by directory path *or* by bare bundle id.

    SCHEMA.md and DESIGN.md spell the verbs `ad validate psdata-23`, so a bare id is
    looked up under each root as well as taken as a literal path. A bare id that misses
    names the roots it missed in, because "no such bundle" with no cwd context is the
    kind of error a reviewer re-runs verbatim instead of fixing.
    """
    p = Path(path)
    if p.is_dir():
        return p
    if "/" not in path:
        for root in _roots():
            if (alt := root / path).is_dir():
                return alt
        looked = ", ".join(f"{r}/" for r in _roots())
        raise SystemExit(_fail(f"no such bundle: {path} (looked in {looked})"))
    raise SystemExit(_fail(f"no such bundle: {p}"))


def _fail(msg: str) -> int:
    print(f"ad: {msg}", file=sys.stderr)
    return EXIT_CANNOT_RUN


def _dump(obj) -> None:
    json.dump(obj, sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\n")


def _coverage(bundle_dir: Path) -> dict:
    """The silent-no-op gate (SCHEMA.md §7.5). Slots = 1 summary + file summaries +
    hunk notes; `missing` names each unfilled slot by its Ref."""
    skeleton = schema_mod.load_skeleton(bundle_dir)
    doc_path = bundle_dir / "annotations.json"
    doc = {}
    if doc_path.exists():
        try:
            doc = json.loads(doc_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            doc = {}

    pr_id = skeleton["pr_id"]
    ann_files = {
        f.get("path"): f for f in (doc.get("files") or []) if isinstance(f, dict)
    }

    missing: list[str] = []
    files_done = hunks_done = hunks_total = 0
    impacts = 0

    has_summary = bool((doc.get("summary") or "").strip())
    if not has_summary:
        missing.append(pr_id)

    sfiles = skeleton.get("files") or []
    for sf in sfiles:
        path = sf["path"]
        af = ann_files.get(path) or {}
        if (af.get("summary") or "").strip():
            files_done += 1
        else:
            missing.append(f"{pr_id}/{path}")
        ahunks = {
            h.get("id"): h for h in (af.get("hunks") or []) if isinstance(h, dict)
        }
        for sh in sf.get("hunks") or []:
            hunks_total += 1
            ah = ahunks.get(sh["id"]) or {}
            impacts += len(ah.get("impacts") or [])
            if (ah.get("note") or "").strip():
                hunks_done += 1
            else:
                missing.append(f"{pr_id}/{path}#{sh['id']}")

    total = 1 + len(sfiles) + hunks_total
    done = int(has_summary) + files_done + hunks_done
    pct = 100.0 * done / total if total else 100.0
    return {
        "pr_id": pr_id,
        "summary": has_summary,
        "files": f"{files_done}/{len(sfiles)}",
        "hunks": f"{hunks_done}/{hunks_total}",
        "impacts": impacts,
        "flags": len(doc.get("flags") or []),
        "graph_nodes": len(((doc.get("graph") or {}).get("nodes")) or []),
        "percent": round(pct, 1),
        "missing": missing,
    }


# --------------------------------------------------------------------------- #
# verbs
# --------------------------------------------------------------------------- #


def cmd_ingest(args) -> int:
    out = Path(args.out)
    args.repo = getattr(args, "repo_flag", None) or args.repo
    if getattr(args, "pr_flag", None) is not None:
        args.number = args.pr_flag
    try:
        if args.portfolio:
            from .ingest import portfolio

            bundle = portfolio.ingest(
                Path(args.portfolio), out, refresh=args.refresh
            )
        else:
            if not args.repo or args.number is None:
                return _fail("ingest needs <owner/repo> <number>, or --portfolio <dir>")
            from .ingest import gh

            bundle = gh.ingest(args.repo, args.number, out, refresh=args.refresh)
    except Exception as exc:  # IngestError, GhError, BundleExistsError, OSError
        return _fail(str(exc))

    skeleton = schema_mod.load_skeleton(bundle)
    print(
        f"{bundle} · {len(skeleton['files'])} files · "
        f"{sum(len(f['hunks']) for f in skeleton['files'])} hunks · "
        f"{skeleton['skeleton_sha']}"
    )
    return EXIT_OK


def cmd_validate(args) -> int:
    bundle = _bundle(args.bundle)
    report = schema_mod.validate_detail(bundle, from_doc=args.from_doc)
    for f in report.findings:
        print(f.message)
    print(report.summary_line(), file=sys.stderr)
    if report.fatal:
        return EXIT_CANNOT_RUN
    return EXIT_NO if report.errors else EXIT_OK


def cmd_coverage(args) -> int:
    bundle = _bundle(args.bundle)
    try:
        cov = _coverage(bundle)
    except (OSError, KeyError, json.JSONDecodeError) as exc:
        return _fail(f"cannot read {bundle}: {exc}")

    if args.json:
        _dump(cov)
    else:
        print(
            f"{{files: {cov['files']}, hunks: {cov['hunks']}, "
            f"impacts: {cov['impacts']}, missing: {cov['missing']}}}"
        )
        print(f"{cov['percent']}% annotated", file=sys.stderr)

    if args.fail_under is not None and cov["percent"] < args.fail_under:
        print(
            f"ad: coverage {cov['percent']}% is under --fail-under {args.fail_under} "
            f"({len(cov['missing'])} slots unfilled)",
            file=sys.stderr,
        )
        return EXIT_NO
    return EXIT_OK


def cmd_build(args) -> int:
    bundles = [_bundle(b) for b in args.bundles]
    doc = view_mod.build_view(bundles)
    if args.out:
        Path(args.out).write_text(
            json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        print(f"{args.out} · {doc['pr_count']} PRs", file=sys.stderr)
    else:
        _dump(doc)
    return EXIT_OK


def cmd_show(args) -> int:
    bundle = _bundle(args.bundle)
    doc = view_mod.build_view([bundle])
    if args.json:
        _dump(doc)
        return EXIT_OK

    pr = doc["prs"][0]
    print(f"{pr['id']} · {pr['title']}")
    print(f"  {pr['state']} · {pr['author']} · +{pr['stats']['additions']} "
          f"−{pr['stats']['deletions']} · {pr['stats']['files']} files · "
          f"{pr['hunk_count']} hunks")
    if pr["summary"]:
        print(f"  {pr['summary']}")
    for f in pr["flags"]:
        print(f"  [{f['kind']}] {f['label']} — {f['note']}")
    print()
    for f in pr["files"]:
        print(f"{f['path']} ({f['status']}, +{f['additions']} −{f['deletions']})")
        if f["summary"]:
            print(f"    {f['summary']}")
        if f["no_hunks"]:
            print(f"    diff collapsed · {f['additions']} additions, {f['deletions']} deletions")
        for h in f["hunks"]:
            mark = " [STALE]" if h["stale"] else ""
            print(f"  {h['ref_short']}  {h['header']}{mark}")
            if h["note"]:
                print(f"      note: {h['note']}")
            for imp in h["impacts"]:
                print(f"      ripple {imp['impact_id']} → {imp['target']}: {imp['note']}")
            for n in h["notes"]:
                print(f"      ✎ {n['status']}: {n['text']}")
        print()
    if pr["graph"]["rels"]:
        print("Structure")
        for r in pr["graph"]["rels"]:
            dash = " (dashed)" if r["dashed"] else ""
            print(f"  {r['from_label']} · {r['label']} · {r['to_label']}{dash}")
    return EXIT_OK


def _hunk_code(diff_bytes: bytes, sh: dict, path: str, hunk_id: str) -> str:
    """The hunk's diff text, sliced out of pr.diff — never duplicated into another file.

    `body_offset`/`body_len` are BYTE spans into pr.diff (SCHEMA.md §2.1), so the slice is
    taken on bytes and decoded after: slicing the decoded str would be off by one per
    non-ASCII character before the hunk. A skeleton minted before those fields existed
    falls back to re-parsing the diff.
    """
    off, ln = sh.get("body_offset"), sh.get("body_len")
    if isinstance(off, int) and isinstance(ln, int):
        return diff_bytes[off : off + ln].decode("utf-8")
    from .diff import parse_diff

    for f in parse_diff(diff_bytes.decode("utf-8")):
        if f.path == path:
            for h in f.hunks:
                if h.id == hunk_id:
                    return h.body
    return ""


def _join_for_agent(note: dict, diff_bytes: bytes, skeleton: dict) -> dict:
    """§4.5: pre-join the note to its code — but ONLY when body_sha still matches.
    Pre-joining a *drifted* anchor is worse than not pre-joining: it hands the agent
    confidently wrong code with no diff to doubt. So the join is on body_sha, never on
    the positional id, and a note that fails it is reported `stale` instead."""
    out = dict(note)
    ref = parse_ref(note["ref"])
    out["path"] = ref.path
    out["hunk_id"] = ref.hunk_id
    if not ref.hunk_id:
        return out

    sh = None
    for f in skeleton.get("files") or []:
        if f.get("path") == ref.path:
            for h in f.get("hunks") or []:
                if h.get("id") == ref.hunk_id:
                    sh = h
    if sh is None:
        out["stale"] = True
        out["reason"] = "anchor no longer exists in the skeleton"
        return out
    if note.get("body_sha") and note["body_sha"] != sh.get("body_sha"):
        out["stale"] = True
        out["reason"] = "body_sha no longer matches — the hunk moved or changed"
        return out

    out["stale"] = False
    out["header"] = sh.get("header")
    out["code"] = _hunk_code(diff_bytes, sh, ref.path, ref.hunk_id)
    return out


def cmd_notes_add(args) -> int:
    bundle = _bundle(args.bundle)
    text = args.text.strip()
    if not text:
        return _fail("refusing to append an empty note")

    err = schema_mod.validate_ref(bundle, args.ref)
    if err:
        print(err, file=sys.stderr)
        return EXIT_NO

    ref = parse_ref(args.ref)
    body_sha = schema_mod.stamp_body_sha(bundle, ref.path, ref.hunk_id)
    note_id = notes_mod.add_note(
        bundle, args.ref, text, body_sha=body_sha, author=args.author
    )
    print(note_id)
    return EXIT_OK


def cmd_notes_list(args) -> int:
    bundle = _bundle(args.bundle)
    folded = [n.to_dict() for n in notes_mod.fold(bundle)]
    if args.open:
        folded = [n for n in folded if n["status"] == "open"]

    if args.for_agent:
        skeleton = schema_mod.load_skeleton(bundle)
        diff_bytes = (bundle / "pr.diff").read_bytes()
        folded = [_join_for_agent(n, diff_bytes, skeleton) for n in folded]

    if args.json or args.for_agent:
        _dump(folded)
    else:
        for n in folded:
            stale = " [STALE]" if n.get("stale") else ""
            print(f"{n['id']} · {n['status']}{stale} · {n['ref']}")
            print(f"    {n['text']}")
            if n.get("acted_note"):
                print(f"    → {n['status']}: {n['acted_note']}")
        if not folded:
            print("no notes", file=sys.stderr)

    if args.fail_if_any and folded:
        print(f"ad: {len(folded)} note(s) still open", file=sys.stderr)
        return EXIT_NO
    return EXIT_OK


def cmd_notes_resolve(args) -> int:
    bundle = _bundle(args.bundle)
    known = {n.id for n in notes_mod.fold(bundle)}
    if args.note_id not in known:
        return _fail(f"unknown note {args.note_id!r}")
    notes_mod.resolve_note(bundle, args.note_id, args.action, args.text)
    print(f"{args.note_id} {args.action}")
    return EXIT_OK


def cmd_serve(args) -> int:
    """SCHEMA.md §7: `ad serve` refuses to run if `ad validate` would exit non-zero —
    a bundle whose anchors are already broken must not be silently half-rendered. `--force`
    is the deliberate override, and it says what it is overriding."""
    from . import serve as serve_mod

    bundles = [_bundle(b) for b in args.bundles]

    bad = False
    for b in bundles:
        report = schema_mod.validate_detail(b)
        for f in report.errors:
            print(f.message, file=sys.stderr)
        if report.fatal or report.errors:
            bad = True
    if bad and not args.force:
        return _fail(
            "refusing to serve a bundle that does not validate (SCHEMA.md §7). "
            "Fix it, or re-run with --force to serve it anyway."
        )

    try:
        return serve_mod.serve(bundles, port=args.port)
    except serve_mod.ServeError as exc:
        return _fail(str(exc))


# --------------------------------------------------------------------------- #
# parser
# --------------------------------------------------------------------------- #


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ad", description="annotated-diff")
    sub = p.add_subparsers(dest="cmd", required=True)

    ing = sub.add_parser("ingest", help="freeze one PR into a bundle (calls gh)")
    ing.add_argument("repo", nargs="?", help="owner/name")
    ing.add_argument("number", nargs="?", type=int)
    # DESIGN.md spells the verb `ad ingest --repo carbonscott/psdata --pr 23`; the
    # positional form is kept as the terse alias.
    ing.add_argument("--repo", dest="repo_flag", metavar="OWNER/NAME")
    ing.add_argument("--pr", dest="pr_flag", type=int, metavar="N")
    ing.add_argument("--portfolio", help="ingest from an offline portfolio PR dir instead")
    ing.add_argument("--out", default=str(_default_root()))
    ing.add_argument("--refresh", action="store_true")
    ing.set_defaults(func=cmd_ingest)

    val = sub.add_parser("validate", help="check a bundle against SCHEMA.md §7")
    val.add_argument("bundle")
    val.add_argument("--from", dest="from_doc", help="validate an external annotations doc")
    val.set_defaults(func=cmd_validate)

    cov = sub.add_parser("coverage", help="the silent-no-op gate")
    cov.add_argument("bundle")
    cov.add_argument("--fail-under", type=float)
    cov.add_argument("--json", action="store_true")
    cov.set_defaults(func=cmd_coverage)

    bld = sub.add_parser("build", help="emit the view document (the core/client boundary)")
    bld.add_argument("bundles", nargs="+")
    bld.add_argument("-o", "--out")
    bld.set_defaults(func=cmd_build)

    shw = sub.add_parser("show", help="render one bundle as text")
    shw.add_argument("bundle")
    shw.add_argument("--json", action="store_true")
    shw.set_defaults(func=cmd_show)

    srv = sub.add_parser("serve", help="serve the web client on 127.0.0.1 (stdlib only)")
    srv.add_argument("bundles", nargs="+")
    srv.add_argument("--port", type=int, default=8765)
    srv.add_argument(
        "--force", action="store_true", help="serve even if the bundle does not validate"
    )
    srv.set_defaults(func=cmd_serve)

    nts = sub.add_parser("notes", help="the reviewer's append-only log")
    nsub = nts.add_subparsers(dest="notes_cmd", required=True)

    na = nsub.add_parser("add")
    na.add_argument("bundle")
    na.add_argument("ref", help="psdata-23/src/psdata/index.py#h2")
    na.add_argument("text")
    na.add_argument("--author")
    na.set_defaults(func=cmd_notes_add)

    nl = nsub.add_parser("list")
    nl.add_argument("bundle")
    nl.add_argument("--open", action="store_true")
    nl.add_argument("--for-agent", action="store_true", dest="for_agent")
    nl.add_argument("--json", action="store_true")
    nl.add_argument("--fail-if-any", action="store_true", dest="fail_if_any")
    nl.set_defaults(func=cmd_notes_list)

    nr = nsub.add_parser("resolve")
    nr.add_argument("bundle")
    nr.add_argument("note_id")
    nr.add_argument("--action", choices=["acted", "dismissed"], default="acted")
    nr.add_argument("--text", default="")
    nr.set_defaults(func=cmd_notes_resolve)

    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except SystemExit as exc:  # _bundle() raises this with an exit code
        return int(exc.code or EXIT_CANNOT_RUN)
    except RefError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_NO
    except FileNotFoundError as exc:
        return _fail(str(exc))


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
