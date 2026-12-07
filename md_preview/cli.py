"""md-preview - live Markdown viewer, rendered into Chrome.

Usage:
    md-preview [file.md ...]      render + open (starts the server if it is down)
    md-preview --standalone f.md  write ONE self-contained .html, no server needed
    md-preview --serve            start the server in the foreground
    md-preview --stop             stop a running server

Options:
    --root PATH   add a document root (repeatable); default: MD_PREVIEW_ROOTS
                  env, else the folder above this project
    --port N      port for the server (default 7532, or MD_PREVIEW_PORT)
"""
import argparse
import os
import sys

from . import core


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="md-preview",
        description="Live Markdown viewer rendered into Chrome.",
    )
    parser.add_argument("files", nargs="*", help="markdown files (or dirs) to open")
    parser.add_argument("--standalone", action="store_true",
                        help="write self-contained .html next to each file, no server")
    parser.add_argument("--serve", action="store_true", help="run the server in the foreground")
    parser.add_argument("--stop", action="store_true", help="stop the background server")
    parser.add_argument("--root", action="append", default=None,
                        help="document root, repeatable (default: MD_PREVIEW_ROOTS or the folder above this project)")
    parser.add_argument("--port", type=int, default=None,
                        help="port (default 7532 or MD_PREVIEW_PORT)")
    args = parser.parse_args(argv)

    core.configure(roots=args.root, port=args.port)

    if args.serve:
        return core.serve()
    if args.stop:
        stopped = core.stop_server()
        print("stopped" if stopped else "was not running")
        return

    if args.standalone:
        if not args.files:
            print("md-preview: --standalone needs at least one file", file=sys.stderr)
            sys.exit(2)
        outs, skipped = core.standalone(args.files)
        for f in skipped:
            print(f"not a file under {os.pathsep.join(core.CONFIG['roots'])}: {f}", file=sys.stderr)
        sys.exit(0 if outs else 1)

    core.ensure_server()

    urls = []
    for f in args.files or ["."]:
        p = core.safe_path(f, base=os.getcwd())
        if not p:
            if not args.files:
                # Bare invocation from outside the roots: show the default
                # folder (the one above where md-preview lives).
                urls.append(core.index_url(core.CONFIG["roots"][0]))
                continue
            print(f"outside configured roots: {f}", file=sys.stderr)
            continue
        if os.path.isfile(p):
            urls.append(core.view_url(p))
        else:
            urls.append(core.index_url(p if os.path.isdir(p) else None))
    for u in urls:
        print(u)
    if urls:
        core.open_in_chrome(urls)


if __name__ == "__main__":
    main()
