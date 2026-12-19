"""Spec-compliant MCP JSON-RPC 2.0 stdio server with MCP Apps (SEP-1865) support."""
from __future__ import annotations

import json
import sys
import traceback
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

MAX_MODEL_TEXT_BYTES = 6000
MAX_STRUCTURED_RESULT_BYTES = 950_000  # Safely under Antigravity's 1 MiB CallToolResult limit
ANALYTICS_RESOURCE_URI = "ui://edw-mcp/analytics.html"
MCP_APP_MIME_TYPE = "text/html;profile=mcp-app"

INLINE_UI_META: dict[str, Any] = {
    "ui": {
        "resourceUri": ANALYTICS_RESOURCE_URI,
        "visibility": ["model", "app"],
    },
    "ui/resourceUri": ANALYTICS_RESOURCE_URI,
}

WORKSPACE_PANE_UI_META: dict[str, Any] = {
    "ui": {
        "resourceUri": ANALYTICS_RESOURCE_URI,
        "visibility": ["model", "app"],
    },
    "ui/resourceUri": ANALYTICS_RESOURCE_URI,
    "com.google.antigravity/ui": {
        "entrypoints": [
            {"type": "aux_pane", "title": "EDW Аналитика"},
            {"type": "global", "title": "EDW Аналитика"},
        ]
    },
}


def clamp_model_text(text: str, limit_bytes: int = MAX_MODEL_TEXT_BYTES, footer: str = "") -> str:
    """Keep text sent to the LLM context window compact while preserving the telemetry footer."""
    footer_part = f"\n\n{footer}" if footer else ""
    budget = max(512, limit_bytes - len(footer_part.encode("utf-8")))
    encoded = text.encode("utf-8")
    if len(encoded) <= budget:
        return text + footer_part
    clipped = encoded[: max(256, budget - 80)].decode("utf-8", errors="ignore").rstrip()
    return f"{clipped}\n… [вывод сокращён для экономии контекста модели]{footer_part}"


@dataclass
class ToolResult:
    text: str
    structured_content: dict[str, Any] | None = None
    is_error: bool = False
    meta: dict[str, Any] | None = None
    images: list[dict[str, str]] | None = None

    def to_mcp_dict(self) -> dict[str, Any]:
        content_blocks: list[dict[str, Any]] = [{"type": "text", "text": self.text}]
        for img in self.images or ():
            b64 = img.get("data")
            if b64:
                content_blocks.append({
                    "type": "image",
                    "data": b64,
                    "mimeType": img.get("mimeType") or "image/webp",
                })
        out: dict[str, Any] = {
            "content": content_blocks,
            "isError": bool(self.is_error),
        }
        if self.structured_content is not None:
            raw_sc = json.dumps(self.structured_content, ensure_ascii=False).encode("utf-8")
            if len(raw_sc) <= MAX_STRUCTURED_RESULT_BYTES:
                out["structuredContent"] = self.structured_content
            else:
                out["structuredContent"] = {
                    "truncated": True,
                    "message": "Результат превышает лимит 1 МиБ; сузьте выборку параметром top_n или фильтрами.",
                }
        if self.meta:
            out["_meta"] = self.meta
        return out


@dataclass
class ToolSpec:
    name: str
    title: str
    description: str
    input_schema: dict[str, Any]
    handler: Callable[[dict[str, Any]], ToolResult]
    meta: dict[str, Any] | None = None
    annotations: dict[str, Any] = field(
        default_factory=lambda: {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        }
    )

    def to_mcp_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "inputSchema": self.input_schema,
            "annotations": self.annotations,
        }
        if self.meta:
            d["_meta"] = self.meta
        return d


@dataclass
class ResourceSpec:
    uri: str
    name: str
    description: str
    mime_type: str
    reader: Callable[[], str]
    meta: dict[str, Any] | None = None

    def to_mcp_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "uri": self.uri,
            "name": self.name,
            "description": self.description,
            "mimeType": self.mime_type,
        }
        if self.meta:
            d["_meta"] = self.meta
        return d


@dataclass
class PromptSpec:
    name: str
    title: str
    description: str
    renderer: Callable[[dict[str, Any]], str | list[dict[str, Any]]]
    arguments: list[dict[str, Any]] = field(default_factory=list)

    def to_mcp_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "arguments": list(self.arguments),
        }


class McpServer:
    """Minimal, zero-external-dependency MCP stdio server supporting tools, resources, prompts & MCP Apps."""

    SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
    VALID_PROFILES = ("full", "journalist", "webmaster", "analyst")

    def __init__(
        self,
        name: str = "edw-mcp",
        version: str = "0.2.0",
        *,
        profile: str = "full",
        explicit_allowlist: Iterable[str] | None = None,
    ):
        self.name = name
        self.version = version
        norm_prof = (profile or "full").strip().lower()
        self.profile = norm_prof if norm_prof in self.VALID_PROFILES else "full"
        self.explicit_allowlist: set[str] | None = (
            {str(t).strip() for t in explicit_allowlist if str(t).strip()}
            if explicit_allowlist is not None
            else None
        )
        self._tools: dict[str, ToolSpec] = {}
        self._resources: dict[str, ResourceSpec] = {}
        self._prompts: dict[str, PromptSpec] = {}
        self._profile_tools: dict[str, set[str]] = {p: set() for p in self.VALID_PROFILES if p != "full"}
        self._instructions: list[str] = []

    @property
    def instructions(self) -> str:
        return "\n\n".join(part for part in self._instructions if part)

    def set_instructions(self, text: str) -> None:
        cleaned = (text or "").strip()
        self._instructions = [cleaned] if cleaned else []

    def append_instructions(self, text: str) -> None:
        cleaned = (text or "").strip()
        if cleaned and cleaned not in self._instructions:
            self._instructions.append(cleaned)

    def register_tool(self, spec: ToolSpec) -> None:
        self._tools[spec.name] = spec

    def register_profile_tools(self, profile_name: str, tool_names: Iterable[str]) -> None:
        key = (profile_name or "").strip().lower()
        if key in self._profile_tools:
            self._profile_tools[key].update(str(n).strip() for n in tool_names if str(n).strip())

    def is_tool_enabled(self, tool_name: str) -> bool:
        if tool_name not in self._tools:
            return False
        if self.explicit_allowlist is not None:
            return tool_name in self.explicit_allowlist
        if self.profile == "full":
            return True
        allowed = self._profile_tools.get(self.profile) or set()
        return tool_name in allowed

    def visible_tools(self) -> list[ToolSpec]:
        return [t for name, t in self._tools.items() if self.is_tool_enabled(name)]

    def register_resource(self, spec: ResourceSpec) -> None:
        self._resources[spec.uri] = spec

    def register_prompt(self, spec: PromptSpec) -> None:
        self._prompts[spec.name] = spec

    def handle_message(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        method = msg.get("method")
        msg_id = msg.get("id")
        params = msg.get("params") or {}

        # Notifications have no id and expect no response
        if msg_id is None:
            return None

        try:
            if method == "initialize":
                client_ver = str(params.get("protocolVersion") or "")
                negotiated = (
                    client_ver
                    if client_ver in self.SUPPORTED_PROTOCOL_VERSIONS
                    else self.SUPPORTED_PROTOCOL_VERSIONS[0]
                )
                init_payload: dict[str, Any] = {
                    "protocolVersion": negotiated,
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"subscribe": False, "listChanged": False},
                        "prompts": {"listChanged": False},
                        "extensions": {
                            "io.modelcontextprotocol/ui": {
                                "mimeTypes": [MCP_APP_MIME_TYPE],
                            }
                        },
                    },
                    "serverInfo": {
                        "name": self.name,
                        "version": self.version,
                        "profile": self.profile,
                    },
                }
                if self.instructions:
                    init_payload["instructions"] = self.instructions
                return self._ok(msg_id, init_payload)

            if method == "ping":
                return self._ok(msg_id, {})

            if method == "tools/list":
                return self._ok(
                    msg_id,
                    {"tools": [t.to_mcp_dict() for t in self.visible_tools()]},
                )

            if method == "tools/call":
                tname = str(params.get("name") or "")
                spec = self._tools.get(tname)
                if spec is None:
                    return self._err(msg_id, -32602, f"Unknown tool: {tname}")
                if not self.is_tool_enabled(tname):
                    return self._err(
                        msg_id,
                        -32602,
                        f"Tool '{tname}' is disabled in active EDW_MCP_PROFILE='{self.profile}'.",
                    )
                args = params.get("arguments") or {}
                if not isinstance(args, dict):
                    return self._err(msg_id, -32602, "Tool arguments must be a JSON object.")
                try:
                    result = spec.handler(args)
                except Exception as exc:
                    err_result = ToolResult(
                        text=f"Ошибка выполнения {tname}: {exc}",
                        is_error=True,
                    )
                    return self._ok(msg_id, err_result.to_mcp_dict())
                return self._ok(msg_id, result.to_mcp_dict())

            if method == "resources/list":
                return self._ok(
                    msg_id,
                    {"resources": [r.to_mcp_dict() for r in self._resources.values()]},
                )

            if method == "resources/templates/list":
                return self._ok(msg_id, {"resourceTemplates": []})

            if method == "resources/read":
                uri = str(params.get("uri") or "")
                res = self._resources.get(uri)
                if res is None:
                    return self._err(msg_id, -32002, f"Resource not found: {uri}")
                content_item: dict[str, Any] = {
                    "uri": res.uri,
                    "mimeType": res.mime_type,
                    "text": res.reader(),
                }
                if res.meta:
                    content_item["_meta"] = res.meta
                return self._ok(msg_id, {"contents": [content_item]})

            if method == "prompts/list":
                return self._ok(
                    msg_id,
                    {"prompts": [p.to_mcp_dict() for p in self._prompts.values()]},
                )

            if method == "prompts/get":
                pname = str(params.get("name") or "")
                pspec = self._prompts.get(pname)
                if pspec is None:
                    return self._err(msg_id, -32602, f"Unknown prompt: {pname}")
                pargs = params.get("arguments") or {}
                if not isinstance(pargs, dict):
                    return self._err(msg_id, -32602, "Prompt arguments must be a JSON object.")
                for arg_def in pspec.arguments:
                    if arg_def.get("required") and not str(pargs.get(arg_def["name"]) or "").strip():
                        return self._err(msg_id, -32602, f"Missing required prompt argument: {arg_def['name']}")
                rendered = pspec.renderer(pargs)
                if isinstance(rendered, str):
                    messages = [{"role": "user", "content": {"type": "text", "text": rendered}}]
                else:
                    messages = rendered
                return self._ok(
                    msg_id,
                    {
                        "description": pspec.description,
                        "messages": messages,
                    },
                )

            return self._err(msg_id, -32601, f"Method not found: {method}")
        except Exception as exc:
            sys.stderr.write(f"[edw-mcp] internal error: {exc}\n{traceback.format_exc()}\n")
            sys.stderr.flush()
            return self._err(msg_id, -32603, f"Internal error: {exc}")

    @staticmethod
    def _ok(msg_id: Any, result: dict[str, Any]) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    @staticmethod
    def _err(msg_id: Any, code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}

    def serve_stdio(self) -> None:
        """Serve newline-delimited JSON-RPC 2.0 over stdin/stdout."""
        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError as exc:
                resp = self._err(None, -32700, f"Parse error: {exc}")
                sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                sys.stdout.flush()
                continue

            if isinstance(payload, list):
                responses = [r for item in payload if isinstance(item, dict) and (r := self.handle_message(item)) is not None]
                if responses:
                    sys.stdout.write(json.dumps(responses, ensure_ascii=False) + "\n")
                    sys.stdout.flush()
            elif isinstance(payload, dict):
                response = self.handle_message(payload)
                if response is not None:
                    sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
                    sys.stdout.flush()
