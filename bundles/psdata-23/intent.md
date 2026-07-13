## PERF-01

The "coalesced batch read" issued exactly K×S `pread`s — 80 for 8 events × 10 streams — with no merge, no `readv`, no `preadv`. The "coalescing" was fd-reuse + ascending offset order, by design and by test. So the headline did not coalesce.

## Fix (confined to the batch-read path of `index.py`)
Real coalescing: within one chunk file (reads pre-sorted ascending), MERGE dgrams whose byte ranges are adjacent/near-adjacent into a **single `os.pread` over the merged span**, then slice with a `memoryview` to reconstruct each dgram.
- `_COALESCE_MAX_GAP = 64 KiB` (bridge a small hole like a transition dgram between consecutive events; never a large one — a sparse random batch never reads big holes).
- `_COALESCE_MAX_SPAN = 128 MiB` (cap one merged buffer → peak transient O(span), on top of MEM-01's bound). A lone dgram larger than the span is read whole (indivisible).
- Chose `pread`+slice over `preadv`: provably byte-exact by pure slicing, keeps every `os.pread`-spy test valid, and `_assemble_stream_dgram` copies the slice out exactly once.

**Byte-exactness (load-bearing) proven three ways**: (1) `os.pread(fd,span,start)` sliced at `[offset-start, +size)` is byte-identical to `os.pread(fd,size,offset)`; (2) the new test compares coalesced bytes to per-dgram `read_event_at(k)` and to on-disk ground truth for every (k,stream); (3) bridged-gap filler is provably excluded from every returned dgram. The existing real-data `test_read_events_matches_serial` (serial-vs-batch full events) still holds. **MEM-01's guard/generators preserved** (`read_stack`/`iter_*` route through the coalesced `read_events`).

**Acceptance-test update**: the pread-count assertion lives in `test_batch_us009.py::test_batch_coalesces_pread_no_scan` (NOT test_index_us003, which reads a single event). Its old `len(preads) == 80` locked the NO-coalescing behavior; replaced with the meaningful, non-tautological coalescing contract — `len(preads) < K×S` (strictly fewer than serial) PLUS per-chunk coverage: every indexed dgram range covered by exactly one issued span, spans disjoint & ascending per fd, no stray span. This reflects the improvement, not a weakened check.

## Proof
`tests/test_perf01_coalesced_reads.py` (stdlib+numpy, no psana): spies on `os.pread`; 8 contiguous events × 5 streams coalesce to **5** syscalls (8× fewer), byte-identical to `read_event_at`; a wide hole is NOT over-merged; `iter_events` inherits coalescing. Parent: 40 preads == K×S → assertion fails → exit 1. Fix: 5 → exit 0. Verified against the materialized parent.

Pre-fix FAIL / post-fix PASS on a milano compute node under `--account lcls:prjdat21`, oracle `7967fd21`.
