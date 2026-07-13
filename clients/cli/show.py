#!/usr/bin/env python3
"""`ad`'s text client — the SAME PR, the SAME core, rendered as characters.

    uv run python clients/cli/show.py bundles/psdata-23 --no-color
    uv run python clients/cli/show.py bundles/psdata-23 --split

This file owns PIXELS AND KEYSTROKES ONLY. Everything structural — the typed diff rows,
the row-paired split projection, hunk ids, impact ids, refs, folded notes, flags, the
shape segments — is already computed by `annotated_diff.view.build_view` and is simply
printed here. There is no diff parsing in this file, no sign sniffing, no line-number
arithmetic: if a fact about the diff is not in the view model, the CORE grows a field.

Presentation (and only presentation) lives here: glyphs, gutter widths, column layout,
and ANSI color. The core emits NO colors (UI-SPEC §2.3), so the palette below is the
client's own — the terminal's answer to the web client's CSS tokens.

No server, no port, no daemon. It is a plain import of the core.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

# Running this file directly (`python clients/cli/show.py`) puts clients/cli/ on sys.path,
# not the project's src/. Make the core importable, then import it for real.
if __package__ in (None, ""):  # pragma: no cover - exercised by the `python show.py` path
    _SRC = Path(__file__).resolve().parents[2] / "src"
    if _SRC.is_dir() and str(_SRC) not in sys.path:
        sys.path.insert(0, str(_SRC))

from annotated_diff.view import build_view  # noqa: E402  <- THE core/client boundary

# --------------------------------------------------------------------------- #
# presentation: the palette. The client's business, and nothing but the client's.
# --------------------------------------------------------------------------- #

_ANSI = {
    "reset": "\x1b[0m",
    "bold": "\x1b[1m",
    "dim": "\x1b[2m",
    "muted": "\x1b[38;5;245m",
    "title": "\x1b[38;5;255m",
    "add": "\x1b[38;5;114m",
    "del": "\x1b[38;5;203m",
    "ctx": "\x1b[38;5;250m",
    "gutter": "\x1b[38;5;240m",
    "note": "\x1b[38;5;147m",
    "impact": "\x1b[38;5;180m",
    "risk": "\x1b[38;5;203m",
    "watch": "\x1b[38;5;222m",
    "ok": "\x1b[38;5;114m",
    "stale": "\x1b[38;5;208m",
    "rule": "\x1b[38;5;238m",
}

#: kind -> palette key. `kind` is the CORE's word for the row (view.py: ctx|add|del|change);
#: which color it gets is entirely ours.
_ROW_INK = {"ctx": "ctx", "add": "add", "del": "del", "change": "del"}
_FLAG_GLYPH = {"risk": "▲", "watch": "●", "ok": "✓"}


class Ink:
    """Colorizer. `enabled=False` makes every call the identity function."""

    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled

    def __call__(self, text: str, *keys: str) -> str:
        if not self.enabled or not keys:
            return text
        return "".join(_ANSI[k] for k in keys) + text + _ANSI["reset"]


def _pad(n: int | None, w: int = 4) -> str:
    """The line-number gutter. `None` is a filler side in a split row — never a number."""
    return ("" if n is None else str(n)).rjust(w)


def _clip(text: str, w: int) -> str:
    return text if len(text) <= w else text[: max(0, w - 1)] + "…"


# --------------------------------------------------------------------------- #
# the render. `doc` is build_view's output, verbatim.
# --------------------------------------------------------------------------- #


class Renderer:
    def __init__(self, ink: Ink, width: int, split: bool) -> None:
        self.ink = ink
        self.width = width
        self.split = split
        self.out: list[str] = []

    def line(self, text: str = "") -> None:
        self.out.append(text)

    def rule(self, ch: str = "─") -> None:
        self.line(self.ink(ch * self.width, "rule"))

    # -- header ------------------------------------------------------------- #

    def header(self, pr: dict) -> None:
        c = self.ink
        self.line(
            c(f"{pr['repo']}#{pr['number']}", "bold", "title")
            + c("  ·  ", "muted")
            + c(pr["title"], "bold")
        )
        st = pr["stats"]
        self.line(
            c(
                f"{pr['state']} · @{pr['author']} · ",
                "muted",
            )
            + c(f"+{st['additions']}", "add")
            + c(" / ", "muted")
            + c(f"−{st['deletions']}", "del")
            + c(
                f" · {st['files']} files · {pr['hunk_count']} hunks"
                f" · {pr['note_count']} notes",
                "muted",
            )
        )
        self.line(c(pr["url"], "dim"))
        self.shape_bar(pr["shape_segments"])
        for f in pr["flags"]:
            kind = f["kind"]
            glyph = _FLAG_GLYPH.get(kind, "•")
            self.line(
                c(f"  {glyph} {kind:<5}", kind if kind in _ANSI else "muted")
                + " "
                + c(f["label"], "bold")
            )
            if f["note"]:
                self.line(c(f"          {f['note']}", "muted"))
        self.line()
        if pr["summary"]:
            self.section("Summary")
            self.line(pr["summary"])
            self.line()
        if pr["intent"]:
            self.section("Intent")
            # Verbatim. Not reflowed, not indented, not re-rendered: it is the author's text.
            for ln in pr["intent"].splitlines():
                self.line(ln)
            self.line()
        self.notes(pr["pr_notes"], indent="")

    def section(self, label: str) -> None:
        self.line(self.ink(label.upper(), "bold", "muted"))

    def shape_bar(self, segments: list[dict]) -> None:
        """The shape bar, as characters. `pct` comes from the core; the blocks are ours."""
        cells = 32
        bar = ""
        for seg in segments:
            fill = round(seg["pct"] * cells / 100)
            bar += "█" * fill
        bar = bar[:cells].ljust(cells, "░")
        legend = " · ".join(seg["title"] for seg in segments)
        self.line(self.ink("  " + bar, "ctx") + "  " + self.ink(legend, "muted"))

    # -- notes -------------------------------------------------------------- #

    def notes(self, items: list[dict], indent: str) -> None:
        c = self.ink
        for n in items:
            head = f"{indent}✎ {n['scope'].lower()} note · {n['author'] or 'anon'} · {n['ts']}"
            tags = f" [{n['status']}]"
            if n["stale"]:
                tags += " [stale]"
            self.line(c(head, "note") + c(tags, "stale" if n["stale"] else "muted"))
            self.line(c(f"{indent}  ref: {n['ref']}", "dim"))
            for ln in n["text"].splitlines():
                self.line(f"{indent}  {ln}")
            if n["acted_note"]:
                self.line(c(f"{indent}  → {n['acted_note']}", "muted"))

    # -- files & hunks ------------------------------------------------------ #

    def file(self, f: dict) -> None:
        c = self.ink
        self.rule()
        renamed = f" (was {f['old_path']})" if f["old_path"] else ""
        self.line(
            c(f["path"], "bold", "title")
            + renamed
            + c(f"  {f['status']}  ", "muted")
            + c(f"+{f['additions']}", "add")
            + c(" / ", "muted")
            + c(f"−{f['deletions']}", "del")
        )
        if f["summary"]:
            for ln in f["summary"].splitlines():
                self.line("  " + ln)
        self.notes(f["notes"], indent="  ")
        if f["no_hunks"]:
            self.line(c("  (diff collapsed — no hunks in this bundle)", "muted"))
        for h in f["hunks"]:
            self.line()
            self.hunk(h)

    def hunk(self, h: dict) -> None:
        c = self.ink
        stale = c("  [stale]", "stale") if h["stale"] else ""
        self.line(
            c(f"  {h['header']}", "muted")
            + c(f"   ({h['ref_short']})", "dim")
            + stale
        )
        if h["note"]:
            for ln in h["note"].splitlines():
                self.line(c(f"  ▏{ln}", "note"))
        self.line()
        if self.split:
            self.split_body(h["rows"])
        else:
            self.unified_body(h["unified"])
        for imp in h["impacts"]:
            self.line()
            self.line(
                c(f"  ↳ {imp['impact_id']}", "impact", "bold")
                + c(f" → {imp['target']}", "impact")
            )
            for ln in imp["note"].splitlines():
                self.line(c(f"      {ln}", "muted"))
        if h["notes"]:
            self.line()
            self.notes(h["notes"], indent="  ")

    def unified_body(self, rows: list[dict]) -> None:
        """One row per body line. `kind`, `sign`, `old_n`, `new_n`, `text` — all from the core."""
        c = self.ink
        for r in rows:
            key = _ROW_INK[r["kind"]]
            gutter = c(f"  {_pad(r['old_n'])} {_pad(r['new_n'])} ", "gutter")
            sign = r["sign"].replace("\xa0", " ")  # NBSP is for HTML; a terminal wants a space
            body = _clip(f"{sign} {r['text']}", max(20, self.width - 12))
            self.line(gutter + c(body, key))
            if r["no_newline"]:
                self.line(c("             \\ No newline at end of file", "dim"))

    def split_body(self, rows: list[dict]) -> None:
        """The ROW-PAIRED split view. `rows` is the core's pairing — never re-paired here."""
        c = self.ink
        col = max(24, (self.width - 16) // 2)
        for r in rows:
            kind = r["kind"]
            old, new = r["old"], r["new"]
            old_ink = "del" if kind in ("del", "change") else "ctx"
            new_ink = "add" if kind in ("add", "change") else "ctx"
            left = _clip(old["text"], col).ljust(col) if old else " " * col
            right = _clip(new["text"], col).ljust(col) if new else " " * col
            self.line(
                c(f" {_pad(old['n'] if old else None)} ", "gutter")
                + c(left, old_ink if old else "dim")
                + c(" │ ", "rule")
                + c(f"{_pad(new['n'] if new else None)} ", "gutter")
                + c(right, new_ink if new else "dim")
            )

    # -- structure ---------------------------------------------------------- #

    def structure(self, pr: dict) -> None:
        rels = pr["graph"]["rels"]
        if not rels:
            return
        self.rule()
        self.section("Structure")
        for r in rels:
            arrow = "⇢" if r["dashed"] else "→"
            self.line(
                f"  {r['from_label']} {arrow} {r['to_label']}"
                + self.ink(f"   {r['label']}", "muted")
            )

    def impacts(self, pr: dict) -> None:
        if pr["impact_empty"]:
            return
        self.rule()
        self.section(f"Impacts ({len(pr['impacts'])})")
        for imp in pr["impacts"]:
            self.line(
                self.ink(f"  {imp['impact_id']}", "impact", "bold")
                + f" {imp['from_hunk_ref_short']} → {imp['target']}"
            )

    def pr(self, pr: dict) -> None:
        self.header(pr)
        for f in pr["files"]:
            self.file(f)
            self.line()
        self.impacts(pr)
        self.structure(pr)


def render(doc: dict, *, color: bool = False, width: int = 100, split: bool = False) -> str:
    r = Renderer(Ink(color), width, split)
    for i, pr in enumerate(doc["prs"]):
        if i:
            r.line()
        r.pr(pr)
    return "\n".join(r.out) + "\n"


# --------------------------------------------------------------------------- #
# entry point
# --------------------------------------------------------------------------- #


def _want_color(flag: str, stream) -> bool:
    if flag == "never":
        return False
    if flag == "always":
        return True
    # auto: a TTY, unless the terminal has told us not to.
    return stream.isatty() and not os.environ.get("NO_COLOR")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="ad-show",
        description="Render an annotated-diff bundle as text (no server, no port).",
    )
    p.add_argument("bundle", nargs="+", help="bundle directory (e.g. bundles/psdata-23)")
    p.add_argument("--split", action="store_true", help="row-paired split view (two columns)")
    p.add_argument("--no-color", action="store_true", help="never emit ANSI escapes")
    p.add_argument("--color", action="store_true", help="always emit ANSI escapes")
    p.add_argument("--width", type=int, default=0, help="output width (default: terminal)")
    return p


def main(argv: list[str] | None = None, stdout=None) -> int:
    args = build_parser().parse_args(argv)
    out = stdout or sys.stdout
    mode = "never" if args.no_color else "always" if args.color else "auto"
    width = args.width or shutil.get_terminal_size((100, 24)).columns
    doc = build_view([Path(b) for b in args.bundle])
    out.write(
        render(doc, color=_want_color(mode, out), width=max(60, width), split=args.split)
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
