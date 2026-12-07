"""Live Markdown viewer, rendered into Chrome.

Core module: markdown renderer + local HTTP server. Stdlib only on purpose:
this machine has no pandoc and no python-markdown, and a helper that needs a
pip install to read a report is one nobody runs. It covers the subset our docs
use - headings, GFM tables, lists, blockquotes, fenced code, hr, inline
bold/em/code/link/strike.

Multiple document roots are supported (the folder above this project by default). A URL path
is always root-relative; /view also accepts an absolute path as long as it
stays inside a configured root:

    http://localhost:7532/workbench/artifacts/whatever.md
    http://localhost:7532/view?path=/abs/path/to/file.md

The page re-renders on its own when the file changes on disk - it polls the
mtime, so editing in RubyMine and saving is enough; no refresh, no re-running.

The standalone export is the shareable form: everything inlined, opens over
file://, survives being emailed. It cannot live-reload, and that is not a
shortcoming of the build - a passive page cannot fetch() a local .md (Chrome
blocks file:// reads), so the markdown has to be baked in either way. Once
baked in, pre-rendering beats shipping a JS renderer: no parse at view time,
and it still reads with JS disabled. The one exception is mermaid: a doc with a
diagram inlines the library, and without JS a diagram reads as its source.

Security: the server binds 127.0.0.1, answers only to a localhost Host header
(blocks DNS rebinding), serves only .md files, and link targets are
quote-escaped and limited to safe schemes, so a hostile .md cannot run script.
"""
import html
import json
import os
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.parse
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("MD_PREVIEW_PORT", "7532"))
SKIP_DIRS = {".git", ".preview", "node_modules", "tmp", ".claude", "vendor", ".idea"}
STATE_DIR = os.environ.get(
    "MD_PREVIEW_STATE", os.path.join(os.path.expanduser("~"), ".cache", "md-preview")
)
CHROME = "Google Chrome"
CHROME_BIN = f"/Applications/{CHROME}.app/Contents/MacOS/{CHROME}"

# Filled in by configure(); roots default to the folder above this project.
CONFIG = {"roots": [], "port": PORT}


def default_roots():
    env = os.environ.get("MD_PREVIEW_ROOTS")
    if env:
        return [os.path.realpath(p) for p in env.split(os.pathsep) if p.strip()]
    # The default workspace is the folder above where md-preview lives
    # (e.g. ~/Development when the project is ~/Development/md-preview).
    here = os.path.dirname(os.path.abspath(__file__))
    parent = os.path.realpath(os.path.join(here, "..", ".."))
    return [parent] if os.path.isdir(parent) else [os.getcwd()]


def configure(roots=None, port=None):
    CONFIG["roots"] = [os.path.realpath(r) for r in (roots or default_roots())]
    CONFIG["port"] = int(port or PORT)


def _under(path, root):
    return path == root or path.startswith(root + os.sep)


def allowed(path):
    return any(_under(path, r) for r in CONFIG["roots"])


def root_of(path):
    """The configured root that contains path (or None)."""
    return next((r for r in CONFIG["roots"] if _under(path, r)), None)


def display_path(abs_path):
    """Path relative to its owning root, for humans; falls back to absolute."""
    r = root_of(abs_path)
    if r:
        rel = os.path.relpath(abs_path, r)
        if rel != ".":
            return rel
        return os.path.basename(abs_path) or abs_path
    return abs_path


CSS = """
:root{--bg:#fff;--fg:#1a1a1a;--muted:#666;--rule:#e2e2e2;--accent:#0b5fff;
--code-bg:#f5f5f5;--th-bg:#f7f7f8;--quote:#f0f4ff;--ok:#0a7d32}
@media (prefers-color-scheme:dark){:root{--bg:#16181d;--fg:#e6e6e6;--muted:#9aa0a6;
--rule:#30343c;--accent:#7aa2ff;--code-bg:#22262e;--th-bg:#1e2128;--quote:#1c222f;--ok:#4ade80}}
*{box-sizing:border-box}
body{background:var(--bg);color:var(--fg);margin:0;
font:16px/1.65 -apple-system,BlinkMacSystemFont,"Segoe UI",Helvetica,Arial,sans-serif}
main{max-width:62rem;margin:0 auto;padding:3rem 1.5rem 6rem}
h1,h2,h3,h4{line-height:1.25;margin:2.2em 0 .6em;font-weight:650}
h1{font-size:1.9rem;margin-top:0;letter-spacing:-.02em}
h2{font-size:1.4rem;padding-bottom:.3em;border-bottom:1px solid var(--rule)}
h3{font-size:1.15rem}h4{font-size:1rem}
p,ul,ol,blockquote,pre,table{margin:0 0 1.1em}
li{margin:.25em 0}ul,ol{padding-left:1.4em}
a{color:var(--accent)}
code{background:var(--code-bg);padding:.15em .38em;border-radius:4px;
font:0.875em ui-monospace,SFMono-Regular,Menlo,monospace}
pre{background:var(--code-bg);padding:1em;border-radius:8px;overflow-x:auto}
pre code{background:none;padding:0;font-size:.85rem}
blockquote{border-left:3px solid var(--accent);background:var(--quote);
padding:.7em 1em;border-radius:0 6px 6px 0;color:var(--muted)}
blockquote p:last-child{margin-bottom:0}
hr{border:0;border-top:1px solid var(--rule);margin:2.5em 0}
.tw{overflow-x:auto;margin:0 0 1.2em}
table{border-collapse:collapse;width:100%;font-size:.92rem}
th,td{border:1px solid var(--rule);padding:.5em .7em;text-align:left;vertical-align:top}
th{background:var(--th-bg);font-weight:620}
tr:nth-child(even) td{background:color-mix(in srgb,var(--th-bg) 45%,transparent)}
.bar{position:sticky;top:0;background:color-mix(in srgb,var(--bg) 92%,transparent);
backdrop-filter:blur(8px);border-bottom:1px solid var(--rule);padding:.55em 1.5em;
font-size:.8rem;color:var(--muted);display:flex;gap:.9em;align-items:center;z-index:9}
.bar .live{color:var(--ok);font-weight:600}
.bar a{text-decoration:none}
.idx{list-style:none;padding:0}
.idx li{border-bottom:1px solid var(--rule);padding:.55em 0}
.idx .p{color:var(--muted);font-size:.82rem}
details{margin:0 0 .9em;border:1px solid var(--rule);border-radius:8px;overflow:hidden}
summary{cursor:pointer;padding:.55em .9em;font-weight:620;font-size:.92rem;
background:var(--th-bg);list-style:none;display:flex;justify-content:space-between;gap:1em}
summary::-webkit-details-marker{display:none}
summary::before{content:'\\25B8';color:var(--muted);margin-right:.5em}
details[open] summary::before{content:'\\25BE'}
summary .cnt{color:var(--muted);font-weight:400;font-size:.8rem;white-space:nowrap}
details>.idx{padding:.3em .9em .6em}
details>.idx li:last-child{border-bottom:0}
.bar .exp{margin:0 0 0 auto;border:0;overflow:visible;position:relative}
.bar .exp summary{background:none;padding:.15em .6em;border:1px solid var(--rule);
border-radius:6px;font-size:.8rem;font-weight:600;color:var(--fg)}
.bar .exp summary::before{content:none}
.bar .exp .menu{position:absolute;right:0;top:calc(100% + .3em);background:var(--bg);
border:1px solid var(--rule);border-radius:8px;padding:.3em;display:flex;flex-direction:column;
min-width:7rem;box-shadow:0 6px 18px rgba(0,0,0,.12)}
.bar .exp .menu a{padding:.35em .7em;border-radius:5px;color:var(--fg)}
.bar .exp .menu a:hover{background:var(--th-bg)}
pre.mermaid{background:none;text-align:center;white-space:pre-wrap}
pre.mermaid.done{white-space:normal}
pre.mermaid svg{max-width:100%;height:auto}
.mmd-err{color:#b42318;background:color-mix(in srgb,#b42318 10%,transparent);border:1px solid #b42318;
border-radius:6px;padding:.5em .8em;margin-bottom:.6em;text-align:left;font:.85rem ui-monospace,Menlo,monospace}
@media print{.bar{display:none}main{padding-top:0}}
"""

RELOAD_JS = """
(function(){var p=%s,last=%s;setInterval(function(){
fetch('/mtime?path='+encodeURIComponent(p)).then(function(r){return r.json()})
.then(function(d){if(d.mtime&&d.mtime!==last){location.reload()}})
.catch(function(){});},1500);})();
"""

# Vendored (not CDN) so previews work offline on VPN / office networks. The
# single-file IIFE build is used because it can also be inlined into exports.
MERMAID_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor", "mermaid.min.js")
MERMAID_URL = "/_vendor/mermaid.min.js"
MERMAID_VERSION = "11.17.2"  # bump with the vendored file: it is the cache key

# Each diagram renders on its own so one syntax error only marks that block.
# suppressErrorRendering makes mermaid clean up a failed render's temp node itself.
# The page reloads whole on file change, so this re-runs after every reload.
MERMAID_JS = """
(function(){var dark=matchMedia('(prefers-color-scheme: dark)').matches;
mermaid.initialize({startOnLoad:false,theme:dark?'dark':'default',securityLevel:'strict',suppressErrorRendering:true});
var i=0;document.querySelectorAll('pre.mermaid').forEach(function(el){
var src=el.textContent;
mermaid.render('mmd'+(i++),src).then(function(r){el.innerHTML=r.svg;el.classList.add('done')})
.catch(function(e){
var msg=document.createElement('div');msg.className='mmd-err';
msg.textContent='Mermaid error: '+((e&&e.message)||e);el.prepend(msg)});});})();
"""

CODE_RE = re.compile(r"`([^`]+)`")
SAFE_SCHEMES = {"http", "https", "mailto"}


def safe_href(raw):
    """Unescaped link target -> quoted-safe href, or None for script-capable schemes."""
    href = html.unescape(raw).strip()
    # Browsers drop tabs/newlines/controls before reading the scheme ("java\tscript:").
    m = re.match(r"([a-zA-Z][a-zA-Z0-9+.-]*):", re.sub(r"[\x00-\x20]", "", href))
    if m and m.group(1).lower() not in SAFE_SCHEMES:
        return None
    return html.escape(href, quote=True)


def _link(m):
    href = safe_href(m.group(2))
    return f'<a href="{href}">{m.group(1)}</a>' if href is not None else m.group(1)


def inline(text):
    """Inline spans. Code first, behind placeholders, so its contents stay literal."""
    stash = []

    def hold(m):
        stash.append(m.group(1))
        return f"\x00{len(stash) - 1}\x00"

    text = CODE_RE.sub(hold, text)
    text = html.escape(text, quote=False)
    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", _link, text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"~~([^~]+)~~", r"<del>\1</del>", text)
    text = re.sub(r"(?<![\w*])\*([^*\n]+)\*(?![\w*])", r"<em>\1</em>", text)
    text = re.sub(r"(?<![\w_])_([^_\n]+)_(?![\w_])", r"<em>\1</em>", text)
    return re.sub(
        r"\x00(\d+)\x00",
        # quote=True: a code span can land inside a link's href="..."
        lambda m: "<code>" + html.escape(stash[int(m.group(1))], quote=True) + "</code>",
        text,
    )


def is_table_sep(line):
    return bool(re.fullmatch(r"\s*\|?[\s:|-]+\|[\s:|-]*", line or "")) and "-" in (line or "")


def cells(line):
    return [c.strip() for c in line.strip().strip("|").split("|")]


def render(md):
    lines = md.split("\n")
    out, i = [], 0
    while i < len(lines):
        line = lines[i]

        if line.startswith("```"):
            lang = line[3:].strip().lower()
            i += 1
            buf = []
            while i < len(lines) and not lines[i].startswith("```"):
                buf.append(lines[i])
                i += 1
            i += 1
            code = html.escape("\n".join(buf), quote=False)
            if lang == "mermaid":
                out.append(f"<pre class='mermaid'>{code}</pre>")
            else:
                out.append(f"<pre><code>{code}</code></pre>")
            continue

        if not line.strip():
            i += 1
            continue

        if re.fullmatch(r"\s*(---+|\*\*\*+|___+)\s*", line):
            out.append("<hr>")
            i += 1
            continue

        m = re.match(r"(#{1,6})\s+(.*)", line)
        if m:
            lvl = len(m.group(1))
            out.append(f"<h{lvl}>{inline(m.group(2).strip())}</h{lvl}>")
            i += 1
            continue

        # GFM table: a header row followed by a separator row.
        if "|" in line and i + 1 < len(lines) and is_table_sep(lines[i + 1]):
            head = cells(line)
            i += 2
            body = []
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                body.append(cells(lines[i]))
                i += 1
            t = ["<div class='tw'><table><thead><tr>"]
            t += [f"<th>{inline(c)}</th>" for c in head]
            t.append("</tr></thead><tbody>")
            for row in body:
                t.append("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in row) + "</tr>")
            t.append("</tbody></table></div>")
            out.append("".join(t))
            continue

        if line.lstrip().startswith(">"):
            buf = []
            while i < len(lines) and lines[i].lstrip().startswith(">"):
                buf.append(re.sub(r"^\s*>\s?", "", lines[i]))
                i += 1
            out.append("<blockquote>" + render("\n".join(buf)) + "</blockquote>")
            continue

        m = re.match(r"(\s*)([-*+]|\d+\.)\s+(.*)", line)
        if m:
            tag = "ol" if re.match(r"\d+\.", m.group(2)) else "ul"
            items, base = [], len(m.group(1))
            while i < len(lines):
                mm = re.match(r"(\s*)([-*+]|\d+\.)\s+(.*)", lines[i])
                if not mm or len(mm.group(1)) < base:
                    if items and lines[i].startswith(("  ", "\t")) and lines[i].strip():
                        items[-1] += " " + inline(lines[i].strip())
                        i += 1
                        continue
                    break
                if len(mm.group(1)) > base:
                    sub = []
                    while i < len(lines):
                        s = re.match(r"(\s*)([-*+]|\d+\.)\s+(.*)", lines[i])
                        if not s or len(s.group(1)) <= base:
                            break
                        sub.append(lines[i].strip())
                        i += 1
                    if items:
                        items[-1] += render("\n".join(sub))
                    continue
                items.append(inline(mm.group(3)))
                i += 1
            out.append(f"<{tag}>" + "".join(f"<li>{x}</li>" for x in items) + f"</{tag}>")
            continue

        buf = []
        while i < len(lines) and lines[i].strip() and not re.match(r"\s*(#{1,6}\s|>|```|[-*+]\s|\d+\.\s)", lines[i]):
            if "|" in lines[i] and i + 1 < len(lines) and is_table_sep(lines[i + 1]):
                break
            buf.append(lines[i].strip())
            i += 1
        if buf:
            out.append("<p>" + inline(" ".join(buf)) + "</p>")
        else:
            i += 1
    return "\n".join(out)


def mermaid_tail(body, inline_lib):
    """Scripts that render mermaid blocks; empty when the page has none."""
    if "<pre class='mermaid'>" not in body:
        return ""
    if inline_lib:
        with open(MERMAID_FILE, encoding="utf-8") as fh:
            lib = f"<script>{fh.read()}</script>"
    else:
        lib = f"<script src='{MERMAID_URL}?v={MERMAID_VERSION}'></script>"
    return f"{lib}<script>{MERMAID_JS}</script>"


def page(title, body, bar="", head_extra="", inline_lib=False):
    return (
        "<!doctype html>\n<html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{html.escape(title)}</title><style>{CSS}</style>{head_extra}</head>"
        f"<body>{bar}<main>{body}</main>{mermaid_tail(body, inline_lib)}</body></html>"
    )


def safe_path(raw, base=None):
    """Resolve a requested path and refuse anything outside the configured roots.

    `base` is where a relative path is anchored: the shell's cwd for CLI
    arguments, the first root for URL paths. A URL path always arrives
    leading-slashed, which is NOT filesystem-absolute - strip it before
    calling. Absolute filesystem paths are allowed when inside a root.
    """
    if not raw:
        return None
    p = urllib.parse.unquote(raw).strip()
    if not os.path.isabs(p):
        anchor = base or (CONFIG["roots"][0] if CONFIG["roots"] else os.getcwd())
        p = os.path.join(anchor, p)
    p = os.path.realpath(p)
    return p if allowed(p) else None


def view_url(abs_path):
    return f"http://localhost:{CONFIG['port']}/view?path={urllib.parse.quote(abs_path)}"


def index_url(abs_dir=None):
    if abs_dir:
        return f"http://localhost:{CONFIG['port']}/index?dir={urllib.parse.quote(abs_dir)}"
    return f"http://localhost:{CONFIG['port']}/"


def _walk_md(base, hits):
    for dirpath, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
        for f in files:
            if f.endswith(".md"):
                full = os.path.join(dirpath, f)
                hits.append((os.path.getmtime(full), full))


def find_docs(base=None):
    """All .md files, newest first.

    With `base` (a folder inside the configured roots): only that folder,
    walked directly - this is the "docs of the folder we are working in".
    Without it: every root's workbench/ folder (or the root itself).
    """
    hits = []
    if base is not None:
        base = os.path.realpath(base)
        if os.path.isdir(base) and allowed(base):
            _walk_md(base, hits)
    else:
        for root in CONFIG["roots"]:
            if not os.path.isdir(root):
                continue
            sub = os.path.join(root, "workbench")
            _walk_md(sub if os.path.isdir(sub) else root, hits)
    hits.sort(key=lambda h: h[0], reverse=True)
    return hits


def _idx_items(hits):
    return "".join(
        f"<li><a href='{view_url(full)}'>{html.escape(os.path.basename(full))}</a>"
        f"<div class='p'>{html.escape(display_path(full))}</div></li>"
        for _, full in hits
    )


def index_page(base):
    """Index of `base`: docs directly inside listed flat, deeper docs grouped
    under collapsible first-level directories (newest first, groups ordered
    by their newest doc)."""
    hits = find_docs(base)
    direct, groups = [], {}
    for mt, full in hits:
        rel = os.path.relpath(full, base)
        if os.sep in rel:
            groups.setdefault(rel.split(os.sep)[0], []).append((mt, full))
        else:
            direct.append((mt, full))
    parts = []
    if direct:
        parts.append(f"<ul class='idx'>{_idx_items(direct)}</ul>")
    for name, ghits in sorted(groups.items(), key=lambda kv: kv[1][0][0], reverse=True):
        newest = datetime.fromtimestamp(ghits[0][0]).strftime("%Y-%m-%d")
        parts.append(
            f"<details><summary>{html.escape(name)} "
            f"<span class='cnt'>{len(ghits)} docs &middot; newest {newest}</span></summary>"
            f"<ul class='idx'>{_idx_items(ghits)}</ul></details>"
        )
    heading = f"docs in {display_path(base)}"
    inner = "".join(parts) or "<p>No markdown docs here.</p>"
    return page(heading, f"<h1>{html.escape(heading)}</h1>{inner}")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, body, ctype="text/html; charset=utf-8", code=200, filename=None, cache="no-store"):
        raw = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", cache)
        if filename:
            self.send_header("Content-Disposition", f"attachment; filename=\"{filename}\"")
        self.end_headers()
        self.wfile.write(raw)

    def export(self, p, fmt):
        with open(p, encoding="utf-8") as fh:
            md = fh.read()
        stem = os.path.splitext(os.path.basename(p))[0]
        if fmt == "md":
            return self.send(md, "text/markdown; charset=utf-8", filename=f"{stem}.md")
        doc = page(os.path.basename(p), render(md), inline_lib=True)
        if fmt == "html":
            return self.send(doc, filename=f"{stem}.html")
        if fmt == "pdf":
            pdf = to_pdf(doc)
            if pdf is None:
                return self.send(page("export failed", "<h1>PDF export failed</h1>"
                                      f"<p>Headless Chrome not found at <code>{html.escape(CHROME_BIN)}</code>"
                                      " or it produced no file. Use the browser's Print &rarr; Save as PDF.</p>"), code=500)
            return self.send(pdf, "application/pdf", filename=f"{stem}.pdf")
        return self.send(page("bad format", "<h1>Unknown export format</h1>"), code=400)

    def do_GET(self):
        # DNS rebinding guard: a foreign site rebound to 127.0.0.1 still sends its own Host.
        if (self.headers.get("Host") or "").rsplit(":", 1)[0] not in ("localhost", "127.0.0.1"):
            return self.send("forbidden host", "text/plain; charset=utf-8", code=403)
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)

        if u.path == MERMAID_URL:
            with open(MERMAID_FILE, "rb") as fh:
                # 3.4 MB: cache it (keyed by ?v=), or every live reload fetches and parses it again
                return self.send(fh.read(), "text/javascript; charset=utf-8", cache="max-age=31536000, immutable")

        if u.path == "/mtime":
            raw = (q.get("path") or [""])[0]
            p = safe_path(raw) if os.path.isabs(raw) else safe_path(raw.lstrip("/"))
            mt = os.path.getmtime(p) if p and p.endswith(".md") and os.path.isfile(p) else None
            return self.send(json.dumps({"mtime": mt}), "application/json")

        if u.path in ("/", "/index", "/index.html"):
            raw_dir = (q.get("dir") or [""])[0]
            base = None
            if raw_dir:
                p = safe_path(raw_dir) if os.path.isabs(raw_dir) else safe_path(raw_dir.lstrip("/"))
                if p and os.path.isdir(p):
                    base = p
            if base is None:
                base = CONFIG["roots"][0]
            return self.send(index_page(base))

        if u.path in ("/view", "/export"):
            raw = (q.get("path") or [""])[0]
            p = safe_path(raw)
        else:
            p = safe_path(u.path.lstrip("/"))
        if not p or not p.endswith(".md") or not os.path.isfile(p):
            return self.send(page("not found", "<h1>Not found</h1><p><a href='/'>index</a></p>"), code=404)
        if u.path == "/export":
            return self.export(p, (q.get("fmt") or [""])[0])

        with open(p, encoding="utf-8") as fh:
            md = fh.read()
        js = RELOAD_JS % (json.dumps(p), json.dumps(os.path.getmtime(p)))
        ex = f"/export?path={urllib.parse.quote(p)}&fmt="
        bar = (
            f"<div class='bar'><a href='/'>&larr; index</a><span>{html.escape(display_path(p))}</span>"
            f"<span class='live'>&#9679; live</span>"
            f"<details class='exp'><summary>Export</summary><div class='menu'>"
            f"<a href='{ex}html'>HTML</a><a href='{ex}pdf'>PDF</a><a href='{ex}md'>Markdown</a>"
            f"</div></details></div>"
        )
        self.send(page(os.path.basename(p), render(md), bar, f"<script>{js}</script>"))


def server_up():
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", CONFIG["port"])) == 0


def serve():
    print(f"md-preview on http://localhost:{CONFIG['port']}/  (roots {', '.join(CONFIG['roots'])})")
    ThreadingHTTPServer(("127.0.0.1", CONFIG["port"]), Handler).serve_forever()


def pidfile_path():
    return os.path.join(STATE_DIR, "server.pid")


def ensure_server():
    """Start the background server if it is down. Returns (started_by_us, base_url)."""
    if server_up():
        return False, f"http://localhost:{CONFIG['port']}/"
    os.makedirs(STATE_DIR, exist_ok=True)
    log = open(os.path.join(STATE_DIR, "server.log"), "ab")
    project_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    subprocess.Popen(
        [sys.executable, "-m", "md_preview.cli", "--serve"],
        stdout=log, stderr=log, start_new_session=True, cwd=project_dir,
        env={**os.environ, "PYTHONPATH": project_dir + os.pathsep + os.environ.get("PYTHONPATH", ""),
             "MD_PREVIEW_PORT": str(CONFIG["port"]),
             "MD_PREVIEW_ROOTS": os.pathsep.join(CONFIG["roots"])},
    )
    started = False
    for _ in range(50):
        if server_up():
            started = True
            break
        time.sleep(0.1)
    if started:
        try:
            with open(pidfile_path(), "w") as fh:
                fh.write(str(subprocess.run(
                    ["pgrep", "-f", "md_preview.cli --serve"], capture_output=True, text=True
                ).stdout.split()[0]))
        except (OSError, IndexError):
            pass  # pidfile is a convenience for stop; pkill below is the fallback
    return started, f"http://localhost:{CONFIG['port']}/"


def stop_server():
    """Stop the background server: pidfile first, pkill patterns as fallback."""
    stopped = False
    try:
        pid = int(open(pidfile_path()).read().strip())
        cmdline = subprocess.run(
            ["ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True
        ).stdout
        if pid > 1 and "md_preview.cli" in cmdline and "--serve" in cmdline:
            os.kill(pid, signal.SIGTERM)
            stopped = True
    except (OSError, ValueError):
        pass
    try:
        os.remove(pidfile_path())
    except OSError:
        pass
    for pat in ("md_preview.cli --serve", "md-preview --serve"):
        r = subprocess.run(["pkill", "-f", pat], capture_output=True)
        stopped = stopped or r.returncode == 0
    return stopped


def to_pdf(doc):
    """Print a rendered page to PDF bytes with headless Chrome; None if Chrome is missing or fails."""
    if not os.path.isfile(CHROME_BIN):
        return None
    with tempfile.TemporaryDirectory() as tmp:
        src, dst = os.path.join(tmp, "doc.html"), os.path.join(tmp, "doc.pdf")
        with open(src, "w", encoding="utf-8") as fh:
            fh.write(doc)
        subprocess.run(
            [CHROME_BIN, "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
             f"--user-data-dir={os.path.join(tmp, 'profile')}", f"--print-to-pdf={dst}", f"file://{src}"],
            capture_output=True, timeout=60, check=False,
        )
        if not os.path.isfile(dst):
            return None
        with open(dst, "rb") as fh:
            return fh.read()


def open_in_chrome(urls):
    subprocess.run(["open", "-a", CHROME, *urls], check=False)


def standalone(paths, do_open=True):
    """One self-contained page per file, next to the source. No server, no network."""
    outs = []
    skipped = []
    for f in paths:
        p = safe_path(f, base=os.getcwd())
        if not p or not os.path.isfile(p):
            skipped.append(f)
            continue
        with open(p, encoding="utf-8") as fh:
            md = fh.read()
        dst = os.path.splitext(p)[0] + ".html"
        with open(dst, "w", encoding="utf-8") as fh:
            fh.write(page(os.path.basename(p), render(md), inline_lib=True))
        print(dst)
        outs.append(dst)
    if outs and do_open:
        open_in_chrome(outs)
    return outs, skipped
