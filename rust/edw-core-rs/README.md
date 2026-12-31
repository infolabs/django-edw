# `edw-accel` (`edw-core-rs`)

Optional native Rust (`PyO3` `abi3-py312` + `rayon`) ontology DAG similarity and routing kernel for `django-edw` (see `INSTALL.md` in the repository root for general `django-edw` installation).

`django-edw` remains a 100% pure-Python `py3-none-any` wheel and automatically uses `edw_accel` when installed, falling back transparently to the pure-Python implementation when `edw_accel` is absent.

## Key Accelerations

- **Dense SoA + Bitset DAG Ancestor Index (`TermICIndex`)**: Pre-sorts each node's ancestor list in descending `(round(IC, 12), level, term_id)` MICA rank order alongside dense `[u64; W]` ancestor bitmasks, resolving exact multi-parent DAG `MICA(q, c)` in the first matching bit test (~3 ns).
- **GIL-free Parallel Phase-2 Alignment (`score_candidates_batch`)**: Executes XOR/polarity conflict bitmask checks, `reduce_most_specific_terms`, greedy 1-to-1 Tversky-IC / Lin MICA slot alignment, routing broader coverage, and axis-coverage scoring across candidate pools with `py.allow_threads` + `rayon`.
- **Whole-Cohort Top-K Similarity Matrix (`score_cohort_topk_matrix`)**: Computes multi-threaded top-K nearest neighbors across tens of thousands of entities in memory without holding the Python GIL.
