# md-preview

Live Markdown viewer for Chrome, with an MCP wrapper so an agent can drive it.

The core renderer/server is **stdlib-only Python** — no pandoc, no
python-markdown, no pip install needed to read a report. The MCP layer is the
only dependency and lives in the project venv.

![A rendered document in the light theme](docs/screenshots/document.png)

![Mermaid flowchart, sequence and gantt diagrams in the dark theme](docs/screenshots/mermaid.png)

<details><summary>Folder index</summary>

![The folder index](docs/screenshots/index.png)

</details>

The pages are lorem ipsum samples from [`docs/demo/`](docs/demo/); open them
yourself with `./md-preview --root docs/demo docs/demo/design-notes.md`.

## What it does

- Serves any markdown file under its configured **roots** by path in the URL,
  rendering a styled page that **live-reloads when the file is saved** (it
  polls the mtime — editing in RubyMine and saving is enough).
- Renders ```` ```mermaid ```` fences as diagrams (mermaid 11.17.2, vendored in
  `md_preview/vendor/` so it works offline; follows the light/dark theme; a
  syntax error puts an error box above that diagram's source and leaves the
  other diagrams alone). Standalone/HTML/PDF exports inline the library
  (~3.4 MB) when the doc has a diagram.
- Serves a folder index at `/`: docs directly in the folder listed flat,
  deeper docs grouped under collapsible first-level directories (`?dir=`
  targets another folder; default is the configured root).
- `--standalone` bakes one self-contained `.html` next to the source: opens
  over `file://`, survives being emailed, reads with JS disabled (a diagram
  then reads as its mermaid source). (It cannot
  live-reload — a passive page cannot `fetch()` a local `.md` because Chrome
  blocks `file://` reads, so the markdown has to be baked in either way.)
- The viewer's **Export** button downloads the doc as **HTML** (the same
  standalone page), **PDF** (printed by headless Chrome from
  `/Applications/Google Chrome.app`) or the raw **Markdown** — also reachable
  as `/export?path=<abs>&fmt=html|pdf|md`.

## CLI

```bash
uv sync                                  # once: creates .venv with the mcp package

./md-preview                             # open the index in Chrome (starts the server)
./md-preview docs/x.md                   # open one doc (run from inside a root)
./md-preview --serve                     # run the server in the foreground (port 7532)
./md-preview --stop                      # stop the background server
./md-preview --standalone path/to/f.md   # one self-contained .html next to the source
```

Options:

- `--root PATH` — add a document root (repeatable). Default: the
  `MD_PREVIEW_ROOTS` env var (`:`-separated), else the folder above the
  project — `~/Development` when md-preview lives at
  `~/Development/md-preview`.
- `--port N` — default `7532`, or `MD_PREVIEW_PORT`.

State (server log, pidfile) lives in `~/.cache/md-preview/`.

## MCP server

`./md-preview-mcp` runs a stdio MCP server (`md_preview_mcp`) with tools:

| Tool | What it does |
|---|---|
| `md_preview_status` | server up/down, port, roots, indexed doc count |
| `md_preview_start` | ensure the background server is running |
| `md_preview_stop` | stop it |
| `md_preview_list_docs` | newest-first markdown docs across roots, with viewer URLs |
| `md_preview_view` | resolve a `.md` path to its live-viewer URL; optional `open_browser` |
| `md_preview_export_standalone` | self-contained `.html` next to the source |

Register it in a client config (kimi-code `~/.kimi-code/mcp.json`):

```json
{
  "mcpServers": {
    "md-preview": {
      "command": "/path/to/md-preview/md-preview-mcp"
    }
  }
}
```

Or run `/mcp-config` in the kimi TUI to add it interactively.

## Security

The server is for your own machine. It binds `127.0.0.1`, refuses requests
whose `Host` is not `localhost`/`127.0.0.1` (DNS rebinding), serves only `.md`
files under the roots, and renders link targets quote-escaped with only
`http`/`https`/`mailto` or relative URLs, so opening a hostile markdown file
cannot run script on the viewer's origin. Mermaid runs with
`securityLevel: 'strict'`.

## Tests

`python3 -m unittest discover tests` checks the security guards above.

`evals/evals.xml` holds read-only eval questions for the MCP server (run them
with your MCP eval harness of choice; the server is stdio-only and local).

## License

MIT, see `LICENSE`. The vendored mermaid is MIT too (`md_preview/vendor/LICENSE.mermaid`).
