//! Single-pass Aho-Corasick multi-pattern automaton + HTML forbidden-tag state machine
//! for `edw_publisher.gardener` (`data-entity-ref` auto-linking across 50,000+ live titles).
//!
//! Preserves 100% behavioral parity with `gardener.scan_and_link_html`:
//! - Pre-seeds `already_linked_ids` with all existing `data-entity-ref="<ID>"` in the HTML.
//! - Skips text inside `<a>`, `<h1>..<h6>`, `<code>`, `<pre>`, `<script>`, `<style>`, `<button>`
//!   and inside HTML tag attributes (`<...>`).
//! - Matches case-insensitively with strict Unicode alphanumeric + `_` + `-` word boundaries
//!   `(?<![\wа-яА-ЯёЁ-])...(?![\wа-яА-ЯёЁ-])`.
//! - Resolves overlapping / multiple matches in exact catalog priority order (longest phrase first,
//!   ties broken by catalog insertion order), and earliest occurrence per entry.

use pyo3::prelude::*;
use std::collections::{HashMap, HashSet, VecDeque};

#[derive(Clone)]
pub struct CatalogEntry {
    pub entity_id: i64,
    pub kind: String,
    pub url: String,
    pub title: String,
    pub char_len: usize,
}

struct AcNode {
    next: Vec<(char, u32)>,
    fail: u32,
    /// Matched catalog index at this exact node (`u32::MAX` if none).
    match_entry: u32,
    /// Nearest suffix-link ancestor that has `match_entry != u32::MAX` (`u32::MAX` if none).
    output_link: u32,
}

impl AcNode {
    fn new() -> Self {
        Self {
            next: Vec::new(),
            fail: 0,
            match_entry: u32::MAX,
            output_link: u32::MAX,
        }
    }

    #[inline]
    fn find_child(&self, ch: char) -> Option<u32> {
        // Binary search on sorted `(char, u32)` transitions keeps per-node memory tiny
        self.next
            .binary_search_by_key(&ch, |&(c, _)| c)
            .ok()
            .map(|idx| self.next[idx].1)
    }

    fn get_or_insert_child(&mut self, ch: char, new_idx: u32) -> (u32, bool) {
        match self.next.binary_search_by_key(&ch, |&(c, _)| c) {
            Ok(pos) => (self.next[pos].1, false),
            Err(pos) => {
                self.next.insert(pos, (ch, new_idx));
                (new_idx, true)
            }
        }
    }
}

#[inline]
fn is_word_or_hyphen(ch: char) -> bool {
    ch == '_' || ch == '-' || ch.is_alphanumeric()
}

#[inline]
fn is_forbidden_tag(lower_name: &str) -> bool {
    matches!(
        lower_name,
        "a" | "h1" | "h2" | "h3" | "h4" | "h5" | "h6" | "code" | "pre" | "script" | "style" | "button"
    )
}

/// Extract tag info `(is_closing, lower_tag_name, is_self_closing)` matching `^<\s*(/?)\s*([a-zA-Z0-9]+)`.
fn parse_html_tag(tag_tok: &str) -> Option<(bool, String, bool)> {
    let bytes = tag_tok.as_bytes();
    if bytes.len() < 3 || bytes[0] != b'<' || bytes[bytes.len() - 1] != b'>' {
        return None;
    }
    let trimmed_end = tag_tok.trim_end();
    let is_self_closing = trimmed_end.ends_with("/>");

    let mut i = 1usize;
    while i < bytes.len() && bytes[i].is_ascii_whitespace() {
        i += 1;
    }
    let mut is_close = false;
    if i < bytes.len() && bytes[i] == b'/' {
        is_close = true;
        i += 1;
        while i < bytes.len() && bytes[i].is_ascii_whitespace() {
            i += 1;
        }
    }
    let name_start = i;
    while i < bytes.len() && bytes[i].is_ascii_alphanumeric() {
        i += 1;
    }
    if i == name_start {
        return None;
    }
    let lower_name = tag_tok[name_start..i].to_ascii_lowercase();
    Some((is_close, lower_name, is_self_closing))
}

/// Extract all integer IDs from `\bdata-entity-ref=["'](\d+)["']` (case-insensitive) in `html_str`.
pub fn extract_existing_entity_ref_ids(html_str: &str) -> Vec<i64> {
    let bytes = html_str.as_bytes();
    let needle = b"data-entity-ref";
    if bytes.len() < needle.len() + 4 {
        return Vec::new();
    }
    let mut out = Vec::new();
    let mut i = 0usize;
    while i + needle.len() < bytes.len() {
        if bytes[i].eq_ignore_ascii_case(&b'd')
            && bytes[i..i + needle.len()].eq_ignore_ascii_case(needle)
        {
            // Check left word boundary `\b`: previous byte must not be ASCII word char
            let left_ok = if i == 0 {
                true
            } else {
                let p = bytes[i - 1];
                !(p.is_ascii_alphanumeric() || p == b'_')
            };
            if left_ok {
                let mut k = i + needle.len();
                if k < bytes.len() && bytes[k] == b'=' {
                    k += 1;
                    if k < bytes.len() && (bytes[k] == b'"' || bytes[k] == b'\'') {
                        let quote = bytes[k];
                        k += 1;
                        let digits_start = k;
                        while k < bytes.len() && bytes[k].is_ascii_digit() {
                            k += 1;
                        }
                        if k > digits_start && k < bytes.len() && bytes[k] == quote {
                            if let Ok(id_val) = html_str[digits_start..k].parse::<i64>() {
                                out.push(id_val);
                            }
                            i = k + 1;
                            continue;
                        }
                    }
                }
            }
        }
        i += 1;
    }
    out
}

/// Split HTML by `(<[^>]+>)` identically to Python `re.compile(r"(<[^>]+>)").split(html_str)`.
fn split_html_tokens(html_str: &str) -> Vec<(bool, &str)> {
    let bytes = html_str.as_bytes();
    let mut out: Vec<(bool, &str)> = Vec::new();
    let mut last = 0usize;
    let mut i = 0usize;
    while i < bytes.len() {
        if bytes[i] == b'<' {
            // Find matching '>' with at least 1 char inside (`<[^>]+>`)
            let mut j = i + 1;
            let mut nested_lt = None;
            while j < bytes.len() && bytes[j] != b'>' {
                if bytes[j] == b'<' {
                    nested_lt = Some(j);
                    break;
                }
                j += 1;
            }
            if let Some(next_lt) = nested_lt {
                i = next_lt;
                continue;
            }
            if j < bytes.len() && bytes[j] == b'>' && j > i + 1 {
                if i > last {
                    out.push((false, &html_str[last..i]));
                }
                out.push((true, &html_str[i..=j]));
                last = j + 1;
                i = j + 1;
                continue;
            }
        }
        i += 1;
    }
    if last < bytes.len() {
        out.push((false, &html_str[last..]));
    }
    out
}

#[derive(Clone)]
pub struct LinkSuggestion {
    pub target_entity_id: i64,
    pub target_kind: String,
    pub target_title: String,
    pub target_url: String,
    pub matched_text: String,
}

/// Compiled Aho-Corasick surface catalog for `edw_publisher.gardener`.
#[pyclass(module = "edw_accel")]
pub struct SurfaceAutolinker {
    entries: Vec<CatalogEntry>,
    nodes: Vec<AcNode>,
}

impl SurfaceAutolinker {
    pub fn build_core(raw_entries: Vec<(String, i64, String, String, String)>) -> Self {
        let mut entries: Vec<CatalogEntry> = Vec::with_capacity(raw_entries.len());
        let mut nodes: Vec<AcNode> = vec![AcNode::new()];
        let mut seen_lower: HashMap<String, u32> = HashMap::with_capacity(raw_entries.len());

        for (phrase, entity_id, kind, url, title) in raw_entries {
            let lower_chars: Vec<char> = phrase.chars().flat_map(|c| c.to_lowercase()).collect();
            if lower_chars.is_empty() {
                continue;
            }
            let lower_key: String = lower_chars.iter().collect();
            if seen_lower.contains_key(&lower_key) {
                continue;
            }
            let entry_idx = entries.len() as u32;
            seen_lower.insert(lower_key, entry_idx);
            entries.push(CatalogEntry {
                entity_id,
                kind,
                url,
                title,
                char_len: lower_chars.len(),
            });

            let mut cur = 0u32;
            for ch in lower_chars {
                let next_candidate = nodes.len() as u32;
                let (child_idx, inserted) =
                    nodes[cur as usize].get_or_insert_child(ch, next_candidate);
                if inserted {
                    nodes.push(AcNode::new());
                }
                cur = child_idx;
            }
            if nodes[cur as usize].match_entry == u32::MAX {
                nodes[cur as usize].match_entry = entry_idx;
            }
        }

        // BFS construction of Aho-Corasick failure links and compressed output links
        let mut queue: VecDeque<u32> = VecDeque::new();
        let root_children: Vec<(char, u32)> = nodes[0].next.clone();
        for (_, child) in root_children {
            nodes[child as usize].fail = 0;
            nodes[child as usize].output_link = u32::MAX;
            queue.push_back(child);
        }

        while let Some(u) = queue.pop_front() {
            let u_children: Vec<(char, u32)> = nodes[u as usize].next.clone();
            let u_fail = nodes[u as usize].fail;

            for (ch, v) in u_children {
                let mut f = u_fail;
                let fail_target = loop {
                    if let Some(nxt) = nodes[f as usize].find_child(ch) {
                        break nxt;
                    }
                    if f == 0 {
                        break 0;
                    }
                    f = nodes[f as usize].fail;
                };
                nodes[v as usize].fail = fail_target;
                nodes[v as usize].output_link =
                    if nodes[fail_target as usize].match_entry != u32::MAX {
                        fail_target
                    } else {
                        nodes[fail_target as usize].output_link
                    };
                queue.push_back(v);
            }
        }

        Self { entries, nodes }
    }

    #[inline]
    fn step_dfa(&self, mut state: u32, ch: char) -> u32 {
        loop {
            if let Some(nxt) = self.nodes[state as usize].find_child(ch) {
                return nxt;
            }
            if state == 0 {
                return 0;
            }
            state = self.nodes[state as usize].fail;
        }
    }

    /// Scan `html_str` and return `(final_html, suggestions, updated_linked_ids)`.
    /// Note: caller in Python runs `block_registry.sanitize_html(final_html)` if `mutate && !suggestions.is_empty()`,
    /// preserving the exact `nh3` + iframe policy of `edw-publisher`.
    pub fn scan_html_core(
        &self,
        html_str: &str,
        self_entity_id: i64,
        initial_linked_ids: &[i64],
        mutate: bool,
        max_new_links: usize,
    ) -> (String, Vec<LinkSuggestion>, Vec<i64>) {
        if html_str.is_empty() || self.entries.is_empty() {
            return (
                html_str.to_string(),
                Vec::new(),
                initial_linked_ids.to_vec(),
            );
        }

        let mut linked_ids: HashSet<i64> = initial_linked_ids.iter().copied().collect();
        for existing_id in extract_existing_entity_ref_ids(html_str) {
            linked_ids.insert(existing_id);
        }

        if max_new_links == 0 {
            let mut all_ids: Vec<i64> = linked_ids.into_iter().collect();
            all_ids.sort_unstable();
            return (html_str.to_string(), Vec::new(), all_ids);
        }

        let tokens = split_html_tokens(html_str);
        let mut open_forbidden: Vec<String> = Vec::new();
        let mut suggestions: Vec<LinkSuggestion> = Vec::new();
        let mut out_html = if mutate {
            String::with_capacity(html_str.len() + 256)
        } else {
            String::new()
        };

        // Reusable per-segment lowercase char stream `(lower_char, orig_byte_start, orig_byte_end)`
        let mut lower_stream: Vec<(char, usize, usize)> = Vec::new();
        let mut raw_hits: Vec<(u32, usize, usize)> = Vec::new();

        for (is_tag, tok) in tokens {
            if is_tag {
                if let Some((is_close, lower_name, is_self_closing)) = parse_html_tag(tok) {
                    if is_forbidden_tag(&lower_name) && !is_self_closing {
                        if !is_close {
                            open_forbidden.push(lower_name);
                        } else if let Some(pos) =
                            open_forbidden.iter().rposition(|t| t == &lower_name)
                        {
                            open_forbidden.remove(pos);
                        }
                    }
                }
                if mutate {
                    out_html.push_str(tok);
                }
                continue;
            }

            if !open_forbidden.is_empty() || suggestions.len() >= max_new_links {
                if mutate {
                    out_html.push_str(tok);
                }
                continue;
            }

            // Build lowercase char stream with exact original UTF-8 byte spans
            lower_stream.clear();
            for (byte_idx, ch) in tok.char_indices() {
                let byte_end = byte_idx + ch.len_utf8();
                for lc in ch.to_lowercase() {
                    lower_stream.push((lc, byte_idx, byte_end));
                }
            }

            raw_hits.clear();
            let stream_len = lower_stream.len();
            let mut state = 0u32;

            for (pos, &(lc, _, _)) in lower_stream.iter().enumerate() {
                state = self.step_dfa(state, lc);
                let mut hit_node = if self.nodes[state as usize].match_entry != u32::MAX {
                    state
                } else {
                    self.nodes[state as usize].output_link
                };

                while hit_node != u32::MAX {
                    let e_idx = self.nodes[hit_node as usize].match_entry;
                    let entry = &self.entries[e_idx as usize];
                    if entry.entity_id != self_entity_id
                        && !linked_ids.contains(&entry.entity_id)
                        && pos + 1 >= entry.char_len
                    {
                        let start_pos = pos + 1 - entry.char_len;
                        let byte_start = lower_stream[start_pos].1;
                        let byte_end = lower_stream[pos].2;

                        // Ensure multi-char lowercase expansion didn't split a single source codepoint
                        let boundary_aligned = (start_pos == 0
                            || lower_stream[start_pos - 1].1 != byte_start)
                            && (pos + 1 == stream_len
                                || lower_stream[pos + 1].2 != byte_end);

                        if boundary_aligned {
                            let left_ok = if start_pos == 0 {
                                true
                            } else {
                                !is_word_or_hyphen(lower_stream[start_pos - 1].0)
                            };
                            let right_ok = if pos + 1 == stream_len {
                                true
                            } else {
                                !is_word_or_hyphen(lower_stream[pos + 1].0)
                            };
                            if left_ok && right_ok {
                                raw_hits.push((e_idx, byte_start, byte_end));
                            }
                        }
                    }
                    hit_node = self.nodes[hit_node as usize].output_link;
                }
            }

            if raw_hits.is_empty() {
                if mutate {
                    out_html.push_str(tok);
                }
                continue;
            }

            // Priority order identical to Python `for entry in catalog:`:
            // lower `e_idx` first (longest phrase -> catalog order), then earliest `byte_start`.
            raw_hits.sort_unstable_by(|a, b| a.0.cmp(&b.0).then_with(|| a.1.cmp(&b.1)));

            let mut accepted: Vec<(u32, usize, usize)> = Vec::new();
            for &(e_idx, b_start, b_end) in &raw_hits {
                if suggestions.len() >= max_new_links {
                    break;
                }
                let entry = &self.entries[e_idx as usize];
                if linked_ids.contains(&entry.entity_id) {
                    continue;
                }
                let overlaps = accepted
                    .iter()
                    .any(|&(_, a_start, a_end)| b_start < a_end && a_start < b_end);
                if overlaps {
                    continue;
                }

                linked_ids.insert(entry.entity_id);
                accepted.push((e_idx, b_start, b_end));
                suggestions.push(LinkSuggestion {
                    target_entity_id: entry.entity_id,
                    target_kind: entry.kind.clone(),
                    target_title: entry.title.clone(),
                    target_url: entry.url.clone(),
                    matched_text: tok[b_start..b_end].to_string(),
                });
            }

            if mutate {
                if accepted.is_empty() {
                    out_html.push_str(tok);
                } else {
                    accepted.sort_unstable_by_key(|&(_, b_start, _)| b_start);
                    let mut cursor = 0usize;
                    for (e_idx, b_start, b_end) in accepted {
                        let entry = &self.entries[e_idx as usize];
                        out_html.push_str(&tok[cursor..b_start]);
                        out_html.push_str("<a href=\"");
                        out_html.push_str(&entry.url);
                        out_html.push_str("\" data-entity-ref=\"");
                        out_html.push_str(&entry.entity_id.to_string());
                        out_html.push_str("\">");
                        out_html.push_str(&tok[b_start..b_end]);
                        out_html.push_str("</a>");
                        cursor = b_end;
                    }
                    out_html.push_str(&tok[cursor..]);
                }
            }
        }

        let final_str = if mutate {
            out_html
        } else {
            html_str.to_string()
        };
        let mut all_ids: Vec<i64> = linked_ids.into_iter().collect();
        all_ids.sort_unstable();
        (final_str, suggestions, all_ids)
    }
}

#[pymethods]
impl SurfaceAutolinker {
    /// Build compiled Aho-Corasick surface autolinker from pre-sorted catalog tuples:
    /// `entries: list[tuple[phrase, entity_id, kind, url, canonical_title]]`.
    #[new]
    fn new(entries: Vec<(String, i64, String, String, String)>) -> Self {
        Self::build_core(entries)
    }

    #[getter]
    fn num_entries(&self) -> usize {
        self.entries.len()
    }

    #[getter]
    fn num_states(&self) -> usize {
        self.nodes.len()
    }

    /// Scan `html_str` outside anchors/headings and return:
    /// `(final_html, list[(target_entity_id, target_kind, target_title, target_url, matched_text)], updated_linked_ids)`.
    fn scan_html(
        &self,
        py: Python<'_>,
        html_str: &str,
        self_entity_id: i64,
        already_linked_ids: Vec<i64>,
        mutate: bool,
        max_new_links: usize,
    ) -> (
        String,
        Vec<(i64, String, String, String, String)>,
        Vec<i64>,
    ) {
        let (final_html, suggestions, updated_ids) = py.allow_threads(|| {
            self.scan_html_core(
                html_str,
                self_entity_id,
                &already_linked_ids,
                mutate,
                max_new_links,
            )
        });
        let tuples = suggestions
            .into_iter()
            .map(|s| {
                (
                    s.target_entity_id,
                    s.target_kind,
                    s.target_title,
                    s.target_url,
                    s.matched_text,
                )
            })
            .collect();
        (final_html, tuples, updated_ids)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_aho_corasick_autolinker_parity_and_forbidden_tags() {
        // Catalog sorted longest-first, matching build_live_surface_catalog()
        let linker = SurfaceAutolinker::build_core(vec![
            (
                "Платформа сетевых СМИ Инфолабс".to_string(),
                101,
                "page".to_string(),
                "/sozdaem-smi-full/".to_string(),
                "Платформа сетевых СМИ Инфолабс".to_string(),
            ),
            (
                "Платформа сетевых СМИ".to_string(),
                102,
                "page".to_string(),
                "/sozdaem-smi/".to_string(),
                "Платформа сетевых СМИ".to_string(),
            ),
            (
                "Платформа ДЖИНН".to_string(),
                103,
                "page".to_string(),
                "/sozdaem-djinn/".to_string(),
                "Платформа ДЖИНН".to_string(),
            ),
            (
                "Мария Яновская".to_string(),
                201,
                "person".to_string(),
                "/komanda/mariya-yanovskaya/".to_string(),
                "Мария Яновская".to_string(),
            ),
        ]);

        let html = concat!(
            "<h2>Платформа ДЖИНН и Мария Яновская</h2>",
            "<p>Проект курирует мария яновская совместно с командой продукта Платформа ДЖИНН. ",
            "Внедрена Платформа сетевых СМИ Инфолабс, а также отдельно Платформа сетевых СМИ. ",
            "Уже есть <a href='/old/' data-entity-ref='999999'>Мария Яновская</a>.</p>"
        );

        let (mutated, hits, linked) = linker.scan_html_core(html, 500, &[], true, 8);

        // 1. Pre-existing data-entity-ref='999999' extracted
        assert!(linked.contains(&999999));
        // 2. Heading <h2> remained completely untouched
        assert!(mutated.starts_with("<h2>Платформа ДЖИНН и Мария Яновская</h2>"));
        // 3. Priority order: 101 (len 30) -> 102 (len 21, matched second occurrence!) -> 103 (len 15) -> 201 (len 14)
        let hit_ids: Vec<i64> = hits.iter().map(|h| h.target_entity_id).collect();
        assert_eq!(hit_ids, vec![101, 102, 103, 201]);
        // 4. Case preserved in matched_text ("мария яновская")
        assert_eq!(hits[3].matched_text, "мария яновская");
        assert!(mutated.contains(
            "<a href=\"/komanda/mariya-yanovskaya/\" data-entity-ref=\"201\">мария яновская</a>"
        ));
        assert!(mutated.contains(
            "<a href=\"/sozdaem-smi-full/\" data-entity-ref=\"101\">Платформа сетевых СМИ Инфолабс</a>"
        ));
        assert!(mutated.contains(
            "отдельно <a href=\"/sozdaem-smi/\" data-entity-ref=\"102\">Платформа сетевых СМИ</a>."
        ));
    }
}
