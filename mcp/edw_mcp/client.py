"""HTTP client, credential loader, term resolver, and Stage-0 fallback for EDW REST API."""
from __future__ import annotations

import base64
import concurrent.futures
import json
import os
import platform
import re
import ssl
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Sequence
from pathlib import Path
from typing import Any


class EdwApiError(RuntimeError):
    def __init__(self, status_code: int, message: str, payload: Any = None):
        super().__init__(f"HTTP {status_code}: {message}")
        self.status_code = status_code
        self.payload = payload


def resolve_credentials(
    *,
    env: dict[str, str] | None = None,
    data_dir: str | Path | None = None,
) -> tuple[str, str]:
    """Resolve (username, password) from env -> macOS Keychain -> PLUGIN_DATA/credentials (0600)."""
    cfg = os.environ if env is None else env
    user = (cfg.get("EDW_USER") or "mcp_analyst").strip()
    pw = (cfg.get("EDW_PASSWORD") or "").strip()
    if pw:
        return user, pw

    keychain_service = (cfg.get("EDW_KEYCHAIN_SERVICE") or "edw-mcp").strip()
    if platform.system() == "Darwin":
        try:
            proc = subprocess.run(
                ["security", "find-generic-password", "-s", keychain_service, "-a", user, "-w"],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                return user, proc.stdout.strip()
        except Exception:
            pass

    cred_path_raw = cfg.get("EDW_CREDENTIALS_FILE")
    if not cred_path_raw and data_dir:
        cred_path_raw = str(Path(data_dir) / "credentials")
    if cred_path_raw:
        cpath = Path(cred_path_raw)
        if cpath.is_file():
            raw = cpath.read_text(encoding="utf-8").strip()
            if ":" in raw and "\n" not in raw:
                u, p = raw.split(":", 1)
                return u.strip() or user, p.strip()
            for line in raw.splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" in line:
                    k, v = line.split("=", 1)
                    k = k.strip()
                    v = v.strip().strip("'\"")
                    if k == "EDW_USER" and v:
                        user = v
                    elif k == "EDW_PASSWORD" and v:
                        pw = v
            if pw:
                return user, pw
            if raw and "=" not in raw:
                return user, raw

    return user, ""


_CYR_MAP = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "shch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}


def slugify_identifier(text: str, prefix: str = "mart", max_len: int = 50) -> str:
    """Convert a human title (RU/EN) into a valid ASCII EDW slug (max 50 chars)."""
    lowered = str(text or "").strip().lower()
    translit = "".join(_CYR_MAP.get(ch, ch) for ch in lowered)
    slug = re.sub(r"[^a-z0-9_-]+", "-", translit).strip("-_")
    slug = re.sub(r"-{2,}", "-", slug)
    if not slug:
        slug = prefix
    return slug[:max_len].rstrip("-_") or prefix


class EdwClient:
    """HTTP client for django-edw REST API (read & authorized CRUD) and domain extensions."""

    def __init__(
        self,
        base_url: str | None = None,
        username: str | None = None,
        password: str | None = None,
        ca_file: str | None = None,
        verify_tls: bool | None = None,
        timeout: float = 10.0,
        data_dir: str | None = None,
    ):
        self.base_url = (base_url or os.environ.get("EDW_BASE_URL") or "http://127.0.0.1:8000").rstrip("/")
        resolved_user, resolved_pw = resolve_credentials(data_dir=data_dir or os.environ.get("EDW_DATA_DIR"))
        self.username = username if username is not None else resolved_user
        self.password = password if password is not None else resolved_pw
        self.timeout = float(os.environ.get("EDW_TIMEOUT", str(timeout)))
        self.ca_file = ca_file if ca_file is not None else os.environ.get("EDW_CA_FILE")
        if verify_tls is None:
            raw_verify = (os.environ.get("EDW_TLS_VERIFY") or "true").strip().lower()
            self.verify_tls = raw_verify not in ("0", "false", "no", "off")
        else:
            self.verify_tls = verify_tls

        self._ssl_ctx = self._build_ssl_context()
        self._server_pivot_supported: bool | None = None
        self._server_facet_counts_supported: bool | None = None
        self._server_similar_supported: bool | None = None
        self._terms_cache: tuple[float, list[dict[str, Any]]] | None = None

    def _build_ssl_context(self) -> ssl.SSLContext | None:
        if not self.base_url.startswith("https://"):
            return None
        if not self.verify_tls:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            return ctx
        if self.ca_file and Path(self.ca_file).is_file():
            return ssl.create_default_context(cafile=self.ca_file)
        return ssl.create_default_context()

    def _auth_header(self) -> str | None:
        if not self.username:
            return None
        token = base64.b64encode(f"{self.username}:{self.password}".encode("utf-8")).decode("ascii")
        return f"Basic {token}"

    @staticmethod
    def _client_node_tag() -> str:
        import re
        import socket

        raw = (os.environ.get("EDW_MCP_CLIENT_NAME") or socket.gethostname().split(".")[0] or "mcp").strip()
        return re.sub(r"[^A-Za-z0-9._-]+", "-", raw).strip("-")[:24] or "mcp"

    def get_json(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        *,
        retries: int = 1,
        extra_headers: dict[str, str] | None = None,
    ) -> tuple[Any, int]:
        """Execute an idempotent GET request and return (parsed_json, raw_byte_length)."""
        rel = path if path.startswith("/") else f"/{path}"
        q: dict[str, Any] = {"format": "json"}
        if params:
            for k, v in params.items():
                if v is not None and v != "":
                    q[k] = v
        sep = "&" if "?" in rel else "?"
        url = f"{self.base_url}{rel}{sep}{urllib.parse.urlencode(q, doseq=True)}"

        headers = {
            "Accept": "application/json",
            "User-Agent": f"edw-mcp/0.2.0 (node={self._client_node_tag()})",
        }
        auth = self._auth_header()
        if auth:
            headers["Authorization"] = auth
        if extra_headers:
            headers.update(extra_headers)

        last_exc: Exception | None = None
        for attempt in range(max(1, retries + 1)):
            req = urllib.request.Request(url, headers=headers, method="GET")
            try:
                with urllib.request.urlopen(req, timeout=self.timeout, context=self._ssl_ctx) as resp:
                    raw = resp.read()
                    data = json.loads(raw.decode("utf-8"))
                    return data, len(raw)
            except urllib.error.HTTPError as exc:
                raw_err = exc.read()
                try:
                    parsed = json.loads(raw_err.decode("utf-8", errors="replace"))
                    detail = parsed.get("detail") if isinstance(parsed, dict) else parsed
                    msg = json.dumps(detail or parsed, ensure_ascii=False)
                except Exception:
                    parsed = None
                    msg = raw_err.decode("utf-8", errors="replace")[:300] or str(exc.reason)
                raise EdwApiError(exc.code, msg, payload=parsed) from exc
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_exc = exc
                if attempt < retries:
                    time.sleep(0.2 * (attempt + 1))
                    continue
                raise EdwApiError(503, f"Connection error to {self.base_url}: {exc}") from exc
        raise EdwApiError(503, f"Request failed: {last_exc}")

    def invalidate_terms_cache(self) -> None:
        self._terms_cache = None

    def request_json(
        self,
        method: str,
        path: str,
        body: Any = None,
        params: dict[str, Any] | None = None,
        *,
        extra_headers: dict[str, str] | None = None,
    ) -> tuple[Any, int]:
        """Execute an authenticated JSON write/read request (POST/PUT/PATCH/DELETE/GET)."""
        verb = str(method or "POST").upper()
        if verb == "GET" and body is None:
            return self.get_json(path, params=params, extra_headers=extra_headers)

        rel = path if path.startswith("/") else f"/{path}"
        q: dict[str, Any] = {"format": "json"}
        if params:
            for k, v in params.items():
                if v is not None and v != "":
                    q[k] = v
        sep = "&" if "?" in rel else "?"
        url = f"{self.base_url}{rel}{sep}{urllib.parse.urlencode(q, doseq=True)}"

        headers = {
            "Accept": "application/json",
            "User-Agent": f"edw-mcp/0.2.0 (node={self._client_node_tag()})",
        }
        raw_body: bytes | None = None
        if body is not None:
            raw_body = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"

        auth = self._auth_header()
        if auth:
            headers["Authorization"] = auth
        if extra_headers:
            headers.update(extra_headers)

        req = urllib.request.Request(url, data=raw_body, headers=headers, method=verb)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout, context=self._ssl_ctx) as resp:
                raw = resp.read()
                if "/terms" in rel:
                    self.invalidate_terms_cache()
                if not raw:
                    return None, 0
                return json.loads(raw.decode("utf-8")), len(raw)
        except urllib.error.HTTPError as exc:
            raw_err = exc.read()
            try:
                parsed = json.loads(raw_err.decode("utf-8", errors="replace"))
                detail = parsed.get("detail") if isinstance(parsed, dict) else None
                msg = json.dumps(detail if detail is not None else parsed, ensure_ascii=False)
            except Exception:
                parsed = None
                msg = raw_err.decode("utf-8", errors="replace")[:300] or str(exc.reason)
            raise EdwApiError(exc.code, msg, payload=parsed) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise EdwApiError(503, f"Connection error to {self.base_url}: {exc}") from exc

    # ------------------------------------------------------------------
    # DataMart & Term helpers
    # ------------------------------------------------------------------
    def list_datamarts(self, search: str | None = None) -> tuple[list[dict[str, Any]], int]:
        data, nbytes = self.get_json("/edw/api/data-marts/", {"limit": 200, "search": search})
        if isinstance(data, dict) and "results" in data:
            items = data["results"]
        elif isinstance(data, list):
            items = data
        else:
            items = []
        return list(items), nbytes

    def resolve_datamart(self, ref: str | int) -> dict[str, Any]:
        token = str(ref).strip()
        if not token:
            raise ValueError("data_mart reference is required (slug or id).")
        marts, _ = self.list_datamarts()
        if token.isascii() and token.isdigit():
            pk = int(token)
            for m in marts:
                if int(m.get("id", -1)) == pk:
                    return m
        norm = token.strip("/")
        for m in marts:
            if m.get("slug") == norm or m.get("path") == norm:
                return m
        # Try direct retrieve so server returns 404 if out of scope
        detail, _ = self.get_json(f"/edw/api/data-marts/{urllib.parse.quote(norm)}/")
        return detail

    def _fetch_all_terms(self) -> list[dict[str, Any]]:
        now = time.monotonic()
        if self._terms_cache and (now - self._terms_cache[0]) < 120.0:
            return self._terms_cache[1]
        items: list[dict[str, Any]] = []
        offset = 0
        limit = 500
        while True:
            data, _ = self.get_json("/edw/api/terms/", {"limit": limit, "offset": offset})
            if isinstance(data, dict) and "results" in data:
                batch = data["results"]
                items.extend(batch)
                if not data.get("next") or len(batch) < limit:
                    break
                offset += limit
            elif isinstance(data, list):
                items.extend(data)
                break
            else:
                break
            if len(items) >= 10000:
                break
        self._terms_cache = (now, items)
        return items

    def resolve_term_ref(self, ref: str | int, *, force_negated: bool = False) -> dict[str, Any]:
        """Resolve id | path | slug (with optional leading '-' or '!' NOT prefix) against authorized /edw/api/terms/."""
        raw = str(ref).strip()
        neg = force_negated
        while raw[:1] in ("-", "!"):
            neg = True
            raw = raw[1:].strip()
        token = raw
        if not token:
            raise ValueError("Empty term reference.")
        if token.isascii() and token.isdigit():
            data, _ = self.get_json(f"/edw/api/terms/{int(token)}/")
            out = dict(data)
            out["_negated"] = neg
            return out

        norm = token.strip("/")
        leaf_slug = norm.rsplit("/", 1)[-1]
        # Exact path search first; include `search=leaf_slug` because TermViewSet indexes
        # (`name`, `slug`) via DRF SearchFilter while TermFilter omits `path`/`slug` for E9/R1 safety,
        # and TermSummarySerializer omits `path` (available on TermDetailSerializer `/edw/api/terms/<id>/`).
        by_path, _ = self.get_json("/edw/api/terms/", {"path": norm, "search": leaf_slug, "limit": 50})
        path_hits = by_path.get("results", by_path) if isinstance(by_path, dict) else by_path
        for t in path_hits or []:
            if t.get("path") == norm:
                out = dict(t)
                out["_negated"] = neg
                return out
        if "/" in norm:
            for t in path_hits or []:
                if t.get("slug") == leaf_slug and t.get("id") is not None:
                    detail, _ = self.get_json(f"/edw/api/terms/{int(t['id'])}/")
                    if isinstance(detail, dict) and detail.get("path") == norm:
                        out = dict(detail)
                        out["_negated"] = neg
                        return out

        by_slug, _ = self.get_json("/edw/api/terms/", {"slug": norm, "search": leaf_slug, "limit": 50})
        slug_hits = by_slug.get("results", by_slug) if isinstance(by_slug, dict) else by_slug
        slug_hits = [t for t in (slug_hits or []) if t.get("slug") == norm]
        if len(slug_hits) == 1:
            out = dict(slug_hits[0])
            if not out.get("path"):
                out["path"] = out.get("slug")
            out["_negated"] = neg
            return out
        if len(slug_hits) > 1:
            roots = [t for t in slug_hits if not t.get("parent_id")]
            if len(roots) == 1:
                out = dict(roots[0])
                if not out.get("path"):
                    out["path"] = out.get("slug")
                out["_negated"] = neg
                return out
            paths = ", ".join(str(t.get("path") or t.get("slug")) for t in slug_hits[:5])
            raise ValueError(f"Ambiguous term slug '{token}'; specify full path ({paths}).")

        # Virtual EntityRelation target reference: `<relation_path_or_slug>/<entity_id>` or `<relation>:<entity_id>`
        sep = ":" if ":" in norm else ("/" if "/" in norm else None)
        if sep is not None:
            rel_prefix, ent_part = norm.rsplit(sep, 1)
            rel_prefix = rel_prefix.strip("/")
            ent_part = ent_part.strip()
            if rel_prefix and ent_part.isascii() and ent_part.isdigit() and int(ent_part) > 0:
                try:
                    rel_term = self.resolve_term_ref(rel_prefix)
                except ValueError:
                    rel_term = None
                if rel_term and not rel_term.get("_rel_target_token"):
                    ent_id = int(ent_part)
                    r_path = str(rel_term.get("path") or rel_term.get("slug") or rel_prefix)
                    prefix_sign = "-" if neg else ""
                    return {
                        "id": ent_id,
                        "slug": f"{rel_term.get('slug') or rel_prefix}:{ent_id}",
                        "path": f"{r_path}/{ent_id}",
                        "name": f"{rel_term.get('name') or rel_prefix} #{ent_id}",
                        "_negated": neg,
                        "_rel_target_token": f"{prefix_sign}{rel_term['id']}:{ent_id}",
                    }

        raise ValueError(f"Unknown or unauthorized term reference '{token}'.")

    @staticmethod
    def normalize_subj_csv(subj: list[int | str] | int | str | None) -> str | None:
        if subj in (None, "", []):
            return None
        raw_items = [subj] if isinstance(subj, int) else (
            [p.strip() for p in subj.split(",") if p.strip()] if isinstance(subj, str) else list(subj)
        )
        ids: list[str] = []
        seen: set[int] = set()
        for item in raw_items:
            s = str(item).strip()
            if not s:
                continue
            val = int(s)
            if val <= 0:
                raise ValueError(f"Subject entity id must be positive, got {item!r}.")
            if val not in seen:
                seen.add(val)
                ids.append(str(val))
        return ",".join(ids) if ids else None

    def resolve_filter_clauses(
        self,
        terms: Sequence[str | int] | str | None,
        exclude_terms: Sequence[str | int] | str | None = None,
        rel_targets: Sequence[str | int] | str | None = None,
    ) -> tuple[str | None, str | None, list[dict[str, Any]]]:
        def _split_items(val: Sequence[str | int] | str | None) -> list[str]:
            if not val:
                return []
            if isinstance(val, str):
                return [p.strip() for p in val.split(",") if p.strip()]
            return [str(p).strip() for p in val if str(p).strip()]

        pos_or_signed = _split_items(terms) + _split_items(rel_targets)
        explicit_excl = _split_items(exclude_terms)
        if not pos_or_signed and not explicit_excl:
            return None, None, []

        resolved: list[dict[str, Any]] = []
        ids: list[str] = []
        rel_toks: list[str] = []
        seen_signed: set[str] = set()
        seen_rel: set[str] = set()

        for item in pos_or_signed:
            t = self.resolve_term_ref(item)
            rt = t.get("_rel_target_token")
            if rt:
                if rt not in seen_rel:
                    seen_rel.add(rt)
                    rel_toks.append(str(rt))
                    resolved.append(t)
            else:
                sid = f"-{t['id']}" if t.get("_negated") else str(t["id"])
                if sid not in seen_signed:
                    seen_signed.add(sid)
                    ids.append(sid)
                    resolved.append(t)

        for item in explicit_excl:
            t = self.resolve_term_ref(item, force_negated=True)
            rt = t.get("_rel_target_token")
            if rt:
                if rt not in seen_rel:
                    seen_rel.add(rt)
                    rel_toks.append(str(rt))
                    resolved.append(t)
            else:
                sid = f"-{t['id']}"
                if sid not in seen_signed:
                    seen_signed.add(sid)
                    ids.append(sid)
                    resolved.append(t)

        return (",".join(ids) if ids else None), (",".join(rel_toks) if rel_toks else None), resolved

    def resolve_term_ids_csv(
        self,
        terms: Sequence[str | int] | str | None,
        exclude_terms: Sequence[str | int] | str | None = None,
    ) -> tuple[str | None, list[dict[str, Any]]]:
        def _split_items(val: Sequence[str | int] | str | None) -> list[str]:
            if not val:
                return []
            if isinstance(val, str):
                return [p.strip() for p in val.split(",") if p.strip()]
            return [str(p).strip() for p in val if str(p).strip()]

        pos_or_signed = _split_items(terms)
        explicit_excl = _split_items(exclude_terms)
        if not pos_or_signed and not explicit_excl:
            return None, []

        resolved: list[dict[str, Any]] = []
        ids: list[str] = []
        seen_signed: set[str] = set()

        for item in pos_or_signed:
            t = self.resolve_term_ref(item)
            sid = f"-{t['id']}" if t.get("_negated") else str(t["id"])
            if sid not in seen_signed:
                seen_signed.add(sid)
                ids.append(sid)
                resolved.append(t)

        for item in explicit_excl:
            t = self.resolve_term_ref(item, force_negated=True)
            sid = f"-{t['id']}"
            if sid not in seen_signed:
                seen_signed.add(sid)
                ids.append(sid)
                resolved.append(t)

        return (",".join(ids) if ids else None), resolved

    # ------------------------------------------------------------------
    # Facet Counts & Pivot (Stage 1 server action + Stage 0 fallback)
    # ------------------------------------------------------------------
    def facet_counts(
        self,
        data_mart: str | int,
        *,
        parent: str | int | None = None,
        max_depth: int = 2,
        branch_limit: int = 25,
        scope: str = "authorized",
        terms_csv: str | None = None,
        subj_csv: str | None = None,
        rel_targets_csv: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        search: str | None = None,
        group_by: str | None = None,
        alike: int | None = None,
    ) -> dict[str, Any]:
        dm = self.resolve_datamart(data_mart)
        dm_pk = dm["id"]
        if self._server_facet_counts_supported is not False:
            try:
                payload, _ = self.get_json(
                    f"/edw/api/data-marts/{dm_pk}/entities/facet-counts/",
                    {
                        "parent": parent,
                        "max_depth": max_depth,
                        "branch_limit": branch_limit,
                        "scope": scope,
                        "terms": terms_csv,
                        "subj": subj_csv,
                        "rel_targets": rel_targets_csv,
                        "date_from": date_from,
                        "date_to": date_to,
                        "search": search,
                        "group_by": group_by,
                        "alike": alike,
                    },
                )
                self._server_facet_counts_supported = True
                payload["execution_mode"] = "server_facet_counts"
                return payload
            except EdwApiError as exc:
                if exc.status_code != 404:
                    raise
                self._server_facet_counts_supported = False

        # Stage-0 fallback over existing /terms/tree/ + /entities/?limit=1
        ent_data, _ = self.get_json(
            f"/edw/api/data-marts/{dm_pk}/entities/",
            {"limit": 1, "terms": terms_csv, "search": search, "group_by": group_by, "alike": alike},
        )
        total = int(ent_data.get("count") or 0)
        meta = (ent_data.get("results") or {}).get("meta") or {}
        real_ids = set(meta.get("real_terms_ids") or [])
        tree_params: dict[str, Any] = {"max_depth": max_depth}
        if parent:
            p_term = self.resolve_term_ref(parent)
            tree_params["parent_id"] = p_term["id"]
        tree_data, _ = self.get_json(f"/edw/api/data-marts/{dm_pk}/terms/tree/", tree_params)
        nodes = tree_data if isinstance(tree_data, list) else []

        def convert(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
            out = []
            for n in items[:branch_limit]:
                nid = n.get("id")
                if real_ids and nid not in real_ids:
                    continue
                kids = convert(n.get("children") or [])
                rule_raw = n.get("semantic_rule")
                rule_name = {10: "OR", 20: "XOR", 30: "AND"}.get(rule_raw, str(rule_raw or "OR"))
                out.append({
                    "id": nid,
                    "slug": n.get("slug"),
                    "path": n.get("path"),
                    "name": n.get("name"),
                    "semantic_rule": rule_name,
                    "bucket_semantics": "exclusive" if rule_name == "XOR" else "overlapping",
                    "entity_count": None,
                    "truncated_children_count": max(0, len(n.get("children") or []) - branch_limit),
                    "children": kids,
                })
            return out

        return {
            "data_mart": {"id": dm["id"], "slug": dm.get("slug"), "name": dm.get("name")},
            "scope": scope,
            "max_depth": max_depth,
            "branch_limit": branch_limit,
            "total_distinct_entities": total,
            "facets": convert(nodes),
            "execution_mode": "client_fallback_stage0",
            "telemetry": {
                "entities_aggregated": total,
                "input_concepts_count": 1 if parent else 0,
                "expanded_terms_count": len(real_ids),
                "equivalent_rest_calls": 4,
                "raw_records_exposed": 0,
            },
        }

    def pivot(
        self,
        *,
        data_mart: str | int | None,
        rows: str | int,
        cols: str | int | None = None,
        terms_csv: str | None = None,
        subj_csv: str | None = None,
        rel_targets_csv: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        search: str | None = None,
        group_by: str | None = None,
        alike: int | None = None,
        top_n: int = 30,
        include_empty: bool = False,
    ) -> dict[str, Any]:
        dm = self.resolve_datamart(data_mart) if data_mart else None
        endpoint = (
            f"/edw/api/data-marts/{dm['id']}/entities/pivot/"
            if dm is not None
            else "/edw/api/entities/pivot/"
        )
        if self._server_pivot_supported is not False:
            try:
                payload, _ = self.get_json(
                    endpoint,
                    {
                        "rows": rows,
                        "cols": cols,
                        "terms": terms_csv,
                        "subj": subj_csv,
                        "rel_targets": rel_targets_csv,
                        "date_from": date_from,
                        "date_to": date_to,
                        "search": search,
                        "group_by": group_by,
                        "alike": alike,
                        "top_n": top_n,
                        "include_empty": "true" if include_empty else "false",
                    },
                )
                self._server_pivot_supported = True
                payload["execution_mode"] = "server_pivot"
                return payload
            except EdwApiError as exc:
                if exc.status_code != 404:
                    raise
                self._server_pivot_supported = False

        # Stage-0 client fallback: parallel limit=1 count probes (concurrency=8)
        return self._client_fallback_pivot(
            dm=dm,
            rows=rows,
            cols=cols,
            terms_csv=terms_csv,
            search=search,
            group_by=group_by,
            alike=alike,
            top_n=top_n,
            include_empty=include_empty,
        )

    def _client_fallback_pivot(
        self,
        *,
        dm: dict[str, Any] | None,
        rows: str | int,
        cols: str | int | None,
        terms_csv: str | None,
        search: str | None,
        group_by: str | None = None,
        alike: int | None = None,
        top_n: int,
        include_empty: bool,
    ) -> dict[str, Any]:
        row_parent = self.resolve_term_ref(rows)
        col_parent = self.resolve_term_ref(cols) if cols else None
        all_terms = self._fetch_all_terms()
        row_children = [t for t in all_terms if t.get("parent_id") == row_parent["id"]]
        col_children = [t for t in all_terms if col_parent and t.get("parent_id") == col_parent["id"]]

        ent_url = f"/edw/api/data-marts/{dm['id']}/entities/" if dm else "/edw/api/entities/"
        base_terms = [t for t in (terms_csv or "").split(",") if t]

        def count_for(extra_ids: list[int]) -> int:
            merged = ",".join(base_terms + [str(i) for i in extra_ids])
            data, _ = self.get_json(
                ent_url,
                {
                    "limit": 1,
                    "facets": "false",
                    "terms": merged or None,
                    "search": search,
                    "group_by": group_by,
                    "alike": alike,
                },
            )
            return int(data.get("count") or 0)

        total_distinct = count_for([])
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            row_counts = list(pool.map(lambda r: count_for([r["id"]]), row_children))

        paired_rows = list(zip(row_children, row_counts))
        if not include_empty:
            paired_rows = [(r, c) for r, c in paired_rows if c > 0]
        row_rule = {10: "OR", 20: "XOR", 30: "AND"}.get(row_parent.get("semantic_rule"), "OR")
        if row_rule != "XOR":
            paired_rows.sort(key=lambda rc: -rc[1])
        paired_rows = paired_rows[:top_n]
        sel_rows = [r for r, _ in paired_rows]
        row_totals = [c for _, c in paired_rows]

        if col_parent:
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                col_counts = list(pool.map(lambda c: count_for([c["id"]]), col_children))
            paired_cols = list(zip(col_children, col_counts))
            if not include_empty:
                paired_cols = [(c, cnt) for c, cnt in paired_cols if cnt > 0]
            col_rule = {10: "OR", 20: "XOR", 30: "AND"}.get(col_parent.get("semantic_rule"), "OR")
            if col_rule != "XOR":
                paired_cols.sort(key=lambda cc: -cc[1])
            paired_cols = paired_cols[:top_n]
            sel_cols = [c for c, _ in paired_cols]
            col_totals = [cnt for _, cnt in paired_cols]

            pairs = [(r["id"], c["id"]) for r in sel_rows for c in sel_cols]
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                flat_counts = list(pool.map(lambda rc: count_for([rc[0], rc[1]]), pairs))
            matrix: list[list[int]] = []
            idx = 0
            for _ in sel_rows:
                row_vals = []
                for _ in sel_cols:
                    row_vals.append(flat_counts[idx])
                    idx += 1
                matrix.append(row_vals)
            cols_sem = "exclusive" if col_rule == "XOR" else "overlapping"
        else:
            sel_cols = []
            col_totals = []
            matrix = [[c] for c in row_totals]
            col_rule = None
            cols_sem = None

        rows_sem = "exclusive" if row_rule == "XOR" else "overlapping"
        overall_sem = "exclusive" if (rows_sem == "exclusive" and (cols_sem in (None, "exclusive"))) else "overlapping"

        return {
            "data_mart": {"id": dm["id"], "slug": dm.get("slug"), "name": dm.get("name")} if dm else None,
            "rows_axis": {
                "id": row_parent["id"],
                "slug": row_parent.get("slug"),
                "path": row_parent.get("path"),
                "name": row_parent.get("name"),
                "semantic_rule": row_rule,
                "bucket_semantics": rows_sem,
            },
            "cols_axis": {
                "id": col_parent["id"],
                "slug": col_parent.get("slug"),
                "path": col_parent.get("path"),
                "name": col_parent.get("name"),
                "semantic_rule": col_rule,
                "bucket_semantics": cols_sem,
            } if col_parent else None,
            "bucket_semantics": overall_sem,
            "rows": [{"id": t["id"], "slug": t.get("slug"), "path": t.get("path"), "name": t.get("name")} for t in sel_rows],
            "cols": [{"id": t["id"], "slug": t.get("slug"), "path": t.get("path"), "name": t.get("name")} for t in sel_cols],
            "matrix": matrix,
            "row_totals": row_totals,
            "col_totals": col_totals,
            "total_distinct_entities": total_distinct,
            "unassigned_count": {"rows": None, "cols": None},
            "small_cells_suppressed": False,
            "execution_mode": "client_fallback_stage0",
            "telemetry": {
                "entities_aggregated": total_distinct,
                "input_concepts_count": 1 + (1 if col_parent else 0),
                "expanded_terms_count": len(row_children) + len(col_children),
                "equivalent_rest_calls": max(1, len(row_children) * max(1, len(col_children))) + 2,
                "raw_records_exposed": 0,
            },
        }

    def find_similar(
        self,
        *,
        data_mart: str | int,
        similar_to_entity: int | None = None,
        like_terms: Sequence[str | int] | str | None = None,
        mode: str = "similarity",
        terms_csv: str | None = None,
        search: str | None = None,
        group_by: str | None = None,
        strict_xor: bool = False,
        min_score: float = 0.05,
        limit: int = 10,
    ) -> tuple[dict[str, Any], int]:
        dm = self.resolve_datamart(data_mart)
        like_resolved: list[dict[str, Any]] = []
        if like_terms:
            raw_items = [like_terms] if isinstance(like_terms, (str, int)) else list(like_terms)
            for item in raw_items:
                s = str(item).strip()
                if not s:
                    continue
                if s.startswith(("!", "-")):
                    raise ValueError(
                        "В 'like_terms' нельзя передавать отрицания ('!'/'-'); используйте 'exclude_terms'."
                    )
                t_obj = self.resolve_term_ref(s)
                like_resolved.append(t_obj)

        if similar_to_entity is None and not like_resolved:
            raise ValueError("Укажите 'similar_to_entity' (ID объекта-эталона) и/или 'like_terms'.")

        like_csv = ",".join(str(t["id"]) for t in like_resolved) if like_resolved else None
        endpoint = f"/edw/api/data-marts/{dm['id']}/entities/similar/"

        if self._server_similar_supported is not False:
            try:
                payload, raw_bytes = self.get_json(
                    endpoint,
                    {
                        "similar_to": similar_to_entity,
                        "like_terms": like_csv,
                        "mode": mode,
                        "terms": terms_csv,
                        "search": search,
                        "group_by": group_by,
                        "strict_xor": "true" if strict_xor else "false",
                        "min_score": min_score,
                        "limit": limit,
                    },
                )
                self._server_similar_supported = True
                payload["execution_mode"] = "server_similar"
                return payload, raw_bytes
            except EdwApiError as exc:
                if exc.status_code != 404 or (
                    isinstance(exc.payload, dict) and "Source entity" in str(exc.payload.get("detail", ""))
                ):
                    raise
                self._server_similar_supported = False

        # Stage-0 client fallback for legacy servers without /entities/similar/
        return self._client_fallback_similar(
            dm=dm,
            similar_to_entity=similar_to_entity,
            like_resolved=like_resolved,
            mode=mode,
            terms_csv=terms_csv,
            search=search,
            group_by=group_by,
            min_score=min_score,
            limit=limit,
        )

    def _client_fallback_similar(
        self,
        *,
        dm: dict[str, Any],
        similar_to_entity: int | None,
        like_resolved: list[dict[str, Any]],
        mode: str,
        terms_csv: str | None,
        search: str | None,
        group_by: str | None,
        min_score: float,
        limit: int,
    ) -> tuple[dict[str, Any], int]:
        slot_terms = list(like_resolved)
        source_payload = None
        total_raw_bytes = 0

        if similar_to_entity is not None:
            src_detail, b_src = self.get_json(f"/edw/api/entities/{int(similar_to_entity)}/")
            total_raw_bytes += b_src
            source_payload = {
                "id": src_detail.get("id", int(similar_to_entity)),
                "entity_name": src_detail.get("entity_name") or f"#{similar_to_entity}",
            }
            all_by_id = {int(t["id"]): t for t in self._fetch_all_terms()}
            for tid in src_detail.get("terms_ids") or src_detail.get("active_terms_ids") or []:
                t_obj = all_by_id.get(int(tid))
                if t_obj and not str(t_obj.get("path") or t_obj.get("slug") or "").startswith(
                    ("added-", "entity")
                ):
                    slot_terms.append(t_obj)

        dedup_slots: list[dict[str, Any]] = []
        seen_ids: set[int] = set()
        for t in slot_terms:
            tid = int(t["id"])
            if tid not in seen_ids:
                seen_ids.add(tid)
                dedup_slots.append(t)

        ent_url = f"/edw/api/data-marts/{dm['id']}/entities/"
        base_terms = [x for x in (terms_csv or "").split(",") if x]
        hits_by_id: dict[int, dict[str, Any]] = {}
        matched_by_id: dict[int, list[dict[str, Any]]] = {}

        for slot in dedup_slots[:12]:
            merged_terms = ",".join(base_terms + [str(slot["id"])])
            page, b_page = self.get_json(
                ent_url,
                {
                    "terms": merged_terms,
                    "search": search,
                    "group_by": group_by,
                    "limit": min(50, max(limit * 2, 20)),
                    "facets": "false",
                },
            )
            total_raw_bytes += b_page
            res = page.get("results") or {}
            objs = res.get("objects") if isinstance(res, dict) else res
            for obj in objs or []:
                oid = int(obj["id"])
                if similar_to_entity is not None and oid == int(similar_to_entity):
                    continue
                hits_by_id[oid] = obj
                matched_by_id.setdefault(oid, []).append(slot)

        total_slots = max(1, len(dedup_slots[:12]))
        ranked: list[dict[str, Any]] = []
        for oid, obj in hits_by_id.items():
            m_slots = matched_by_id.get(oid, [])
            score = round(len(m_slots) / float(total_slots), 4)
            if score < min_score:
                continue
            m_ids = {int(s["id"]) for s in m_slots}
            ranked.append({
                "entity": obj,
                "similarity": {
                    "score": score,
                    "score_pct": round(score * 100.0, 1),
                    "matched_slots": len(m_slots),
                    "total_slots": total_slots,
                    "covered_axes": 1 if m_slots else 0,
                    "total_axes": 1,
                    "exact_matches": [
                        {"term_id": int(s["id"]), "path": s.get("path"), "name": s.get("name"), "ic": 1.0}
                        for s in m_slots
                    ],
                    "generalized_matches": [],
                    "missing_terms": [
                        str(s.get("name") or s.get("slug"))
                        for s in dedup_slots[:12]
                        if int(s["id"]) not in m_ids
                    ],
                    "xor_conflicts": [],
                },
            })

        ranked.sort(key=lambda r: (-r["similarity"]["score"], int(r["entity"]["id"])))
        ranked = ranked[:limit]
        theta = {"similarity": 0.75, "routing": 1.0, "symmetric": 0.5}.get(mode, 0.75)
        payload = {
            "data_mart": {"id": dm["id"], "slug": dm.get("slug"), "name": dm.get("name")},
            "mode": mode,
            "asymmetry_theta": theta,
            "source_entity": source_payload,
            "query_profile": {
                "slots_count": len(dedup_slots[:12]),
                "axes_count": 1 if dedup_slots else 0,
                "slots": [
                    {
                        "term_id": int(s["id"]),
                        "slug": s.get("slug"),
                        "path": s.get("path"),
                        "name": s.get("name"),
                        "ic": 1.0,
                        "axis": (str(s.get("path") or "").split("/")[0] or str(s.get("slug") or "")),
                    }
                    for s in dedup_slots[:12]
                ],
            },
            "total_distinct_entities": len(hits_by_id),
            "count": len(ranked),
            "results": ranked,
            "execution_mode": "client_fallback_stage0",
            "telemetry": {
                "entities_aggregated": len(hits_by_id),
                "candidate_pool_evaluated": len(hits_by_id),
                "input_concepts_count": len(dedup_slots[:12]),
                "expanded_terms_count": len(dedup_slots[:12]),
                "equivalent_rest_calls": len(dedup_slots[:12]) + 2,
                "raw_records_exposed": len(ranked),
            },
        }
        return payload, max(total_raw_bytes, 1024)

    # ------------------------------------------------------------------
    # Neuro-Symbolic System-One AI (`edw.ai`) Co-Processor & Registry
    # ------------------------------------------------------------------

    def s1_classify(self, payload: dict[str, Any]) -> tuple[dict[str, Any], int]:
        data, raw_bytes = self.request_json("POST", "/edw/api/ai/classify/", body=payload)
        return (data if isinstance(data, dict) else {}), raw_bytes

    def manage_s1_models(self, payload: dict[str, Any]) -> tuple[dict[str, Any], int]:
        action = str(payload.get("action") or "status").strip().lower()
        if action in ("status", "list"):
            data, raw_bytes = self.get_json(
                "/edw/api/ai/models/",
                params={"limit": payload.get("limit", 20)},
            )
            return (data if isinstance(data, dict) else {}), raw_bytes
        data, raw_bytes = self.request_json("POST", "/edw/api/ai/models/", body=payload)
        return (data if isinstance(data, dict) else {}), raw_bytes

    def export_s1_dataset(
        self,
        *,
        limit: int = 200,
        only_paired_or_gold: bool = False,
        only_gold: bool = False,
        include_records: bool = False,
        since_trace_id: int = 0,
    ) -> tuple[dict[str, Any], int]:
        data, raw_bytes = self.get_json(
            "/edw/api/ai/dataset/",
            params={
                "limit": max(1, min(int(limit or 200), 2000)),
                "only_paired_or_gold": "1" if only_paired_or_gold else "0",
                "only_gold": "1" if only_gold else "0",
                "include_records": "1" if include_records else "0",
                "since_trace_id": max(0, int(since_trace_id or 0)),
            },
        )
        return (data if isinstance(data, dict) else {}), raw_bytes

    # ------------------------------------------------------------------
    # Ontology-Grounded Hybrid RAG (`edw.knowledge`)
    # ------------------------------------------------------------------

    def knowledge_search(self, payload: dict[str, Any]) -> tuple[dict[str, Any], int]:
        data, raw_bytes = self.request_json("POST", "/edw/api/knowledge/search/", body=payload)
        return (data if isinstance(data, dict) else {}), raw_bytes

    def knowledge_status(self, *, fresh: bool = False) -> tuple[dict[str, Any], int]:
        params = {"fresh": "1"} if fresh else None
        data, raw_bytes = self.get_json("/edw/api/knowledge/status/", params=params)
        return (data if isinstance(data, dict) else {}), raw_bytes
