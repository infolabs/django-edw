//! IEEE-754 float16 vector index and GIL-free cosine similarity engine for `edw.knowledge`.
//!
//! Eliminates per-query 10-40 MB PostgreSQL TOAST `BYTEA` transfers and `float16 -> float32`
//! matrix copies during `/search/`, `⌘K` Hybrid RAG retrieval, and portal-wide semantic
//! cross-linking (`find_semantic_crosslink_candidates`).

use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyList};
use rayon::prelude::*;
use std::collections::{HashMap, HashSet};

const MAX_DIRECT_CHUNK_ID: i64 = 5_000_000;

/// Exact IEEE-754 binary16 (`u16` little-endian bits) to `f32` conversion
/// handling normal numbers, ±0, subnormals, ±Inf, and NaN identically to NumPy `float16 -> float32`.
#[inline(always)]
pub fn f16_bits_to_f32(h: u16) -> f32 {
    let sign = ((h as u32) & 0x8000) << 16;
    let exp = ((h as u32) >> 10) & 0x1f;
    let mant = (h as u32) & 0x03ff;
    let bits = if exp == 0 {
        if mant == 0 {
            sign
        } else {
            let shift = mant.leading_zeros() - 21;
            let norm_mant = (mant << shift) & 0x03ff;
            let norm_exp = 113 - shift;
            sign | (norm_exp << 23) | (norm_mant << 13)
        }
    } else if exp == 31 {
        sign | 0x7f80_0000 | (mant << 13)
    } else {
        sign | ((exp + 112) << 23) | (mant << 13)
    };
    f32::from_bits(bits)
}

#[inline]
pub fn unpack_f16_bytes_to_f32(raw: &[u8], dim: usize) -> Option<Vec<f32>> {
    if dim == 0 || raw.len() != dim * 2 {
        return None;
    }
    let mut out = Vec::with_capacity(dim);
    for chunk in raw.chunks_exact(2) {
        let bits = u16::from_le_bytes([chunk[0], chunk[1]]);
        out.push(f16_bits_to_f32(bits));
    }
    Some(out)
}

#[inline]
pub fn unpack_f16_bytes_to_u16(raw: &[u8], dim: usize) -> Option<Vec<u16>> {
    if dim == 0 || raw.len() != dim * 2 {
        return None;
    }
    let mut out = Vec::with_capacity(dim);
    for chunk in raw.chunks_exact(2) {
        out.push(u16::from_le_bytes([chunk[0], chunk[1]]));
    }
    Some(out)
}

/// 8-way unrolled dot product between packed `u16` (`f16`) row and unpacked `f32` query.
/// Unrolling breaks loop-carried dependency chains so LLVM auto-vectorizes across NEON / AVX2.
#[inline]
pub fn dot_u16_f32(row_u16: &[u16], q_f32: &[f32]) -> f32 {
    debug_assert_eq!(row_u16.len(), q_f32.len());
    let n = q_f32.len();
    let blocks = n / 8;
    let mut acc0 = 0.0f32;
    let mut acc1 = 0.0f32;
    let mut acc2 = 0.0f32;
    let mut acc3 = 0.0f32;

    for b in 0..blocks {
        let base = b * 8;
        acc0 += f16_bits_to_f32(row_u16[base]) * q_f32[base]
            + f16_bits_to_f32(row_u16[base + 1]) * q_f32[base + 1];
        acc1 += f16_bits_to_f32(row_u16[base + 2]) * q_f32[base + 2]
            + f16_bits_to_f32(row_u16[base + 3]) * q_f32[base + 3];
        acc2 += f16_bits_to_f32(row_u16[base + 4]) * q_f32[base + 4]
            + f16_bits_to_f32(row_u16[base + 5]) * q_f32[base + 5];
        acc3 += f16_bits_to_f32(row_u16[base + 6]) * q_f32[base + 6]
            + f16_bits_to_f32(row_u16[base + 7]) * q_f32[base + 7];
    }

    let mut rem_acc = 0.0f32;
    for i in (blocks * 8)..n {
        rem_acc += f16_bits_to_f32(row_u16[i]) * q_f32[i];
    }
    (acc0 + acc1) + (acc2 + acc3) + rem_acc
}

#[inline]
pub fn dot_f16_bytes_f32(raw_bytes: &[u8], q_f32: &[f32]) -> f32 {
    let n = q_f32.len();
    if raw_bytes.len() != n * 2 {
        return 0.0;
    }
    let blocks = n / 4;
    let mut acc0 = 0.0f32;
    let mut acc1 = 0.0f32;
    let mut acc2 = 0.0f32;
    let mut acc3 = 0.0f32;

    for b in 0..blocks {
        let idx = b * 4;
        let byte_base = idx * 2;
        let h0 = u16::from_le_bytes([raw_bytes[byte_base], raw_bytes[byte_base + 1]]);
        let h1 = u16::from_le_bytes([raw_bytes[byte_base + 2], raw_bytes[byte_base + 3]]);
        let h2 = u16::from_le_bytes([raw_bytes[byte_base + 4], raw_bytes[byte_base + 5]]);
        let h3 = u16::from_le_bytes([raw_bytes[byte_base + 6], raw_bytes[byte_base + 7]]);
        acc0 += f16_bits_to_f32(h0) * q_f32[idx];
        acc1 += f16_bits_to_f32(h1) * q_f32[idx + 1];
        acc2 += f16_bits_to_f32(h2) * q_f32[idx + 2];
        acc3 += f16_bits_to_f32(h3) * q_f32[idx + 3];
    }

    let mut rem = 0.0f32;
    for i in (blocks * 4)..n {
        let h = u16::from_le_bytes([raw_bytes[i * 2], raw_bytes[i * 2 + 1]]);
        rem += f16_bits_to_f32(h) * q_f32[i];
    }
    (acc0 + acc1) + (acc2 + acc3) + rem
}

#[inline]
pub fn dot_f32_f32(a: &[f32], b: &[f32]) -> f32 {
    debug_assert_eq!(a.len(), b.len());
    let n = a.len();
    let blocks = n / 8;
    let mut acc0 = 0.0f32;
    let mut acc1 = 0.0f32;
    let mut acc2 = 0.0f32;
    let mut acc3 = 0.0f32;
    for blk in 0..blocks {
        let base = blk * 8;
        acc0 += a[base] * b[base] + a[base + 1] * b[base + 1];
        acc1 += a[base + 2] * b[base + 2] + a[base + 3] * b[base + 3];
        acc2 += a[base + 4] * b[base + 4] + a[base + 5] * b[base + 5];
        acc3 += a[base + 6] * b[base + 6] + a[base + 7] * b[base + 7];
    }
    let mut rem = 0.0f32;
    for i in (blocks * 8)..n {
        rem += a[i] * b[i];
    }
    (acc0 + acc1) + (acc2 + acc3) + rem
}

/// Zero-copy drop-in accelerator for `edw.knowledge.embedders.batch_cosine_scores`.
#[pyfunction]
pub fn batch_cosine_f16(
    py: Python<'_>,
    query_f16: &[u8],
    matrix_rows: &PyList,
    dim: usize,
) -> PyResult<Vec<f64>> {
    let n_rows = matrix_rows.len();
    if n_rows == 0 || dim == 0 || query_f16.is_empty() {
        return Ok(Vec::new());
    }
    let expected_bytes = dim * 2;
    let q_f32 = match unpack_f16_bytes_to_f32(query_f16, dim) {
        Some(v) => v,
        None => return Ok(vec![0.0; n_rows]),
    };

    // Borrow or copy row byte slices once under GIL, then compute in parallel without GIL when large
    if n_rows < 256 {
        let mut out = Vec::with_capacity(n_rows);
        for item in matrix_rows.iter() {
            if let Ok(b) = item.downcast::<PyBytes>() {
                let slice = b.as_bytes();
                if slice.len() == expected_bytes {
                    out.push(dot_f16_bytes_f32(slice, &q_f32) as f64);
                } else {
                    out.push(0.0);
                }
            } else if let Ok(raw_vec) = item.extract::<Vec<u8>>() {
                if raw_vec.len() == expected_bytes {
                    out.push(dot_f16_bytes_f32(&raw_vec, &q_f32) as f64);
                } else {
                    out.push(0.0);
                }
            } else {
                out.push(0.0);
            }
        }
        return Ok(out);
    }

    let mut flat = vec![0u8; n_rows * expected_bytes];
    let mut valid = vec![false; n_rows];
    for (idx, item) in matrix_rows.iter().enumerate() {
        if let Ok(b) = item.downcast::<PyBytes>() {
            let s = b.as_bytes();
            if s.len() == expected_bytes {
                flat[idx * expected_bytes..(idx + 1) * expected_bytes].copy_from_slice(s);
                valid[idx] = true;
            }
        } else if let Ok(raw_vec) = item.extract::<Vec<u8>>() {
            if raw_vec.len() == expected_bytes {
                flat[idx * expected_bytes..(idx + 1) * expected_bytes].copy_from_slice(&raw_vec);
                valid[idx] = true;
            }
        }
    }

    let scores = py.allow_threads(|| {
        flat.par_chunks_exact(expected_bytes)
            .enumerate()
            .map(|(idx, row_bytes)| {
                if valid[idx] {
                    dot_f16_bytes_f32(row_bytes, &q_f32) as f64
                } else {
                    0.0
                }
            })
            .collect()
    });
    Ok(scores)
}

/// Persistent in-process Structure-of-Arrays `float16` vector index for `KnowledgeChunk` rows.
///
/// Keeps compact `u16` (`2 bytes * dim`) embeddings in Rust heap memory across requests,
/// eliminating 10-40 MB PostgreSQL TOAST `BYTEA` transfers per search query.
#[pyclass(module = "edw_accel")]
pub struct Float16VectorIndex {
    dim: usize,
    n_rows: usize,
    entity_ids: Vec<i64>,
    matrix_u16: Vec<u16>,
    pos_lut: Vec<u32>,
    fallback_lut: HashMap<i64, u32>,
}

impl Float16VectorIndex {
    pub fn build_core(
        dim: usize,
        rows: Vec<(i64, i64, Vec<u16>)>,
    ) -> Result<Self, String> {
        if dim == 0 {
            return Err("dim must be > 0".to_string());
        }
        let n = rows.len();
        let mut chunk_ids = Vec::with_capacity(n);
        let mut entity_ids = Vec::with_capacity(n);
        let mut matrix_u16 = Vec::with_capacity(n * dim);
        let mut max_pos_id: i64 = -1;

        for (cid, eid, vec_u16) in rows {
            if vec_u16.len() != dim {
                continue;
            }
            if (0..=MAX_DIRECT_CHUNK_ID).contains(&cid) && cid > max_pos_id {
                max_pos_id = cid;
            }
            chunk_ids.push(cid);
            entity_ids.push(eid);
            matrix_u16.extend_from_slice(&vec_u16);
        }

        let actual_n = chunk_ids.len();
        let mut pos_lut = if max_pos_id >= 0 {
            vec![u32::MAX; (max_pos_id as usize) + 1]
        } else {
            Vec::new()
        };
        let mut fallback_lut = HashMap::new();

        for (idx, &cid) in chunk_ids.iter().enumerate() {
            let u = idx as u32;
            if cid >= 0 && (cid as usize) < pos_lut.len() {
                pos_lut[cid as usize] = u;
            } else {
                fallback_lut.insert(cid, u);
            }
        }

        Ok(Self {
            dim,
            n_rows: actual_n,
            entity_ids,
            matrix_u16,
            pos_lut,
            fallback_lut,
        })
    }

    #[inline(always)]
    pub fn cid_to_idx(&self, cid: i64) -> Option<u32> {
        if cid >= 0 {
            let cu = cid as usize;
            if cu < self.pos_lut.len() {
                let v = self.pos_lut[cu];
                return if v != u32::MAX { Some(v) } else { None };
            }
        }
        self.fallback_lut.get(&cid).copied()
    }

    #[inline]
    pub fn row_slice(&self, row_idx: usize) -> &[u16] {
        let start = row_idx * self.dim;
        &self.matrix_u16[start..start + self.dim]
    }

    #[allow(clippy::too_many_arguments)]
    pub fn search_top_k_core(
        &self,
        q_f32: &[f32],
        allowed_chunk_ids: &[i64],
        anchored_lexical_ids: &[i64],
        has_lexical: bool,
        base_min_sim: f64,
        vec_only_min_sim: f64,
        vec_max_drop: f64,
        limit: usize,
    ) -> Vec<(i64, f64)> {
        if q_f32.len() != self.dim || allowed_chunk_ids.is_empty() || limit == 0 || self.n_rows == 0 {
            return Vec::new();
        }

        let resolved: Vec<(usize, i64, u32)> = allowed_chunk_ids
            .iter()
            .enumerate()
            .filter_map(|(ord, &cid)| self.cid_to_idx(cid).map(|u| (ord, cid, u)))
            .collect();
        if resolved.is_empty() {
            return Vec::new();
        }

        let sims: Vec<(usize, i64, f64)> = if resolved.len() >= 256 {
            resolved
                .par_iter()
                .map(|&(ord, cid, u)| {
                    let sim = dot_u16_f32(self.row_slice(u as usize), q_f32) as f64;
                    (ord, cid, sim)
                })
                .collect()
        } else {
            resolved
                .iter()
                .map(|&(ord, cid, u)| {
                    let sim = dot_u16_f32(self.row_slice(u as usize), q_f32) as f64;
                    (ord, cid, sim)
                })
                .collect()
        };

        let mut max_sim = 0.0f64;
        for &(_, _, sim) in &sims {
            if sim > max_sim {
                max_sim = sim;
            }
        }

        let anchored_set: HashSet<i64> = anchored_lexical_ids.iter().copied().collect();
        let non_anchored_floor = if has_lexical {
            vec_only_min_sim.max(max_sim - vec_max_drop)
        } else {
            base_min_sim.max(max_sim - vec_max_drop)
        };

        let mut paired: Vec<(usize, i64, f64)> = Vec::new();
        for (ord, cid, sim) in sims {
            let floor = if anchored_set.contains(&cid) {
                base_min_sim
            } else {
                non_anchored_floor
            };
            if sim >= floor {
                paired.push((ord, cid, sim));
            }
        }

        // Preserve Python's stable sort order: descending similarity, ties broken by input order `ord`
        paired.sort_unstable_by(|a, b| b.2.total_cmp(&a.2).then_with(|| a.0.cmp(&b.0)));
        if paired.len() > limit {
            paired.truncate(limit);
        }
        paired.into_iter().map(|(_, cid, sim)| (cid, sim)).collect()
    }

    /// All-pairs / single-entity semantic cross-link search over ordered header `chunk_ids`.
    /// Deduplicates by `entity_id` in input order (first chunk wins, matching Python `retriever.py`).
    pub fn top_crosslink_pairs_core(
        &self,
        ordered_header_chunk_ids: &[i64],
        target_entity_id: Option<i64>,
        min_similarity: f64,
        limit: usize,
    ) -> Vec<(f64, i64, i64, i64, i64)> {
        if limit == 0 || ordered_header_chunk_ids.len() < 2 || self.n_rows < 2 {
            return Vec::new();
        }

        let mut seen_eids: HashSet<i64> = HashSet::with_capacity(ordered_header_chunk_ids.len());
        let mut dedup: Vec<(i64, i64, usize)> = Vec::with_capacity(ordered_header_chunk_ids.len());
        for &cid in ordered_header_chunk_ids {
            if let Some(u) = self.cid_to_idx(cid) {
                let ru = u as usize;
                let eid = self.entity_ids[ru];
                if eid > 0 && seen_eids.insert(eid) {
                    dedup.push((cid, eid, ru));
                }
            }
        }
        let n = dedup.len();
        if n < 2 {
            return Vec::new();
        }

        // Unpack deduplicated header vectors once to contiguous f32 `[n * dim]` for O(N^2) inner loop
        let unpacked: Vec<f32> = dedup
            .par_iter()
            .flat_map_iter(|&(_, _, ru)| {
                self.row_slice(ru)
                    .iter()
                    .map(|&bits| f16_bits_to_f32(bits))
            })
            .collect();

        let mut pairs: Vec<(f64, usize, usize)> = if let Some(req_eid) = target_entity_id {
            let i_opt = dedup.iter().position(|&(_, eid, _)| eid == req_eid);
            match i_opt {
                None => Vec::new(),
                Some(i) => {
                    let row_i = &unpacked[i * self.dim..(i + 1) * self.dim];
                    (0..n)
                        .into_par_iter()
                        .filter_map(|j| {
                            if i == j {
                                return None;
                            }
                            let row_j = &unpacked[j * self.dim..(j + 1) * self.dim];
                            let sim = dot_f32_f32(row_i, row_j) as f64;
                            if sim >= min_similarity {
                                Some((sim, i, j))
                            } else {
                                None
                            }
                        })
                        .collect()
                }
            }
        } else {
            (0..n)
                .into_par_iter()
                .flat_map_iter(|i| {
                    let row_i = &unpacked[i * self.dim..(i + 1) * self.dim];
                    let unpacked_ref = &unpacked;
                    let dim = self.dim;
                    ((i + 1)..n).filter_map(move |j| {
                        let row_j = &unpacked_ref[j * dim..(j + 1) * dim];
                        let sim = dot_f32_f32(row_i, row_j) as f64;
                        if sim >= min_similarity {
                            Some((sim, i, j))
                        } else {
                            None
                        }
                    })
                })
                .collect()
        };

        pairs.sort_unstable_by(|a, b| {
            b.0.total_cmp(&a.0)
                .then_with(|| a.1.cmp(&b.1))
                .then_with(|| a.2.cmp(&b.2))
        });
        if pairs.len() > limit {
            pairs.truncate(limit);
        }

        pairs
            .into_iter()
            .map(|(sim, i, j)| {
                let (src_cid, src_eid, _) = dedup[i];
                let (dst_cid, dst_eid, _) = dedup[j];
                (sim, src_cid, src_eid, dst_cid, dst_eid)
            })
            .collect()
    }
}

#[pymethods]
impl Float16VectorIndex {
    /// Construct from `rows: list[tuple[chunk_id, entity_id_or_0, embedding_f16_bytes]]` and `dim`.
    #[new]
    fn new(dim: usize, rows: &PyList) -> PyResult<Self> {
        if dim == 0 {
            return Err(PyValueError::new_err("dim must be > 0"));
        }
        let expected_bytes = dim * 2;
        let mut parsed: Vec<(i64, i64, Vec<u16>)> = Vec::with_capacity(rows.len());
        for item in rows.iter() {
            let cid: i64 = item.get_item(0)?.extract()?;
            let eid_opt: Option<i64> = item.get_item(1)?.extract()?;
            let eid = eid_opt.unwrap_or(0);
            let vec_item = item.get_item(2)?;
            if let Ok(b) = vec_item.downcast::<PyBytes>() {
                let s = b.as_bytes();
                if s.len() == expected_bytes {
                    if let Some(u) = unpack_f16_bytes_to_u16(s, dim) {
                        parsed.push((cid, eid, u));
                    }
                }
            } else if let Ok(raw_vec) = vec_item.extract::<Vec<u8>>() {
                if raw_vec.len() == expected_bytes {
                    if let Some(u) = unpack_f16_bytes_to_u16(&raw_vec, dim) {
                        parsed.push((cid, eid, u));
                    }
                }
            }
        }
        Self::build_core(dim, parsed).map_err(PyValueError::new_err)
    }

    #[getter]
    fn num_chunks(&self) -> usize {
        self.n_rows
    }

    #[getter]
    fn dim(&self) -> usize {
        self.dim
    }

    /// Check whether every `cid` in `chunk_ids` is already present in this cached index.
    fn contains_all(&self, chunk_ids: Vec<i64>) -> bool {
        chunk_ids.into_iter().all(|cid| self.cid_to_idx(cid).is_some())
    }

    /// GIL-free parallel hybrid dense search with adaptive anchored vs vector-only similarity floor.
    #[allow(clippy::too_many_arguments)]
    fn search_top_k(
        &self,
        py: Python<'_>,
        query_f16: &[u8],
        allowed_chunk_ids: Vec<i64>,
        anchored_lexical_ids: Vec<i64>,
        has_lexical: bool,
        base_min_sim: f64,
        vec_only_min_sim: f64,
        vec_max_drop: f64,
        limit: usize,
    ) -> PyResult<Vec<(i64, f64)>> {
        let q_f32 = match unpack_f16_bytes_to_f32(query_f16, self.dim) {
            Some(v) => v,
            None => return Ok(Vec::new()),
        };
        let out = py.allow_threads(|| {
            self.search_top_k_core(
                &q_f32,
                &allowed_chunk_ids,
                &anchored_lexical_ids,
                has_lexical,
                base_min_sim,
                vec_only_min_sim,
                vec_max_drop,
                limit,
            )
        });
        Ok(out)
    }

    /// GIL-free parallel all-pairs / single-entity semantic cross-link discovery over header chunks.
    #[pyo3(signature = (ordered_header_chunk_ids, target_entity_id=None, min_similarity=0.72, limit=12))]
    fn top_crosslink_pairs(
        &self,
        py: Python<'_>,
        ordered_header_chunk_ids: Vec<i64>,
        target_entity_id: Option<i64>,
        min_similarity: f64,
        limit: usize,
    ) -> PyResult<Vec<(f64, i64, i64, i64, i64)>> {
        let out = py.allow_threads(|| {
            self.top_crosslink_pairs_core(
                &ordered_header_chunk_ids,
                target_entity_id,
                min_similarity,
                limit,
            )
        });
        Ok(out)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn f32_to_f16_bits_simple(val: f32) -> u16 {
        let bits = val.to_bits();
        let sign = ((bits >> 16) & 0x8000) as u16;
        let exp = ((bits >> 23) & 0xff) as i32;
        let mant = bits & 0x007f_ffff;
        if exp == 0 {
            return sign;
        }
        if exp == 255 {
            return sign | 0x7c00 | ((mant >> 13) as u16);
        }
        let new_exp = exp - 127 + 15;
        if new_exp <= 0 {
            return sign;
        }
        if new_exp >= 31 {
            return sign | 0x7c00;
        }
        sign | ((new_exp as u16) << 10) | ((mant >> 13) as u16)
    }

    #[test]
    fn test_f16_conversion_and_vector_index_parity() {
        // Verify special IEEE-754 binary16 values
        assert_eq!(f16_bits_to_f32(0x0000), 0.0f32);
        assert!(f16_bits_to_f32(0x8000).is_sign_negative());
        assert_eq!(f16_bits_to_f32(0x3c00), 1.0f32);
        assert_eq!(f16_bits_to_f32(0xbc00), -1.0f32);
        // Smallest positive subnormal 2^-24
        assert!((f16_bits_to_f32(0x0001) - 2.0f32.powi(-24)).abs() < 1e-15);
        assert!(f16_bits_to_f32(0x7c00).is_infinite());
        assert!(f16_bits_to_f32(0x7e00).is_nan());

        let dim = 8usize;
        let make_row = |axis: usize| -> Vec<u16> {
            let mut r = vec![f32_to_f16_bits_simple(0.0); dim];
            r[axis] = f32_to_f16_bits_simple(1.0);
            r
        };
        let mut r_mix = vec![f32_to_f16_bits_simple(0.0); dim];
        r_mix[0] = f32_to_f16_bits_simple(0.8);
        r_mix[1] = f32_to_f16_bits_simple(0.6);

        let idx = Float16VectorIndex::build_core(
            dim,
            vec![
                (101, 10, make_row(0)),
                (102, 20, r_mix),
                (103, 30, make_row(2)),
            ],
        )
        .expect("builds vector index");

        let mut q = vec![0.0f32; dim];
        q[0] = 1.0;

        let hits = idx.search_top_k_core(&q, &[101, 102, 103], &[102], true, 0.38, 0.56, 0.25, 10);
        assert_eq!(hits.len(), 2);
        assert_eq!(hits[0].0, 101);
        assert!((hits[0].1 - 1.0).abs() < 1e-5);
        assert_eq!(hits[1].0, 102);
        assert!((hits[1].1 - 0.8).abs() < 1e-3);

        let pairs = idx.top_crosslink_pairs_core(&[101, 102, 103], None, 0.75, 5);
        assert_eq!(pairs.len(), 1);
        assert_eq!((pairs[0].2, pairs[0].4), (10, 20));
    }
}
