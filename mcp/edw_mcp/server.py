"""CLI entrypoint for `edw_mcp` with dynamic domain-extension loading (`EDW_MCP_EXTENSIONS`)."""
from __future__ import annotations

import argparse
import importlib
import os
import sys

from . import __version__
from .client import EdwClient
from .protocol import McpServer
from .tools import register_core_edw_tools


def load_extensions(server: McpServer, client: EdwClient, extensions_csv: str | None = None) -> list[str]:
    raw = extensions_csv if extensions_csv is not None else os.environ.get("EDW_MCP_EXTENSIONS", "")
    loaded: list[str] = []
    for item in [p.strip() for p in raw.split(",") if p.strip()]:
        mod_name = f"{item}.extension" if "." not in item else item
        try:
            mod = importlib.import_module(mod_name)
        except ModuleNotFoundError:
            mod = importlib.import_module(item)
        reg_fn = getattr(mod, "register_extension", None)
        if reg_fn is None:
            raise RuntimeError(f"EDW MCP extension '{item}' does not define register_extension(server, client).")
        reg_fn(server, client)
        loaded.append(item)
    return loaded


def create_server(
    *,
    data_dir: str | None = None,
    extensions_csv: str | None = None,
    client: EdwClient | None = None,
    profile: str | None = None,
    allowlist_csv: str | None = None,
) -> McpServer:
    edw_client = client or EdwClient(data_dir=data_dir)
    eff_profile = profile if profile is not None else os.environ.get("EDW_MCP_PROFILE", "full")
    raw_allow = allowlist_csv if allowlist_csv is not None else os.environ.get("EDW_MCP_TOOLS_ALLOWLIST", "")
    explicit_allow = [x.strip() for x in raw_allow.split(",") if x.strip()] if raw_allow.strip() else None
    server = McpServer(
        name="edw-mcp",
        version=__version__,
        profile=eff_profile,
        explicit_allowlist=explicit_allow,
    )
    register_core_edw_tools(server, edw_client)
    load_extensions(server, edw_client, extensions_csv=extensions_csv)
    return server


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="django-edw MCP analytics server")
    parser.add_argument("--data_dir", "--data-dir", dest="data_dir", default=os.environ.get("EDW_DATA_DIR"))
    parser.add_argument("--extensions", dest="extensions", default=None)
    parser.add_argument(
        "--profile",
        dest="profile",
        default=None,
        help="Role-scoped tool profile: full (default), journalist, webmaster, or analyst (or EDW_MCP_PROFILE env).",
    )
    ns = parser.parse_args(argv)
    if ns.data_dir:
        os.environ["EDW_DATA_DIR"] = ns.data_dir
    server = create_server(data_dir=ns.data_dir, extensions_csv=ns.extensions, profile=ns.profile)
    server.serve_stdio()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
