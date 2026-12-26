from __future__ import annotations

import argparse
import os
import sys
from typing import List

from . import __version__, ai, config, core, handlers, history, lookup
from .core import Row

COLOR = sys.stdout.isatty() and "NO_COLOR" not in os.environ


def paint(text: str, code: str) -> str:
    return f"\033[{code}m{text}\033[0m" if COLOR else text


def show(rows: List[Row], total_files: int, recursive: bool, guesses_ok: bool) -> None:
    label = (lambda p: str(p)) if recursive else (lambda p: p.name)
    todo = [r for r in rows if r.dst]
    for r in todo:
        print(label(r.src))
        mark = paint("   (a guess" + ("" if guesses_ok else ": left alone unless you add --guesses") + ")", "33") if r.guess else ""
        print(paint("  -> ", "33" if r.guess else "32") + os.path.relpath(r.dst, r.src.parent)
              + paint(f"   [{r.source}]", "2") + mark)
        for old, new in r.extra_moves():
            print(paint(f"     + {old.name} -> {new.name}", "2"))
    skipped = [r for r in rows if not r.dst and r.note != "already named"]
    for r in skipped:
        print(paint(f"  skip  {label(r.src)}: {r.note}", "33"))
    same = sum(1 for r in rows if r.note == "already named")
    ignored = total_files - len(rows)
    guesses = sum(1 for r in todo if r.guess)
    parts = [f"{len(todo) - (0 if guesses_ok else guesses)} to rename"]
    if guesses and not guesses_ok:
        parts.append(f"{guesses} guess{'es' if guesses != 1 else ''} left alone")
    if same:
        parts.append(f"{same} already fine")
    if skipped:
        parts.append(f"{len(skipped)} skipped")
    if ignored:
        parts.append(f"{ignored} other file{'s' if ignored != 1 else ''} ignored")
    print("\n" + ", ".join(parts) + ".")


def run_undo(assume_yes: bool) -> int:
    info = history.describe_last()
    if info is None:
        print("Nothing to undo.")
        return 1
    print(f"The last batch: {info['count']} file(s) renamed from the {info['source']} at {info['time']}.")
    for old, new in info["examples"]:
        print(f"  {new}  ->  {old}")
    if sys.stdin.isatty() and not assume_yes:
        try:
            if input("Reverse it? [y/N] ").strip().lower() not in ("y", "yes"):
                return 0
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
    restored, problems = history.undo_last()
    for new, old in restored:
        print(f"{new.name}\n  -> {old.name}")
    for msg in problems:
        print(paint(f"  {msg}", "33"))
    if restored:
        print(f"\nRestored {len(restored)} file(s).")
    return 0 if restored or not problems else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="smartrename",
        description="Rename music, movies, videos, photos and PDFs from what is inside them. "
        "Shows a preview by default and changes nothing until you say so.",
    )
    ap.add_argument("paths", nargs="*", help="files or folders to look at")
    ap.add_argument("-r", "--recursive", action="store_true", help="go into subfolders")
    ap.add_argument("--apply", action="store_true", help="rename for real (default is preview only)")
    ap.add_argument("--ask", action="store_true", help="show the preview, then ask before renaming")
    ap.add_argument("--undo", action="store_true", help="reverse the last batch of renames")
    ap.add_argument("--yes", action="store_true", help="don't ask for confirmation (with --undo)")
    ap.add_argument("--guesses", action="store_true",
                    help="also rename names that are only a guess (by default they are shown but left alone)")
    ap.add_argument("--types", default="music,video,image,pdf",
                    help="comma list: music,video,image,pdf (default: all)")
    ap.add_argument("--template", action="append", metavar="TYPE=TEMPLATE",
                    help='naming template for this run, e.g. --template "music={artist} - {title}". '
                    "Types: " + ", ".join(core.DEFAULT_TEMPLATES))
    ap.add_argument("--organize", action="store_true",
                    help="also sort files into folders (like Artist/Album) inside the folder you give")
    ap.add_argument("--identify", action="store_true",
                    help="identify songs that have no tags by their sound (slow; needs an AcoustID key)")
    ap.add_argument("--ocr", action="store_true", help="read scanned PDFs with OCR (slow)")
    ap.add_argument("--no-subs", action="store_true", help="don't rename subtitle/lyrics files that go with a video or song")
    ap.add_argument("--ai", action="store_true",
                    help="ask an AI to suggest names for files that have no metadata (sends data to your AI provider)")
    ap.add_argument("--offline", action="store_true", help="no internet lookups")
    ap.add_argument("--config", action="store_true", help="show where the settings file is")
    ap.add_argument("--version", action="version", version=f"smartrename {__version__}")
    args = ap.parse_args(argv)

    if args.config:
        print(config.config_path())
        return 0
    if args.undo:
        return run_undo(args.yes)
    if not args.paths:
        ap.error("give at least one file or folder (or use --undo)")

    kinds = {t.strip() for t in args.types.split(",") if t.strip()}
    unknown = kinds - set(handlers.KINDS)
    if unknown:
        ap.error(f"unknown type(s): {', '.join(sorted(unknown))}")

    cfg = config.load()
    cfg["offline"] = cfg["offline"] or args.offline
    if args.no_subs:
        cfg["sidecars"] = False
    if args.organize:
        cfg["organize"]["enabled"] = True
    deep = set()
    for flag, name, check in ((args.identify, "sound", lookup.sound_ready(cfg)),
                              (args.ocr, "ocr", lookup.ocr_ready())):
        if flag and check:
            print(paint(f"Skipping --{'identify' if name == 'sound' else 'ocr'}: {check}", "33"), file=sys.stderr)
        elif flag:
            deep.add(name)
    for item in args.template or []:
        key, _, tpl = item.partition("=")
        if key not in core.DEFAULT_TEMPLATES:
            ap.error(f"unknown template type '{key}' (use: {', '.join(core.DEFAULT_TEMPLATES)})")
        problem = core.validate_template(tpl)
        if problem:
            ap.error(f"template for {key}: {problem}")
        cfg["templates"][key] = tpl
    if args.ai:  # the command line only uses AI when you ask for it, every time
        cfg["ai"]["enabled"] = True
        if ai.ready(cfg):
            deep.add("ai")
            print(f"AI: names of files nothing else could name will be sent to {ai.provider_name(cfg)}"
                  + (", with text from PDFs" if cfg["ai"].get("pdfs") else "") + ".", file=sys.stderr)
        else:
            print(paint("AI is not set up (no API key, or offline). Add a key in smartrename-gui > Settings "
                        "or set ANTHROPIC_API_KEY. Continuing without it.", "33"), file=sys.stderr)

    notes = []
    files = core.collect(args.paths, args.recursive, notes=notes)
    for note in notes:
        print(paint(note, "33"), file=sys.stderr)
    roots = [p for p in args.paths if os.path.isdir(os.path.expanduser(p))]
    rows = core.build_plan(files, kinds, cfg, roots=roots, deep=deep)
    show(rows, len(files), args.recursive, args.guesses)

    if not args.guesses:  # names that are only guesses are never renamed unless asked for
        for r in rows:
            if r.guess:
                r.dst = None
    pending = sum(1 for r in rows if r.dst)
    interactive = sys.stdin.isatty()
    try:
        if pending and args.apply:
            go = True
        elif pending and args.ask and interactive:
            go = input(f"\nRename {pending} file(s)? [y/N] ").strip().lower() in ("y", "yes")
        else:
            go = False
            if pending:
                print("Preview only. Add --apply to rename, or use --ask to be asked.")
        if go:
            finished, failed = core.apply(rows, source="terminal")
            for msg in failed:
                print(paint(f"  failed  {msg}", "31"))
            print(f"Renamed {len(finished)} file(s). Undo with: smartrename --undo")
        if args.ask and interactive:
            input("\nPress Enter to close...")
    except (EOFError, KeyboardInterrupt):
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
