"""MCP server wrapping md-preview (FastMCP, stdio transport).

Gives an LLM agent direct tools to drive the live markdown viewer: manage the
background server, list recent workbench docs, resolve a file to its viewer
URL, and export self-contained HTML. All logic lives in md_preview.core; the
tools here are thin, validated adapters.

Tool parameters are flat keyword arguments (not a single Pydantic model):
FastMCP exposes them as a flat input schema, which is what MCP clients like
kimi-code and JetBrains Air render best.
"""
import json
import os
from datetime import datetime

from pydantic import Field
from mcp.server.fastmcp import FastMCP

from . import core

mcp = FastMCP("md_preview_mcp")

core.configure()


def _err(message: str, hint: str | None = None) -> str:
    body = {"error": message}
    if hint:
        body["hint"] = hint
    return json.dumps(body)


def _resolve_md(path: str) -> tuple[str | None, str | None]:
    """Validate a .md path argument; returns (abs_path, error_json)."""
    p = core.safe_path(path, base=os.getcwd())
    if not p:
        return None, _err(
            f"path is outside the configured roots: {path}",
            hint=f"roots: {', '.join(core.CONFIG['roots'])} - pass a path inside one of them, "
                 "or add a root via MD_PREVIEW_ROOTS / --root",
        )
    if not os.path.isfile(p):
        return None, _err(f"not a file: {p}")
    if not p.endswith(".md"):
        return None, _err(f"not a markdown file: {p}", hint="md-preview renders .md files")
    return p, None


@mcp.tool(annotations={"title": "md-preview status", "readOnlyHint": True,
                       "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
async def md_preview_status() -> str:
    '''Check whether the md-preview server is running and show its configuration.

    Returns:
        str: JSON object with:
            running (bool)      - is the background server answering on its port
            port (int)          - the TCP port it serves on
            base_url (str)      - where the index of docs is served
            roots (list[str])   - the configured document roots
            docs_indexed (int)  - how many .md files the index currently finds

    Examples:
        - Use when: "is the preview server up?" before calling md_preview_view
    '''
    try:
        docs = len(core.find_docs())
    except OSError:
        docs = 0
    return json.dumps({
        "running": core.server_up(),
        "port": core.CONFIG["port"],
        "base_url": f"http://localhost:{core.CONFIG['port']}/",
        "roots": core.CONFIG["roots"],
        "docs_indexed": docs,
    })


@mcp.tool(annotations={"title": "Start md-preview server", "readOnlyHint": False,
                       "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
async def md_preview_start() -> str:
    '''Start the md-preview background server if it is not already running.

    Idempotent: safe to call when the server is already up. The server serves
    an index of all markdown docs in the configured roots and renders any of
    them with live reload on save.

    Returns:
        str: JSON object with:
            running (bool)   - whether the server answers after this call
            started (bool)   - true only if THIS call launched it
            base_url (str)   - where the index of docs is served
            log (str)        - path of the server log (~/.cache/md-preview/server.log)
    '''
    started, base_url = core.ensure_server()
    return json.dumps({
        "running": core.server_up(),
        "started": started,
        "base_url": base_url,
        "log": os.path.join(core.STATE_DIR, "server.log"),
    })


@mcp.tool(annotations={"title": "Stop md-preview server", "readOnlyHint": False,
                       "destructiveHint": True, "idempotentHint": True, "openWorldHint": False})
async def md_preview_stop() -> str:
    '''Stop the md-preview background server.

    Stops via the pidfile first, falling back to pkill on the server command
    line. Safe to call when nothing is running.

    Returns:
        str: JSON object with:
            running (bool)  - whether a server still answers after this call
            stopped (bool)  - true if a running server was terminated
    '''
    stopped = core.stop_server()
    return json.dumps({"running": core.server_up(), "stopped": stopped})


@mcp.tool(annotations={"title": "List markdown docs", "readOnlyHint": True,
                       "destructiveHint": False, "idempotentHint": True, "openWorldHint": False})
async def md_preview_list_docs(
    limit: int = Field(default=20, description="Maximum number of docs to return, newest first", ge=1, le=200),
    dir: str | None = Field(default=None, description="Scope the listing to this folder (absolute path, or relative to the current directory); must be inside the configured roots. Default: every root's workbench/."),
) -> str:
    '''List the most recently modified markdown docs, newest first.

    Without `dir`: walks each root's workbench/ directory (or the root itself
    when there is no workbench/). With `dir`: walks only that folder. This
    tool only reads the filesystem; it does not start the server or open a
    browser.

    Args:
        limit: Maximum number of docs to return, newest first (1-200, default 20).
        dir: Folder to scope the listing to (inside the configured roots); default all workbench/ dirs.

    Returns:
        str: JSON object with:
            count (int)   - number of docs returned
            total (int)   - total .md files found in the scoped location
            dir (str)     - the folder that was listed ("all workbench dirs" when unscoped)
            docs (list)   - each doc has:
                name (str)       - file basename
                path (str)       - absolute filesystem path
                display (str)    - path relative to its owning root
                url (str)        - viewer URL (served by the background server)
                modified (str)   - ISO modification time

        Error response:
            {"error": str, "hint": str}  - dir is not a folder inside the configured roots

    Examples:
        - Use when: "what reports are in the workbench?" (no dir) or "what
          docs are in this folder?" (dir set) or before opening a doc whose
          exact path you do not remember
    '''
    base = None
    if dir:
        base = core.safe_path(dir, base=os.getcwd())
        if not base or not os.path.isdir(base):
            return _err(
                f"not a folder inside the configured roots: {dir}",
                hint=f"roots: {', '.join(core.CONFIG['roots'])}",
            )
    hits = core.find_docs(base)
    docs = []
    for mt, full in hits[:limit]:
        docs.append({
            "name": os.path.basename(full),
            "path": full,
            "display": core.display_path(full),
            "url": core.view_url(full),
            "modified": datetime.fromtimestamp(mt).isoformat(timespec="seconds"),
        })
    return json.dumps({"count": len(docs), "total": len(hits),
                       "dir": base or "all roots", "docs": docs})


@mcp.tool(annotations={"title": "Open markdown in viewer", "readOnlyHint": False,
                       "destructiveHint": False, "idempotentHint": False, "openWorldHint": False})
async def md_preview_view(
    path: str = Field(description="Markdown file to open: absolute path, or relative to the current directory",
                      min_length=1),
    open_browser: bool = Field(default=False, description="Also open the URL in Google Chrome"),
) -> str:
    '''Resolve a markdown file to its live-viewer URL (starting the server if needed).

    The returned URL re-renders automatically when the file is saved, so it is
    the right thing to hand to a user who is still editing the document.

    Args:
        path: Markdown file to open: absolute path, or relative to the current directory.
        open_browser: Also open the URL in Google Chrome (default false - just return the URL).

    Returns:
        str: JSON object with:
            url (str)      - viewer URL for the file
            path (str)     - absolute filesystem path that was resolved
            display (str)  - path relative to its owning root
            opened (bool)  - whether a browser window was opened

        Error response:
            {"error": str, "hint": str}  - path outside roots / not a file / not .md

    Examples:
        - Use when: "show me this report in the browser" after writing a .md file
        - Don't use when: you only need the file's text (read it directly)
    '''
    p, err = _resolve_md(path)
    if err:
        return err
    started, _ = core.ensure_server()
    url = core.view_url(p)
    opened = False
    if open_browser:
        core.open_in_chrome([url])
        opened = True
    return json.dumps({"url": url, "path": p, "display": core.display_path(p),
                       "opened": opened, "server_started": started})


@mcp.tool(annotations={"title": "Export markdown as standalone HTML", "readOnlyHint": False,
                       "destructiveHint": False, "idempotentHint": False, "openWorldHint": False})
async def md_preview_export_standalone(
    path: str = Field(description="Markdown file to export: absolute path, or relative to the current directory",
                      min_length=1),
    open_browser: bool = Field(default=False, description="Also open the exported page in Google Chrome"),
) -> str:
    '''Export a markdown file to ONE self-contained HTML file next to the source.

    Everything (CSS, rendered markdown) is inlined, so the result opens over
    file://, can be emailed, and reads with JavaScript disabled. Unlike the
    served view it cannot live-reload - that is inherent: a passive page
    cannot fetch() a local .md because Chrome blocks file:// reads.

    Args:
        path: Markdown file to export: absolute path, or relative to the current directory.
        open_browser: Also open the exported page in Google Chrome (default false).

    Returns:
        str: JSON object with:
            html_path (str)  - the generated .html file (same basename, next to the source)
            source (str)     - the markdown file it was built from
            opened (bool)    - whether a browser window was opened

        Error response:
            {"error": str, "hint": str}  - path outside roots / not a file / not .md

    Examples:
        - Use when: "send this report to someone" or "I need a snapshot that
          keeps working without the server"
    '''
    p, err = _resolve_md(path)
    if err:
        return err
    outs, _ = core.standalone([p], do_open=open_browser)
    if not outs:
        return _err(f"export failed for {p}")
    return json.dumps({"html_path": outs[0], "source": p, "opened": open_browser})


def run():
    mcp.run()


if __name__ == "__main__":
    run()
