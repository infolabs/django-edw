use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use rayon::prelude::*;
use std::cmp::Ordering;
use std::collections::{HashMap, HashSet};

pub mod autolink;
pub mod vector;

use autolink::SurfaceAutolinker;
use vector::{batch_cosine_f16, Float16VectorIndex};

pub const DIR_SAME: u8 = 0;
pub const DIR_BROADER: u8 = 1;
pub const DIR_NARROWER: u8 = 2;
pub const DIR_SIDEWAYS: u8 = 3;

const STACK_MASK_WORDS: usize = 128; // Up to 8,192 terms without heap allocation
const MAX_DIRECT_POS_TID: i64 = 2_000_000;
const MAX_DIRECT_NEG_TID: i64 = 500_000;

#[derive(Clone, Copy, PartialEq, Eq)]
enum SimMode {
    Similarity,
    Routing,
    Symmetric,
}

impl SimMode {
    fn from_str(raw: &str) -> Option<Self> {
        match raw {
            "similarity" => Some(Self::Similarity),
            "routing" => Some(Self::Routing),
            "symmetric" => Some(Self::Symmetric),
            _ => None,
        }
    }
}

enum ConflictMatcher {
    Small(Vec<u32>),
    Bitset(Vec<u64>),
}

impl ConflictMatcher {
    fn from_indices(mut indices: Vec<u32>, words: usize) -> Option<Self> {
        if indices.is_empty() {
            return None;
        }
        indices.sort_unstable();
        indices.dedup();
        if indices.len() <= 8 {
            Some(Self::Small(indices))
        } else {
            let mut bits = vec![0u64; words];
            for idx in indices {
                let u = idx as usize;
                bits[u >> 6] |= 1u64 << (u & 63);
            }
            Some(Self::Bitset(bits))
        }
    }

    #[inline]
    fn matches(&self, raw_sorted: &[u32]) -> bool {
        match self {
            Self::Small(small) => {
                // Both slices are sorted ascending
                let mut i = 0usize;
                let mut j = 0usize;
                while i < raw_sorted.len() && j < small.len() {
                    match raw_sorted[i].cmp(&small[j]) {
                        Ordering::Equal => return true,
                        Ordering::Less => i += 1,
                        Ordering::Greater => j += 1,
                    }
                }
                false
            }
            Self::Bitset(bits) => {
                for &idx in raw_sorted {
                    let u = idx as usize;
                    if ((bits[u >> 6] >> (u & 63)) & 1) != 0 {
                        return true;
                    }
                }
                false
            }
        }
    }
}

struct PreparedSlot {
    s_idx: usize,
    q_u32: u32,
    ax_id: i64,
    w_i: f64,
    q_anc_auth_offset: usize,
}

#[derive(Clone)]
struct ScoredCandidate {
    neg_score_r8: f64,
    neg_axes: i64,
    neg_slots: i64,
    eid: i64,
    score: f64,
    covered_axes_cnt: usize,
    matched_slots_cnt: usize,
    matches: Vec<(usize, i64, f64, u8, i64)>,
    conflict_indices: Vec<usize>,
}

#[inline]
fn round_ties_even_dec(val: f64, scale: f64) -> f64 {
    let scaled = val * scale;
    if !scaled.is_finite() {
        return val;
    }
    let fl = scaled.floor();
    let diff = scaled - fl;
    let rounded = if diff < 0.5 {
        fl
    } else if diff > 0.5 {
        fl + 1.0
    } else if (fl as i64) & 1 == 0 {
        fl
    } else {
        fl + 1.0
    };
    rounded / scale
}

/// High-performance immutable snapshot of `TermICTable` DAG topology and IC scores.
#[pyclass(module = "edw_accel")]
pub struct TermICIndex {
    n_terms: usize,
    words_per_mask: usize,
    tid: Vec<i64>,
    ic: Vec<f64>,
    ic_round12: Vec<f64>,
    level: Vec<i32>,
    tree_id: Vec<i32>,
    lft: Vec<i32>,
    axis_id: Vec<i64>,
    is_xor_rule: Vec<bool>,
    // Dense [u64; words_per_mask] per term u in 0..n_terms
    anc_bits: Vec<u64>,
    // Flattened ancestor slices pre-sorted in STRICT DESCENDING MICA rank order:
    // (ic_round12[a], level[a], tid[a]) descending, so first bit hit == exact MICA!
    anc_offsets: Vec<u32>,
    anc_flat: Vec<u32>,
    // O(1) direct LUTs for positive and negative virtual term IDs
    pos_lut: Vec<u32>,
    neg_lut: Vec<u32>,
    fallback_lut: HashMap<i64, u32>,
}

impl TermICIndex {
    pub fn build_core(
        term_ids: Vec<i64>,
        ic: Vec<f64>,
        ic_round12: Vec<f64>,
        level: Vec<i32>,
        tree_id: Vec<i32>,
        lft: Vec<i32>,
        axis_id: Vec<i64>,
        is_xor_rule: Vec<bool>,
        ancestors_list: Vec<Vec<i64>>,
    ) -> Result<Self, String> {
        let n = term_ids.len();
        if ic.len() != n
            || ic_round12.len() != n
            || level.len() != n
            || tree_id.len() != n
            || lft.len() != n
            || axis_id.len() != n
            || is_xor_rule.len() != n
            || ancestors_list.len() != n
        {
            return Err("All TermICIndex input vectors must have identical length".to_string());
        }

        let mut max_pos: i64 = -1;
        let mut max_neg_abs: i64 = 0;
        for &t in &term_ids {
            if (0..=MAX_DIRECT_POS_TID).contains(&t) && t > max_pos {
                max_pos = t;
            } else if t < 0 && -t <= MAX_DIRECT_NEG_TID && -t > max_neg_abs {
                max_neg_abs = -t;
            }
        }

        let mut pos_lut = if max_pos >= 0 {
            vec![u32::MAX; (max_pos as usize) + 1]
        } else {
            Vec::new()
        };
        let mut neg_lut = if max_neg_abs > 0 {
            vec![u32::MAX; (max_neg_abs as usize) + 1]
        } else {
            Vec::new()
        };
        let mut fallback_lut = HashMap::new();

        for (idx, &t) in term_ids.iter().enumerate() {
            let u = idx as u32;
            if t >= 0 && (t as usize) < pos_lut.len() {
                pos_lut[t as usize] = u;
            } else if t < 0 && ((-t) as usize) < neg_lut.len() {
                neg_lut[(-t) as usize] = u;
            } else {
                fallback_lut.insert(t, u);
            }
        }

        let words_per_mask = (n + 63) / 64;
        let mut anc_bits = vec![0u64; n * words_per_mask];
        let mut anc_offsets = Vec::with_capacity(n + 1);
        let mut anc_flat = Vec::with_capacity(n * 8);
        anc_offsets.push(0u32);

        let resolve_tid = |t: i64| -> Option<u32> {
            if t >= 0 {
                let tu = t as usize;
                if tu < pos_lut.len() {
                    let v = pos_lut[tu];
                    return if v != u32::MAX { Some(v) } else { None };
                }
            } else {
                let tu = (-t) as usize;
                if tu < neg_lut.len() {
                    let v = neg_lut[tu];
                    return if v != u32::MAX { Some(v) } else { None };
                }
            }
            fallback_lut.get(&t).copied()
        };

        for (u_idx, raw_ancs) in ancestors_list.iter().enumerate() {
            let mask_base = u_idx * words_per_mask;
            let mut resolved: Vec<u32> = Vec::with_capacity(raw_ancs.len().max(1));
            for &anc_tid in raw_ancs {
                if let Some(a_u32) = resolve_tid(anc_tid) {
                    let au = a_u32 as usize;
                    let word = &mut anc_bits[mask_base + (au >> 6)];
                    let bit = 1u64 << (au & 63);
                    if (*word & bit) == 0 {
                        *word |= bit;
                        resolved.push(a_u32);
                    }
                }
            }
            // Ensure self is always in Anc+(u)
            let self_bit = 1u64 << (u_idx & 63);
            if (anc_bits[mask_base + (u_idx >> 6)] & self_bit) == 0 {
                anc_bits[mask_base + (u_idx >> 6)] |= self_bit;
                resolved.push(u_idx as u32);
            }

            // Sort strictly descending by MICA rank: (ic_round12, level, tid)
            resolved.sort_unstable_by(|&a, &b| {
                let au = a as usize;
                let bu = b as usize;
                ic_round12[bu]
                    .total_cmp(&ic_round12[au])
                    .then_with(|| level[bu].cmp(&level[au]))
                    .then_with(|| term_ids[bu].cmp(&term_ids[au]))
            });

            anc_flat.extend_from_slice(&resolved);
            anc_offsets.push(anc_flat.len() as u32);
        }

        Ok(Self {
            n_terms: n,
            words_per_mask,
            tid: term_ids,
            ic,
            ic_round12,
            level,
            tree_id,
            lft,
            axis_id,
            is_xor_rule,
            anc_bits,
            anc_offsets,
            anc_flat,
            pos_lut,
            neg_lut,
            fallback_lut,
        })
    }

    #[inline(always)]
    pub fn tid_to_idx(&self, t: i64) -> Option<u32> {
        if t >= 0 {
            let tu = t as usize;
            if tu < self.pos_lut.len() {
                let v = self.pos_lut[tu];
                return if v != u32::MAX { Some(v) } else { None };
            }
        } else {
            let tu = (-t) as usize;
            if tu < self.neg_lut.len() {
                let v = self.neg_lut[tu];
                return if v != u32::MAX { Some(v) } else { None };
            }
        }
        self.fallback_lut.get(&t).copied()
    }

    #[inline]
    pub fn reduce_indices_in_place(&self, indices: &mut Vec<u32>) {
        if indices.is_empty() {
            return;
        }
        indices.sort_unstable();
        indices.dedup();
        if indices.len() == 1 {
            return;
        }

        if self.words_per_mask <= STACK_MASK_WORDS {
            let mut redundant = [0u64; STACK_MASK_WORDS];
            for &u in indices.iter() {
                let start = self.anc_offsets[u as usize] as usize;
                let end = self.anc_offsets[u as usize + 1] as usize;
                for &a in &self.anc_flat[start..end] {
                    if a != u {
                        let au = a as usize;
                        redundant[au >> 6] |= 1u64 << (au & 63);
                    }
                }
            }
            indices.retain(|&u| {
                let uu = u as usize;
                ((redundant[uu >> 6] >> (uu & 63)) & 1) == 0
            });
        } else {
            let mut redundant = vec![0u64; self.words_per_mask];
            for &u in indices.iter() {
                let start = self.anc_offsets[u as usize] as usize;
                let end = self.anc_offsets[u as usize + 1] as usize;
                for &a in &self.anc_flat[start..end] {
                    if a != u {
                        let au = a as usize;
                        redundant[au >> 6] |= 1u64 << (au & 63);
                    }
                }
            }
            indices.retain(|&u| {
                let uu = u as usize;
                ((redundant[uu >> 6] >> (uu & 63)) & 1) == 0
            });
        }

        indices.sort_unstable_by(|&a, &b| {
            let au = a as usize;
            let bu = b as usize;
            self.ic_round12[bu]
                .total_cmp(&self.ic_round12[au])
                .then_with(|| self.tree_id[au].cmp(&self.tree_id[bu]))
                .then_with(|| self.lft[au].cmp(&self.lft[bu]))
                .then_with(|| self.tid[au].cmp(&self.tid[bu]))
        });
    }

    #[inline]
    fn pair_sim_and_mica(
        &self,
        q_u32: u32,
        c_u32: u32,
        q_anc_raw_bits: &[u64],
        q_anc_auth_bits: &[u64],
        mode: SimMode,
        routing_decay: f64,
        rel_sideways_decay: f64,
    ) -> Option<(f64, u8, u32)> {
        if q_u32 == c_u32 {
            return Some((1.0, DIR_SAME, q_u32));
        }

        let cu = c_u32 as usize;
        let qu = q_u32 as usize;
        let c_start = self.anc_offsets[cu] as usize;
        let c_end = self.anc_offsets[cu + 1] as usize;

        // First bit match in c's descending-rank ancestor list is guaranteed to be MICA!
        let mut mica_opt: Option<u32> = None;
        for &a in &self.anc_flat[c_start..c_end] {
            let au = a as usize;
            if ((q_anc_auth_bits[au >> 6] >> (au & 63)) & 1) != 0 {
                mica_opt = Some(a);
                break;
            }
        }
        let mica_u32 = mica_opt?;

        let ic_mica = self.ic[mica_u32 as usize];
        let ic_q = self.ic[qu];
        let ic_c = self.ic[cu];
        if ic_mica <= 0.0 || (ic_q + ic_c) <= 0.0 {
            return None;
        }

        // Broader: c in Anc+(q)
        if ((q_anc_raw_bits[cu >> 6] >> (cu & 63)) & 1) != 0 {
            let ratio = match mode {
                SimMode::Routing => {
                    let delta_lvl = (self.level[qu] - self.level[cu]).max(0);
                    let base = if ic_q > 0.0 { ic_c / ic_q } else { 0.0 };
                    base * routing_decay.powf(delta_lvl as f64)
                }
                _ => (2.0 * ic_c) / (ic_q + ic_c),
            };
            return Some((ratio.clamp(0.0, 1.0), DIR_BROADER, c_u32));
        }

        // Narrower: q in Anc+(c)
        let w = self.words_per_mask;
        let c_bits = &self.anc_bits[cu * w..(cu + 1) * w];
        if ((c_bits[qu >> 6] >> (qu & 63)) & 1) != 0 {
            let lin = (2.0 * ic_q) / (ic_q + ic_c);
            let ratio = match mode {
                SimMode::Routing => lin.max(routing_decay),
                _ => lin,
            };
            return Some((ratio.clamp(0.0, 1.0), DIR_NARROWER, q_u32));
        }

        // Sideways: never assign positive similarity across an XOR split
        if self.is_xor_rule[mica_u32 as usize] {
            return None;
        }

        let mut lin = (2.0 * ic_mica) / (ic_q + ic_c);
        if self.tid[qu] < 0 && self.tid[cu] < 0 {
            lin *= rel_sideways_decay;
        }
        let ratio = match mode {
            SimMode::Routing => routing_decay * lin,
            _ => lin,
        };
        Some((ratio.clamp(0.0, 1.0), DIR_SIDEWAYS, mica_u32))
    }

    #[allow(clippy::too_many_arguments)]
    fn score_single_candidate(
        &self,
        eid: i64,
        raw_tids: &[i64],
        prep_slots: &[PreparedSlot],
        all_q_anc_auth_bits: &[u64],
        profile_pos_bits: &[u64],
        compiled_conflicts: &[(usize, f64, ConflictMatcher)],
        query_axes_set: &HashSet<i64>,
        total_axes: usize,
        s_query: f64,
        mode: SimMode,
        strict_xor: bool,
        axis_scoped_excess: bool,
        theta: f64,
        routing_decay: f64,
        routing_breadth_damping: f64,
        rel_sideways_decay: f64,
        min_ratio: f64,
        xor_lambda: f64,
        axis_exp: f64,
        min_score: f64,
    ) -> Option<ScoredCandidate> {
        if raw_tids.is_empty() || prep_slots.is_empty() {
            return None;
        }

        let mut raw_indices: Vec<u32> = Vec::with_capacity(raw_tids.len());
        for &t in raw_tids {
            if let Some(u) = self.tid_to_idx(t) {
                raw_indices.push(u);
            }
        }
        if raw_indices.is_empty() {
            return None;
        }
        raw_indices.sort_unstable();
        raw_indices.dedup();

        // 1. Evaluate XOR & custom polarity conflict groups
        let mut hit_conflicts: Vec<usize> = Vec::new();
        let mut conflict_weight_sum = 0.0f64;
        for (orig_idx, weight, matcher) in compiled_conflicts {
            if matcher.matches(&raw_indices) {
                if strict_xor {
                    return None;
                }
                hit_conflicts.push(*orig_idx);
                conflict_weight_sum += *weight;
            }
        }
        let s_xor = xor_lambda * conflict_weight_sum;

        // 2. Filter profile seeds (profile_term_ids with ic > 0) & reduce to most specific leaves
        let mut cand_leaves: Vec<u32> = Vec::with_capacity(raw_indices.len());
        for &u in &raw_indices {
            let uu = u as usize;
            if ((profile_pos_bits[uu >> 6] >> (uu & 63)) & 1) != 0 {
                cand_leaves.push(u);
            }
        }
        if cand_leaves.is_empty() {
            return None;
        }
        self.reduce_indices_in_place(&mut cand_leaves);
        if cand_leaves.is_empty() {
            return None;
        }

        // 3. Sum IC over sorted integer term IDs for bit-identical float addition order
        let mut leaves_sorted_by_tid = cand_leaves.clone();
        leaves_sorted_by_tid
            .sort_unstable_by(|&a, &b| self.tid[a as usize].cmp(&self.tid[b as usize]));
        let mut s_cand = 0.0f64;
        if axis_scoped_excess {
            for &u in &leaves_sorted_by_tid {
                let uu = u as usize;
                if query_axes_set.contains(&self.axis_id[uu]) {
                    s_cand += self.ic[uu];
                }
            }
        } else {
            for &u in &leaves_sorted_by_tid {
                s_cand += self.ic[u as usize];
            }
        }

        let n_slots = prep_slots.len();
        let n_cands = cand_leaves.len();
        let w = self.words_per_mask;
        let mut slot_matches: Vec<Option<(u32, f64, u8, u32)>> = vec![None; n_slots];
        let mut used_cand = vec![false; n_cands];
        let mut matched_slots_cnt = 0usize;

        // 4. In routing mode, broader/exact executor competence covers every query slot in its subtree
        if mode == SimMode::Routing {
            for (pos_idx, slot) in prep_slots.iter().enumerate() {
                let qu = slot.q_u32 as usize;
                let q_raw_bits = &self.anc_bits[qu * w..(qu + 1) * w];
                let q_auth_bits = &all_q_anc_auth_bits[slot.q_anc_auth_offset..slot.q_anc_auth_offset + w];
                let mut best: Option<((f64, i32, i64), u32, f64, u8, u32)> = None;

                for (c_idx, &c_u32) in cand_leaves.iter().enumerate() {
                    let cu = c_u32 as usize;
                    if ((q_raw_bits[cu >> 6] >> (cu & 63)) & 1) == 0 {
                        continue;
                    }
                    if let Some((ratio, dir, mica_u32)) = self.pair_sim_and_mica(
                        slot.q_u32,
                        c_u32,
                        q_raw_bits,
                        q_auth_bits,
                        mode,
                        routing_decay,
                        rel_sideways_decay,
                    ) {
                        if ratio < min_ratio {
                            continue;
                        }
                        let key = (
                            round_ties_even_dec(ratio, 1e12),
                            self.level[cu],
                            -(c_idx as i64),
                        );
                        let take = match &best {
                            None => true,
                            Some((b_key, ..)) => {
                                key.0
                                    .total_cmp(&b_key.0)
                                    .then_with(|| key.1.cmp(&b_key.1))
                                    .then_with(|| key.2.cmp(&b_key.2))
                                    == Ordering::Greater
                            }
                        };
                        if take {
                            best = Some((key, c_u32, ratio, dir, mica_u32));
                        }
                    }
                }
                if let Some((_, c_u32, ratio, dir, mica_u32)) = best {
                    slot_matches[pos_idx] = Some((c_u32, ratio, dir, mica_u32));
                    matched_slots_cnt += 1;
                }
            }
        }

        // 5. Greedy 1-to-1 alignment across remaining slots and candidate leaves
        let mut pair_candidates: Vec<(f64, f64, usize, usize, u32, f64, u8, u32)> =
            Vec::with_capacity((n_slots - matched_slots_cnt) * n_cands);
        for (pos_idx, slot) in prep_slots.iter().enumerate() {
            if slot_matches[pos_idx].is_some() {
                continue;
            }
            let qu = slot.q_u32 as usize;
            let q_raw_bits = &self.anc_bits[qu * w..(qu + 1) * w];
            let q_auth_bits =
                &all_q_anc_auth_bits[slot.q_anc_auth_offset..slot.q_anc_auth_offset + w];
            for (c_idx, &c_u32) in cand_leaves.iter().enumerate() {
                if let Some((ratio, dir, mica_u32)) = self.pair_sim_and_mica(
                    slot.q_u32,
                    c_u32,
                    q_raw_bits,
                    q_auth_bits,
                    mode,
                    routing_decay,
                    rel_sideways_decay,
                ) {
                    if ratio >= min_ratio {
                        pair_candidates.push((
                            -round_ties_even_dec(ratio, 1e12),
                            -round_ties_even_dec(slot.w_i * ratio, 1e12),
                            slot.s_idx,
                            c_idx,
                            c_u32,
                            ratio,
                            dir,
                            mica_u32,
                        ));
                    }
                }
            }
        }

        if !pair_candidates.is_empty() {
            pair_candidates.sort_unstable_by(|a, b| {
                a.0.total_cmp(&b.0)
                    .then_with(|| a.1.total_cmp(&b.1))
                    .then_with(|| a.2.cmp(&b.2))
                    .then_with(|| a.3.cmp(&b.3))
            });
            // Map s_idx -> pos_idx (normally s_idx == pos_idx)
            for &(_nr, _nwr, s_idx, c_idx, c_u32, ratio, dir, mica_u32) in &pair_candidates {
                let pos_idx = if s_idx < n_slots && prep_slots[s_idx].s_idx == s_idx {
                    s_idx
                } else {
                    match prep_slots.iter().position(|p| p.s_idx == s_idx) {
                        Some(p) => p,
                        None => continue,
                    }
                };
                if slot_matches[pos_idx].is_some() || used_cand[c_idx] {
                    continue;
                }
                slot_matches[pos_idx] = Some((c_u32, ratio, dir, mica_u32));
                used_cand[c_idx] = true;
                matched_slots_cnt += 1;
            }
        }

        if matched_slots_cnt == 0 {
            return None;
        }

        // 6. Aggregate s_matched and covered axes in exact slot order
        let mut s_matched = 0.0f64;
        let mut covered_axes: Vec<i64> = Vec::with_capacity(matched_slots_cnt);
        let mut out_matches: Vec<(usize, i64, f64, u8, i64)> =
            Vec::with_capacity(matched_slots_cnt);

        for (pos_idx, slot) in prep_slots.iter().enumerate() {
            if let Some((c_u32, ratio, dir, mica_u32)) = slot_matches[pos_idx] {
                s_matched += slot.w_i * ratio;
                if !covered_axes.contains(&slot.ax_id) {
                    covered_axes.push(slot.ax_id);
                }
                out_matches.push((
                    slot.s_idx,
                    self.tid[c_u32 as usize],
                    ratio,
                    dir,
                    self.tid[mica_u32 as usize],
                ));
            }
        }

        let covered_axes_cnt = covered_axes.len();
        let c_axes = if total_axes > 1 {
            ((covered_axes_cnt as f64) / (total_axes as f64)).powf(axis_exp)
        } else {
            1.0
        };
        let mut denom = theta * s_query + (1.0 - theta) * s_cand.max(s_matched) + s_xor;
        if mode == SimMode::Routing
            && routing_breadth_damping > 0.0
            && s_cand > s_matched
            && s_query > 0.0
        {
            let excess_ratio = (s_cand - s_matched) / s_query.max(1.0);
            denom += routing_breadth_damping * s_query * excess_ratio.ln_1p();
        }
        let mut score = if denom > 0.0 {
            c_axes * s_matched / denom
        } else {
            0.0
        };
        score = score.clamp(0.0, 1.0);
        if score < min_score {
            return None;
        }

        Some(ScoredCandidate {
            neg_score_r8: -round_ties_even_dec(score, 1e8),
            neg_axes: -(covered_axes_cnt as i64),
            neg_slots: -(matched_slots_cnt as i64),
            eid,
            score,
            covered_axes_cnt,
            matched_slots_cnt,
            matches: out_matches,
            conflict_indices: hit_conflicts,
        })
    }
}

#[pymethods]
impl TermICIndex {
    #[new]
    #[allow(clippy::too_many_arguments)]
    fn new(
        term_ids: Vec<i64>,
        ic: Vec<f64>,
        ic_round12: Vec<f64>,
        level: Vec<i32>,
        tree_id: Vec<i32>,
        lft: Vec<i32>,
        axis_id: Vec<i64>,
        is_xor_rule: Vec<bool>,
        ancestors_list: Vec<Vec<i64>>,
    ) -> PyResult<Self> {
        Self::build_core(
            term_ids,
            ic,
            ic_round12,
            level,
            tree_id,
            lft,
            axis_id,
            is_xor_rule,
            ancestors_list,
        )
        .map_err(PyValueError::new_err)
    }

    #[getter]
    fn num_terms(&self) -> usize {
        self.n_terms
    }

    /// Deduplicate redundant ancestor terms and return slot term IDs ordered identically to Python.
    fn reduce_most_specific_terms(&self, term_ids: Vec<i64>) -> Vec<i64> {
        let mut indices: Vec<u32> = term_ids
            .into_iter()
            .filter_map(|t| self.tid_to_idx(t))
            .collect();
        self.reduce_indices_in_place(&mut indices);
        indices
            .into_iter()
            .map(|u| self.tid[u as usize])
            .collect()
    }

    /// GIL-free parallel Phase-2 Tversky-IC + Lin MICA + XOR conflict candidate scoring.
    #[allow(clippy::too_many_arguments)]
    fn score_candidates_batch(
        &self,
        py: Python<'_>,
        slots: Vec<(usize, i64, i64, f64)>,
        candidates: Vec<(i64, Vec<i64>)>,
        auth_term_ids: Vec<i64>,
        profile_term_ids: Vec<i64>,
        conflict_groups: Vec<(Vec<i64>, f64)>,
        query_axes: Vec<i64>,
        total_axes: usize,
        mode: &str,
        strict_xor: bool,
        axis_scoped_excess: bool,
        theta: f64,
        routing_decay: f64,
        routing_breadth_damping: f64,
        rel_sideways_decay: f64,
        min_ratio: f64,
        xor_lambda: f64,
        axis_exp: f64,
        min_score: f64,
        limit: usize,
    ) -> PyResult<
        Vec<(
            i64,
            f64,
            usize,
            usize,
            Vec<(usize, i64, f64, u8, i64)>,
            Vec<usize>,
        )>,
    > {
        let sim_mode = SimMode::from_str(mode)
            .ok_or_else(|| PyValueError::new_err(format!("Unsupported mode: {mode}")))?;
        if slots.is_empty() || candidates.is_empty() || limit == 0 {
            return Ok(Vec::new());
        }

        let out = py.allow_threads(|| {
            let w = self.words_per_mask;
            let mut auth_bits = vec![0u64; w];
            for t in auth_term_ids {
                if let Some(u) = self.tid_to_idx(t) {
                    let uu = u as usize;
                    auth_bits[uu >> 6] |= 1u64 << (uu & 63);
                }
            }

            let mut profile_pos_bits = vec![0u64; w];
            for t in profile_term_ids {
                if let Some(u) = self.tid_to_idx(t) {
                    let uu = u as usize;
                    if self.ic[uu] > 0.0 {
                        profile_pos_bits[uu >> 6] |= 1u64 << (uu & 63);
                    }
                }
            }

            let mut prep_slots: Vec<PreparedSlot> = Vec::with_capacity(slots.len());
            let mut all_q_anc_auth_bits = vec![0u64; slots.len() * w];
            let mut slots_sorted = slots;
            slots_sorted.sort_by_key(|s| s.0);
            let mut s_query = 0.0f64;

            for (i, &(s_idx, q_tid, ax_id, w_i)) in slots_sorted.iter().enumerate() {
                s_query += w_i;
                if let Some(q_u32) = self.tid_to_idx(q_tid) {
                    let qu = q_u32 as usize;
                    let off = i * w;
                    for word_i in 0..w {
                        all_q_anc_auth_bits[off + word_i] =
                            self.anc_bits[qu * w + word_i] & auth_bits[word_i];
                    }
                    prep_slots.push(PreparedSlot {
                        s_idx,
                        q_u32,
                        ax_id,
                        w_i,
                        q_anc_auth_offset: off,
                    });
                }
            }

            let mut compiled_conflicts: Vec<(usize, f64, ConflictMatcher)> =
                Vec::with_capacity(conflict_groups.len());
            for (g_idx, (c_tids, weight)) in conflict_groups.into_iter().enumerate() {
                let c_indices: Vec<u32> = c_tids
                    .into_iter()
                    .filter_map(|t| self.tid_to_idx(t))
                    .collect();
                if let Some(matcher) = ConflictMatcher::from_indices(c_indices, w) {
                    compiled_conflicts.push((g_idx, weight, matcher));
                }
            }

            let query_axes_set: HashSet<i64> = query_axes.into_iter().collect();

            let mut scored: Vec<ScoredCandidate> = if candidates.len() >= 48 {
                candidates
                    .par_iter()
                    .filter_map(|(eid, raw_tids)| {
                        self.score_single_candidate(
                            *eid,
                            raw_tids,
                            &prep_slots,
                            &all_q_anc_auth_bits,
                            &profile_pos_bits,
                            &compiled_conflicts,
                            &query_axes_set,
                            total_axes,
                            s_query,
                            sim_mode,
                            strict_xor,
                            axis_scoped_excess,
                            theta,
                            routing_decay,
                            routing_breadth_damping,
                            rel_sideways_decay,
                            min_ratio,
                            xor_lambda,
                            axis_exp,
                            min_score,
                        )
                    })
                    .collect()
            } else {
                candidates
                    .iter()
                    .filter_map(|(eid, raw_tids)| {
                        self.score_single_candidate(
                            *eid,
                            raw_tids,
                            &prep_slots,
                            &all_q_anc_auth_bits,
                            &profile_pos_bits,
                            &compiled_conflicts,
                            &query_axes_set,
                            total_axes,
                            s_query,
                            sim_mode,
                            strict_xor,
                            axis_scoped_excess,
                            theta,
                            routing_decay,
                            routing_breadth_damping,
                            rel_sideways_decay,
                            min_ratio,
                            xor_lambda,
                            axis_exp,
                            min_score,
                        )
                    })
                    .collect()
            };

            scored.sort_unstable_by(|a, b| {
                a.neg_score_r8
                    .total_cmp(&b.neg_score_r8)
                    .then_with(|| a.neg_axes.cmp(&b.neg_axes))
                    .then_with(|| a.neg_slots.cmp(&b.neg_slots))
                    .then_with(|| a.eid.cmp(&b.eid))
            });
            if scored.len() > limit {
                scored.truncate(limit);
            }

            scored
                .into_iter()
                .map(|item| {
                    (
                        item.eid,
                        item.score,
                        item.covered_axes_cnt,
                        item.matched_slots_cnt,
                        item.matches,
                        item.conflict_indices,
                    )
                })
                .collect()
        });

        Ok(out)
    }

    /// Parallel multi-query top-K cohort similarity matrix over an entire entity corpus
    /// (e.g. 20,750 patients) using an inverted ancestor/descendant posting index + Rayon.
    #[allow(clippy::too_many_arguments)]
    fn score_cohort_topk_matrix(
        &self,
        py: Python<'_>,
        query_entity_ids: Vec<i64>,
        corpus_entities: Vec<(i64, Vec<i64>)>,
        auth_term_ids: Vec<i64>,
        profile_term_ids: Vec<i64>,
        mode: &str,
        axis_scoped_excess: bool,
        theta: f64,
        routing_decay: f64,
        rel_sideways_decay: f64,
        min_ratio: f64,
        axis_exp: f64,
        min_score: f64,
        top_k: usize,
        candidate_pool_size: usize,
    ) -> PyResult<Vec<(i64, Vec<(i64, f64)>)>> {
        let sim_mode = SimMode::from_str(mode)
            .ok_or_else(|| PyValueError::new_err(format!("Unsupported mode: {mode}")))?;
        if query_entity_ids.is_empty() || corpus_entities.is_empty() || top_k == 0 {
            return Ok(Vec::new());
        }

        let out = py.allow_threads(|| {
            let w = self.words_per_mask;
            let mut auth_bits = vec![0u64; w];
            for t in auth_term_ids {
                if let Some(u) = self.tid_to_idx(t) {
                    let uu = u as usize;
                    auth_bits[uu >> 6] |= 1u64 << (uu & 63);
                }
            }
            let mut profile_pos_bits = vec![0u64; w];
            for t in profile_term_ids {
                if let Some(u) = self.tid_to_idx(t) {
                    let uu = u as usize;
                    if self.ic[uu] > 0.0 {
                        profile_pos_bits[uu >> 6] |= 1u64 << (uu & 63);
                    }
                }
            }

            // Pre-reduce every entity in the corpus once in parallel and build an inverted
            // ancestor posting list `anc_postings[anc_u] -> Vec<(corp_idx, max_leaf_ic)>`.
            let reduced_corpus: Vec<(i64, Vec<i64>, Vec<u32>)> = corpus_entities
                .into_par_iter()
                .filter_map(|(eid, raw_tids)| {
                    let mut leaves: Vec<u32> = raw_tids
                        .iter()
                        .filter_map(|&t| self.tid_to_idx(t))
                        .filter(|&u| {
                            let uu = u as usize;
                            ((profile_pos_bits[uu >> 6] >> (uu & 63)) & 1) != 0
                        })
                        .collect();
                    if leaves.is_empty() {
                        return None;
                    }
                    self.reduce_indices_in_place(&mut leaves);
                    if leaves.is_empty() {
                        return None;
                    }
                    Some((eid, raw_tids, leaves))
                })
                .collect();

            let mut eid_to_cidx: HashMap<i64, usize> =
                HashMap::with_capacity(reduced_corpus.len());
            let mut postings: Vec<Vec<u32>> = vec![Vec::new(); self.n_terms];
            for (c_idx, (eid, _raw, leaves)) in reduced_corpus.iter().enumerate() {
                eid_to_cidx.insert(*eid, c_idx);
                let mut touched_ancs: Vec<u32> = Vec::new();
                for &leaf_u in leaves {
                    let start = self.anc_offsets[leaf_u as usize] as usize;
                    let end = self.anc_offsets[leaf_u as usize + 1] as usize;
                    for &a in &self.anc_flat[start..end] {
                        let au = a as usize;
                        if self.ic[au] > 0.0
                            && ((auth_bits[au >> 6] >> (au & 63)) & 1) != 0
                            && !touched_ancs.contains(&a)
                        {
                            touched_ancs.push(a);
                        }
                    }
                }
                for a in touched_ancs {
                    postings[a as usize].push(c_idx as u32);
                }
            }

            let pool_cap = candidate_pool_size.max(top_k * 4);
            let empty_conflicts: Vec<(usize, f64, ConflictMatcher)> = Vec::new();

            query_entity_ids
                .par_iter()
                .map(|&q_eid| {
                    let q_cidx = match eid_to_cidx.get(&q_eid) {
                        Some(&idx) => idx,
                        None => return (q_eid, Vec::new()),
                    };
                    let (_qe, _qraw, q_leaves) = &reduced_corpus[q_cidx];
                    if q_leaves.is_empty() {
                        return (q_eid, Vec::new());
                    }

                    let mut prep_slots: Vec<PreparedSlot> = Vec::with_capacity(q_leaves.len());
                    let mut all_q_anc_auth_bits = vec![0u64; q_leaves.len() * w];
                    let mut query_axes_set: HashSet<i64> = HashSet::new();
                    let mut s_query = 0.0f64;

                    for (s_idx, &q_u32) in q_leaves.iter().enumerate() {
                        let qu = q_u32 as usize;
                        let w_i = self.ic[qu];
                        let ax_id = self.axis_id[qu];
                        s_query += w_i;
                        query_axes_set.insert(ax_id);
                        let off = s_idx * w;
                        for word_i in 0..w {
                            all_q_anc_auth_bits[off + word_i] =
                                self.anc_bits[qu * w + word_i] & auth_bits[word_i];
                        }
                        prep_slots.push(PreparedSlot {
                            s_idx,
                            q_u32,
                            ax_id,
                            w_i,
                            q_anc_auth_offset: off,
                        });
                    }
                    let total_axes = query_axes_set.len();

                    // Phase-1 in-memory IC posting accumulation over shared informative ancestors
                    let mut rough_scores: HashMap<u32, f64> = HashMap::new();
                    for slot in &prep_slots {
                        let start = self.anc_offsets[slot.q_u32 as usize] as usize;
                        let end = self.anc_offsets[slot.q_u32 as usize + 1] as usize;
                        for &a in &self.anc_flat[start..end] {
                            let au = a as usize;
                            let ic_a = self.ic[au];
                            if ic_a <= 0.0 {
                                continue;
                            }
                            // Skip ultra-broad organ roots (>40% of corpus) unless few leaves
                            let plist = &postings[au];
                            if plist.len() * 2 > reduced_corpus.len() && prep_slots.len() >= 3 {
                                continue;
                            }
                            for &cand_cidx in plist {
                                if (cand_cidx as usize) != q_cidx {
                                    *rough_scores.entry(cand_cidx).or_insert(0.0) += ic_a;
                                }
                            }
                        }
                    }

                    let mut pool: Vec<(u32, f64)> = rough_scores.into_iter().collect();
                    pool.sort_unstable_by(|a, b| {
                        b.1.total_cmp(&a.1).then_with(|| a.0.cmp(&b.0))
                    });
                    if pool.len() > pool_cap {
                        pool.truncate(pool_cap);
                    }

                    let mut scored: Vec<ScoredCandidate> = pool
                        .into_iter()
                        .filter_map(|(c_idx_u32, _)| {
                            let (c_eid, c_raw, _c_leaves) = &reduced_corpus[c_idx_u32 as usize];
                            self.score_single_candidate(
                                *c_eid,
                                c_raw,
                                &prep_slots,
                                &all_q_anc_auth_bits,
                                &profile_pos_bits,
                                &empty_conflicts,
                                &query_axes_set,
                                total_axes,
                                s_query,
                                sim_mode,
                                false,
                                axis_scoped_excess,
                                theta,
                                routing_decay,
                                0.0,
                                rel_sideways_decay,
                                min_ratio,
                                0.0,
                                axis_exp,
                                min_score,
                            )
                        })
                        .collect();

                    scored.sort_unstable_by(|a, b| {
                        a.neg_score_r8
                            .total_cmp(&b.neg_score_r8)
                            .then_with(|| a.neg_axes.cmp(&b.neg_axes))
                            .then_with(|| a.neg_slots.cmp(&b.neg_slots))
                            .then_with(|| a.eid.cmp(&b.eid))
                    });
                    if scored.len() > top_k {
                        scored.truncate(top_k);
                    }
                    let hits = scored
                        .into_iter()
                        .map(|item| (item.eid, round_ties_even_dec(item.score, 1e4)))
                        .collect();
                    (q_eid, hits)
                })
                .collect()
        });

        Ok(out)
    }
}

#[pyfunction]
fn version() -> &'static str {
    env!("CARGO_PKG_VERSION")
}

#[pymodule]
fn edw_accel(_py: Python<'_>, m: &PyModule) -> PyResult<()> {
    m.add_class::<TermICIndex>()?;
    m.add_class::<Float16VectorIndex>()?;
    m.add_class::<SurfaceAutolinker>()?;
    m.add_function(wrap_pyfunction!(batch_cosine_f16, m)?)?;
    m.add_function(wrap_pyfunction!(version, m)?)?;
    m.add("DIR_SAME", DIR_SAME)?;
    m.add("DIR_BROADER", DIR_BROADER)?;
    m.add("DIR_NARROWER", DIR_NARROWER)?;
    m.add("DIR_SIDEWAYS", DIR_SIDEWAYS)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sample_index() -> TermICIndex {
        // 1: root (OR, ic=0.0, lvl=0)
        // 2: neuro (OR, ic=1.5, lvl=1, anc=[1,2])
        // 3: neuropathy (OR, ic=3.2, lvl=2, anc=[1,2,3])
        // 4: sord_neuropathy (OR, ic=5.0, lvl=3, anc=[1,2,3,4])
        // 5: epilepsy (OR, ic=3.4, lvl=2, anc=[1,2,5])
        // 10: sex_xor (XOR, ic=0.1, lvl=0, anc=[10])
        // 11: male (OR, ic=0.8, lvl=1, anc=[10,11])
        // 12: female (OR, ic=0.8, lvl=1, anc=[10,12])
        // -1: virtual Disease target under neuropathy (ic=5.5, lvl=3, anc=[1,2,3,-1])
        let tids = vec![1, 2, 3, 4, 5, 10, 11, 12, -1];
        let ic = vec![0.0, 1.5, 3.2, 5.0, 3.4, 0.1, 0.8, 0.8, 5.5];
        let ic_r12 = ic.clone();
        let level = vec![0, 1, 2, 3, 2, 0, 1, 1, 3];
        let tree_id = vec![1, 1, 1, 1, 1, 2, 2, 2, 1];
        let lft = vec![1, 2, 3, 4, 7, 1, 2, 4, 3];
        let axis_id = vec![1, 1, 1, 1, 1, 10, 10, 10, 99];
        let is_xor = vec![false, false, false, false, false, true, false, false, false];
        let ancs = vec![
            vec![1],
            vec![1, 2],
            vec![1, 2, 3],
            vec![1, 2, 3, 4],
            vec![1, 2, 5],
            vec![10],
            vec![10, 11],
            vec![10, 12],
            vec![1, 2, 3, -1],
        ];
        TermICIndex::build_core(tids, ic, ic_r12, level, tree_id, lft, axis_id, is_xor, ancs)
            .expect("index builds")
    }

    #[test]
    fn test_reduce_and_mica_and_xor_block() {
        let idx = sample_index();
        // Redundant ancestors [2, 3] dropped when 4 is present; negative virtual ID -1 supported
        let mut seeds = vec![
            idx.tid_to_idx(2).unwrap(),
            idx.tid_to_idx(3).unwrap(),
            idx.tid_to_idx(4).unwrap(),
            idx.tid_to_idx(-1).unwrap(),
        ];
        idx.reduce_indices_in_place(&mut seeds);
        let reduced_tids: Vec<i64> = seeds.iter().map(|&u| idx.tid[u as usize]).collect();
        assert_eq!(reduced_tids, vec![-1, 4]);

        let w = idx.words_per_mask;
        let auth_bits = vec![u64::MAX; w];

        // Sideways between 4 (sord, ic=5.0) and 5 (epilepsy, ic=3.4) -> MICA is 2 (neuro, ic=1.5)
        let q4 = idx.tid_to_idx(4).unwrap();
        let c5 = idx.tid_to_idx(5).unwrap();
        let q4_bits = &idx.anc_bits[(q4 as usize) * w..(q4 as usize + 1) * w];
        let mut q4_auth = vec![0u64; w];
        for i in 0..w {
            q4_auth[i] = q4_bits[i] & auth_bits[i];
        }
        let (ratio, dir, mica) = idx
            .pair_sim_and_mica(q4, c5, q4_bits, &q4_auth, SimMode::Similarity, 0.82, 0.55)
            .expect("sideways match");
        assert_eq!(dir, DIR_SIDEWAYS);
        assert_eq!(idx.tid[mica as usize], 2);
        assert!((ratio - (2.0 * 1.5 / (5.0 + 3.4))).abs() < 1e-12);

        // XOR split between 11 (male) and 12 (female) via XOR parent 10 -> must return None!
        let q11 = idx.tid_to_idx(11).unwrap();
        let c12 = idx.tid_to_idx(12).unwrap();
        let q11_bits = &idx.anc_bits[(q11 as usize) * w..(q11 as usize + 1) * w];
        let mut q11_auth = vec![0u64; w];
        for i in 0..w {
            q11_auth[i] = q11_bits[i] & auth_bits[i];
        }
        assert!(idx
            .pair_sim_and_mica(q11, c12, q11_bits, &q11_auth, SimMode::Similarity, 0.82, 0.55)
            .is_none());
    }
}
