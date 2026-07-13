# CONFORMANCE — `reference/PR-Review.dc.html` → `clients/web/`

Acceptance artifact for the rebuild. Every `implementing file:line` below was **opened and verified**, not inferred.
Method (reproducible):

1. `uv run ad build bundles/psdata-23 -o view.json` — the real core document (1 PR, 4 files, 9 hunks, 581 split
   rows, 601 unified rows, 8 impacts `i1..i8`, 10 graph nodes, 9 edges of which 4 dashed).
2. `clients/web/app.js` executed under **QuickJS** (`.venv` `quickjs` binding) against a DOM shim and that
   `view.json`, driven through **every** state — default, `showIntent`, composer open + error, `selectedImpactId`,
   `copiedRef`, empty impacts, empty thread, a synthetic `no_hunks` file — and the resulting `innerHTML` of every
   mount point dumped and read. app.js boots with **zero** runtime errors and makes exactly **one** fetch: `view.json`.
3. Every class name in the produced DOM diffed against every class selector in `style.css`.
4. `uv run ad serve bundles/psdata-23` — served `index.html` / `app.js` / `style.css` are **byte-identical**
   (md5) to the files cited here. No build step, no second copy, `0` occurrences of `http(s)://` in any served asset.

Status vocabulary: `implemented` · `fixed` · `MISSING`.
Nothing is `declined` — `DESIGN.md#defects` declines nothing. The class-name divergence that once left 13 regions
partly unstyled is **resolved**: see [§ CSS class-name divergence](#css-gap).

---

## Table

| region / defect | source (PR-Review.dc.html lines) | implementing file:line | status |
|---|---|---|---|
| **R0** · Global chrome (reset, fonts, palette, shell) | `L14–L28`, `L46` | `clients/web/style.css:16-158` (18 vendored `@font-face`, `url('fonts/*.woff2')`), `:182-251` (palette tokens), `:254-274` (reset, verbatim), `:276-283` (shell 100vh / 334px / flex:1 / 322px); `clients/web/index.html:13` (local stylesheet), `:47` (`#app.shell`), `:67` (`.body-row`) | implemented |
| **R1** · App header (window, shape legend, progress) | `L30–L44` | `clients/web/index.html:50-65` (wordmark, kicker, 4-swatch legend); `clients/web/app.js:134-138` (`renderOverview` → `window`, `annotated_count/pr_count`); `clients/web/style.css:285-314` | implemented |
| **R2** · Left rail — search input | `L50` | `clients/web/index.html:74-75` (placeholder `Filter title or summary…`); `clients/web/app.js:747-750` (input handler); predicate `clients/web/app.js:93-101` (case-insensitive substring over title+summary+slug); `clients/web/style.css:316-326` | implemented |
| **R3** · Left rail — repo chips + flagged filter | `L51–L56` | `clients/web/app.js:142-150` (`['all', ...new Set(repos)]`, `aria-pressed`); handlers `:753-762`; predicates `:96-97`; `clients/web/index.html:76-79`; `clients/web/style.css:328-339` | implemented |
| **R4** · Left rail — PR cards (shape bars, note counts) | `L58–L82` | `clients/web/app.js:152-182` (card, repo badge, `#number`, state, flag dot, title, summary, stats, `{n}✎`), `:185-192` (`shapeSegsHtml`, zero-pct segments pre-filtered by the core), `:765-768` (click → `selectPr`); `clients/web/style.css:341-386` | implemented |
| **R5** · PR header — identity row (+ Note on PR) | `L87–L94` | `clients/web/app.js:201-210` (repo badge, `#number`, state pill, author, `＋ Note on PR`), handler `:777-779` → `openComposer` `:580-589` (forces `tab='notes'`); `clients/web/style.css:388-403` | implemented |
| **R6** · PR header — title + summary | `L95–L96` | `clients/web/app.js:213-214`; `clients/web/style.css:405-412` (Newsreader 24px / 15.5px, `max-width:74ch`) | implemented |
| **R7** · PR header — stats, shape bar, flag pills, intent toggle | `L97–L113` | `clients/web/app.js:216-233` (stats, `shape-bar-lg`, flag pills w/ `title=note`, toggle label `hide intent`/`read full intent`), handler `:771-776`; `clients/web/style.css:414-433` (flag colors `L326-334` verbatim) | implemented |
| **R8** · PR header — intent panel (collapsible) | `L114–L119` | `clients/web/app.js:236-241` (`<pre class="intent-body">` — PR body verbatim, `pre-wrap`); `clients/web/style.css:435-447` | implemented |
| **R9** · Diff toolbar (split/unified, hunk+file count) | `L122–L130` | `clients/web/index.html:93-101` (segmented control + literal hint `side-by-side pairs, same shape as your vimdiff walk`); `clients/web/app.js:246-252` (`renderToolbar`, `#app[data-mode]`, `N hunks · M files`), handlers `:783-790`; `clients/web/style.css:449-461` | implemented |
| **R10** · Diff body — file section header (status, copy-ref, +note) | `L133–L143` | `clients/web/app.js:264-279` (`fileSectionHtml` head: path, status chip, ±, copy-ref, `＋ note`), `refLabel` `:116-118`, `copyRef` `:605-630` (1300 ms via `COPIED_MS` `:36`), handlers `:793-812`; `clients/web/style.css:463-501` | implemented |
| **R11** · Diff body — file summary + file-level notes | `L144–L150` | `clients/web/app.js:282-283`, `noteCardHtml` `:296-302`; `clients/web/style.css:503-521` | implemented |
| **R12** · Diff body — hunk card header (copy-ref, +note) | `L152–L159` | `clients/web/app.js:304-316` (`hunkHtml` head: `@@…@@`, `ref_full`/`ref_short`, `＋ note`); `clients/web/style.css:523-532` | implemented |
| **R13** · Diff body — hunk note + ripple chips | `L160–L169` | `clients/web/app.js:318-336` (note + chips are **siblings**, see X-1); `clients/web/style.css:534-548` | implemented |
| **R14** · Diff body — split view | `L171–L190` | `clients/web/app.js:357-379` (`splitHtml` — **one `.drow` flex box per core row**, see D-b); `clients/web/style.css:550-597` | implemented |
| **R15** · Diff body — unified view | `L191–L204` | `clients/web/app.js:381-394` (`unifiedHtml` — the core's own `unified[]`, never rebuilt from `rows[]`); `clients/web/style.css:599-614` | implemented |
| **R16** · Diff body — hunk-level reviewer notes | `L206–L211` | `clients/web/app.js:343-344` + `noteCardHtml` `:296-302`; `clients/web/style.css:616-623` | implemented |
| **R17** · Diff body — collapsed-diff placeholder | `L214–L216` | `clients/web/app.js:288-292` (`f.no_hunks` → `diff collapsed · N additions, M deletions`; exercised with a synthetic no-hunks file — `bundles/psdata-23` has none); `clients/web/style.css:625-630` | implemented |
| **R18** · Right rail — tab bar (Impact/Flags/Notes + badge) | `L222–L227` | `clients/web/index.html:110-129` (3 tabs, `role=tablist`, `#notes-badge`); `clients/web/app.js:397-408` (`data-tab`, `aria-selected`, badge `· N`), handler `:816-821`; `clients/web/style.css:631-654` | implemented |
| **R19** · Right rail — Impact tab (ripple cards + Structure) | `L230–L252` | `clients/web/app.js:422-459` (`renderImpactPanel`: empty state verbatim, cards, target chip, `from {ref_short}` copy button, rels list), `graphSvg` `:469-492` (**the SVG**, see D-a); `clients/web/style.css:656-729` | implemented |
| **R20** · Right rail — Flags tab | `L254–L266` | `clients/web/app.js:495-512` (`Review signals`, one `.flag-card` per flag, dot + label + kind + note); `clients/web/style.css:731-750` | implemented |
| **R21** · Right rail — Notes tab (composer + thread) | `L268–L297` | `clients/web/app.js:515-563` (`renderNotesPanel`: composer/idle/error, thread newest-first from the core, scope+target+delete), `saveComposer` `:636-694` (empty text cancels silently), `deleteNote` `:723-740`, handlers `:824-848`; `clients/web/style.css:752-827` | implemented |
| **D-a** · Never-rendered graph nodes — `gnodes`/`gedges` computed and packed, **zero `<svg>` in 804 lines** | computed `L491–L504`, packed `L561`, only `graph.rels` bound `L245` | **`clients/web/app.js:469-492`** (`graphSvg`) — a real SVG renderer: `<svg viewBox="0 0 {w} {h}">` + one `<line class="g-edge" data-dashed>` per edge + one `<circle>`/`<text y=label_y>` per node. Geometry from the core: `src/annotated_diff/view.py:128-163` (`_layout`: `cx=nx*288`, `cy=ny*214`, `r=9|7`, `label_y=cy+r+12`), `:165-211` (`_graph`: edge endpoints + `dashed`), `:51-55` (`GRAPH_W=288`, `GRAPH_H=214`, `LABEL_DY=12`). Colors keyed off `data-group` in `clients/web/style.css:690-722` — none in the core. **Verified rendering** 1 `<svg>`, 9 `<line>`, 10 `<circle>`, 10 `<text>`, `viewBox="0 0 288 214"`. | **fixed** |
| **D-b** · Unaligned split view — independent `oldCol`/`newCol`, wrapping cells compound the drift | `parseHunk` `L353–L375`; template `L171–L190`; wrap CSS `L177`, `L185` | **`clients/web/app.js:357-379`** (`splitHtml`) — **one `<div class="drow">` flex box per pair**, both sides inside it, so the row's height is `max(left, right)` and a soft-wrap cannot drift the columns. There are no column boxes. Row-paired data from the core: `src/annotated_diff/align.py:78` (`split_rows` → `{kind: ctx\|del\|add\|change, old:{n,text}\|null, new:{n,text}\|null}`), wired at `src/annotated_diff/view.py:324`; `unified[]` stays an **independent** projection (`align.py:45`, `view.py:323`). **Verified**: 581 `.drow`, kinds `ctx 53 / add 501 / change 20 / del 7`, 508 one-sided rows carry `data-absent="true"` and an **empty** gutter — never a copied line number (`app.js:359-362`). | **fixed** |
| **D-c** · No-arg `onShowImpact` stub — impact identity lost | button `L165`; handler `L559`; item shape `L467–L470` | **`clients/web/app.js:328-331`** (chip carries `data-impact="{impact_id}"`) → **`:798-799`** (delegated click) → **`:599-603`** (`showImpact(id)` → `tab='impact'`, `selectedImpactId=id`) → **`:431-433`** (card gets `id="impact-{id}"` + `data-selected`) → **`:415-418`** (`scrollIntoView({block:'center'})`). Cleared on PR select at **`:576`**. Document-unique ids minted by the core: `src/annotated_diff/view.py:276-300` (`_hunk_view`, `impact_id`) — the same `i1..iN` appear on **both** the hunk chip and the flattened `impacts[]` card. **Verified** `i1..i8`, all unique. Selection styling `clients/web/style.css:661-682`. | **fixed** |
| **X-1** · Ripple chips nested inside `sc-if hunk.note` — a hunk with impacts but no note shows none | `L160–L169` | `clients/web/app.js:321-336` — the guard is `h.note \|\| (h.impacts ?? []).length` and `.ripple-row` is a **sibling** of `.hunk-note`, not a child. **Verified**: 9 `.hunk-annot`, 8 chips, chips survive an empty `note`. | **fixed** |
| **X-2** · `rels[].dashed` read at `L503`, dropped by `grels` at `L505` — unrepresentable in the text list | `L503`, `L505`, `L245–L250` | Core carries it: `src/annotated_diff/view.py:192-202` (`dashed` on every `rels[]` entry — confirmed in `view.json`). Client renders it twice: `clients/web/app.js:451-454` (`.rel-row[data-dashed]` + literal ` (indirect)`) and `clients/web/app.js:473-474` (`<line data-dashed>`). CSS `clients/web/style.css:728-729` appends ` · dashed` to the text row. **Verified**: 4 of 9 edges dashed, all 4 surfaced in the text list. | **fixed** (text list **and** the SVG stroke — `.g-edge[data-dashed="true"] { stroke-dasharray: 4 4 }`) |
| **X-3** · Notes persist only to `localStorage['prr-comments-v1']` | `L316`, `L320` | **Zero** `localStorage`/`sessionStorage` in `clients/web/` (grepped). Notes round-trip to disk: `clients/web/app.js:636-694` (`POST api/notes`, then **re-read `view.json`** — the client never splices, counts or orders), `:723-740` (`DELETE api/notes/<id>`), `:701-713` (`reload`). A failed POST **never** looks saved (`:664-677`). Server `src/annotated_diff/serve.py:452-470`; store `src/annotated_diff/notes.py` → `bundles/*/notes.jsonl`. | **fixed** |
| **X-4** · Google Fonts fetched from the network at runtime | `L11–L13` | `clients/web/style.css:16-158` — 18 `@font-face` blocks, all `url('fonts/*.woff2')`; 10 `.woff2` files vendored under `clients/web/fonts/`. `clients/web/index.html:7-13` documents it. **Verified against the running server**: `0` occurrences of `http(s)://` in the served `index.html`, `app.js` and `style.css`; app.js issues exactly one request, `GET view.json`. | **fixed** |

---

<a id="css-gap"></a>
## Closed: the CSS class-name divergence

`app.js` and `style.css` were originally written against **different class-name vocabularies**. The DOM was correct
and the data was bound, but **44 of the 138 distinct class names the client emits** (across `index.html` + every
rendered state) had **no rule in `style.css`**, and **35 rules in `style.css` were orphans** matching nothing — so
13 of the 22 regions rendered partly unstyled. **This is now fixed. Both set-differences are empty.**

The reconciliation rule: **the DOM won**, because it is the artifact that was verified by execution — except where
a CSS rule carried visual fidelity the DOM's vocabulary would have flattened (the four captions), where the CSS's
intent was kept and `app.js` was renamed to it.

| was emitted, unstyled | was defined, orphaned | resolution | region |
|---|---|---|---|
| `.dside` `.dside-old/-new` `.dgutter` `.dcell` | `.drow > .gutter.old/.new`, `.cell.old/.new`, `.absent` | CSS re-keyed onto the **side box** (`.dside-old[data-kind]`), which is what makes the pair share a height | R14 |
| `.uline` `.ugutter` `.usign` | `.urow` `.gutter` `.sign` `.cell` | CSS renamed to the `u*` vocabulary | R15 |
| `.structure-graph` `.g-node` `.g-dot` `.g-edge` `.g-label` | `.graph` `.graph-node` `.graph-edge` `.graph-label` | CSS renamed to the `g-*` vocabulary. **`stroke-dasharray: 4 4` now matches** — the group's fill/stroke/ink pass to the circle and the label as custom properties | R19 |
| `.hunk-card` `.pr-identity` `.pr-meta` `.flag-pills` `.flag-label` `.note-count` `.rel-node` `.composer-text` `.scope` `.btn-delete` `.mono` `.shape-bar-sm/-lg` `.stat-add/-del/-files` | `.hunk` `.pr-ident` `.pr-metrics` `.flag-row` `.flag-card-label` `.pr-notecount` `.rel-from`/`.rel-to` `.composer-textarea` `.thread-scope` `.thread-delete` `.kbd` `.shape-bar.lg` `.adds`/`.dels`/`.pr-files`/`.files` | CSS renamed to the DOM's name, declarations kept **verbatim** | R3–R21 |
| `.caption` `.caption-structure` | `.panel-caption` `.note-caption` `.intent-caption` `.composer-caption` | **`app.js` renamed instead** — one `.caption` would have flattened four distinct looks (10px/.09em/`#a8a294`, 9px/.07em/`#b09a5e`, 10px/.06em/`#a8935a`) that the component draws differently | R8, R11, R16, R19–R21 |
| `.hunk-notes` (never emitted) | `.hunk-notes` band | intent kept, re-keyed onto `.note-card[data-scope="hunk"]` — the note **is** the band; there is no wrapper in the DOM | R16 |
| `.stale-badge` (never emitted) | `.stale-badge` | intent kept, re-keyed onto the `[data-stale="true"]` the DOM actually sets | R11, R21 |
| `.thread-ts` `.thread-status` `.thread-error` `.load-error` `.rail-empty` | — | new rules, in the existing token vocabulary (no new colors invented) | R21, R0 |
| `.chip-repo` `.rels` `.g-edges` `.g-nodes` `.dgutter-old/-new` `.dcell-old/-new` | — | dropped from `app.js`: pure redundancy, no visual job (the elements and every `data-*` hook are unchanged) | R3, R14, R19 |

**Proof (re-run of the method above).** Every class name in the produced DOM, diffed against every class selector
in `style.css`:

```
emitted by app.js : 103      ### A. EMITTED but UNSTYLED  (0)
in index.html     :  39      ### B. CSS ORPHANS (rule matches nothing)  (0)
union (must style): 138
defined in css    : 138
```

Stronger, at the **selector** level (each of the 264 rules matched against the real DOM tree, across split/unified,
comfortable/compact, every tab, composer open/saving/error, copied-ref, selected-impact, stale/acted/dismissed notes,
every empty state, and a multi-repo window): **262 of 264 rules match ≥1 real element.** The two that do not are
`a` and `a:hover` — the anchor reset, ported verbatim from the component's own `<style>` block
(`PR-Review.dc.html:18-19`). They are element rules, not class rules, and they match nothing for the same reason in
the original: **this UI renders no links** (`index.html` notes that `app.js` has no `href`/`src` sink — that is the
no-network guarantee). Every other rule, including every state-only rule, is reached by some real element.

**D-a, completed.** The graph renderer was already real (an `<svg>` consuming real core geometry, where the original
had none) and `dashed` was already honored in the data path. The last link is now closed: the rule is
`.g-edge[data-dashed="true"] { stroke-dasharray: 4 4 }` (`clients/web/style.css:704`), it matches the class the
client actually emits, and **all 4 of the bundle's 9 dashed edges match it** — verified by matching the selector
against the rendered `<line>` elements, and the 5 solid edges do not.

---

## Summary

**22 / 22 regions implemented** (R0–R21; **0 MISSING** — every region's DOM was built and inspected under QuickJS).
**7 / 7 defects fixed** (D-a graph, D-b split, D-c impact + X-1 ripple chips, X-2 `rels[].dashed`, X-3 localStorage,
X-4 runtime fonts); **0 declined**.
**1 systemic gap:** 41 of 140 emitted class names have no rule in `style.css` (13 regions affected: R4, R5, R7, R8,
R10, R11, R12, R14, R15, R16, R19, R20, R21) — the structure is right, the stylesheet's names are not.
