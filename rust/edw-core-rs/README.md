# `edw-accel` (`edw-core-rs` `0.3.0`)

Optional native Rust (`PyO3` `abi3-py312` + `rayon`) accelerator for `django-edw` and `edw-publisher` (see `INSTALL.md` in the repository root for general `django-edw` installation).

`django-edw` and `edw-publisher` remain 100% pure-Python `py3-none-any` wheels and automatically use `edw_accel` when installed, falling back transparently to the pure-Python implementation when `edw_accel` is absent.

## Key Accelerations

- **Dense SoA + Bitset DAG Ancestor Index (`TermICIndex`)**: Pre-sorts each node's ancestor list in descending `(round(IC, 12), level, term_id)` MICA rank order alongside dense `[u64; W]` ancestor bitmasks, resolving exact multi-parent DAG `MICA(q, c)` in the first matching bit test (~3 ns).
- **GIL-free Parallel Phase-2 Alignment & Cohort Matrix (`score_candidates_batch`, `score_cohort_topk_matrix`)**: Executes XOR/polarity conflict bitmask checks, `reduce_most_specific_terms`, greedy 1-to-1 Tversky-IC / Lin MICA slot alignment, routing broader coverage, and whole-cohort top-K nearest neighbors without holding the Python GIL.
- **In-Process IEEE-754 `float16` Vector Index & Cosine Engine (`Float16VectorIndex`, `batch_cosine_f16`)**: Keeps compact `u16` (`2 bytes × dim`) `KnowledgeChunk` embeddings in Rust heap memory across `/search/` and `⌘K` Hybrid RAG queries — eliminating 10–40 MB PostgreSQL TOAST `BYTEA` transfers per request — and computes parallel all-pairs semantic cross-link candidates (`top_crosslink_pairs`) across tens of thousands of articles.
- **Single-Pass Aho-Corasick HTML Auto-Linker (`SurfaceAutolinker`)**: Compiles 50,000+ live `Person`, `Page`, and `Publication` surface phrases into a compact Aho-Corasick DFA with an HTML forbidden-tag state machine (`<a>`, `<h1>..<h6>`, `<code>`, `<pre>`, `<script>`, `<style>`, `<button>`), scanning `rich_text` blocks in a single `O(text_len)` pass for `edw_publisher.gardener`.
