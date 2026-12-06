"""Import a list of organisations into the registry (registry/importing.py).

    job-watch registry import FILE --dry-run    # what would be done and its cost, without any call
    job-watch registry import FILE              # the organisations with a URL (page judge, no web search)
    job-watch registry import FILE --search     # and the ones without URL (Serper and page judge)

FILE: one organisation per line, "Name" or "Name | URL of its job list"; # starts a comment line
(example: examples/organisations_example.txt in the package). Only certain cases are written to the
registry; the others are listed at the end with their status and reason. A stopped import (Gemini quota
spent, Ctrl+C, --limit) starts again where it stopped: run the same command again.
"""
import argparse
from pathlib import Path

from job_watch import checks, stopping
from job_watch.registry import importing
from job_watch.registry.store import load_registry


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("file", type=Path, help="the list: one organisation per line, Name or Name | URL")
    parser.add_argument("--dry-run", action="store_true",
                        help="say what would be done and its cost (Gemini calls, Serper requests), call nothing")
    parser.add_argument("--search", action="store_true",
                        help="find the organisations without URL by web search (at most 2 Serper requests each)")
    parser.add_argument("--recheck", action="store_true",
                        help="judge again the organisations already in the registry (reported, never changed)")
    parser.add_argument("--restart", action="store_true", help="forget the results of the earlier runs")
    parser.add_argument("--limit", type=int, metavar="N", help="stop after N organisations")


def read_list(path: Path) -> list[importing.ListEntry]:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise SystemExit(f"Cannot read {path}: {error}") from None
    entries, problems = importing.parse_list(text)
    if problems:
        raise SystemExit(f"{path}: fix these lines first, nothing was done:\n" + "\n".join(f"- {p}" for p in problems))
    if not entries:
        raise SystemExit(f"{path}: no organisation in the list")
    return entries


def run(args: argparse.Namespace) -> None:
    if args.limit is not None and args.limit < 1:
        raise SystemExit("--limit: a number from 1")
    entries = read_list(args.file)
    state = {"done": {}, "rechecked": {}} if args.restart else importing.load_state()
    planned = importing.plan(entries, load_registry(), state, args.search, args.recheck)
    if args.dry_run:
        for line in importing.estimate_lines(planned, importing.estimate(planned)):
            print(line)
        return
    checks.require("add_company" if planned.by_search else "registry_add")    # Chromium, and Serper to search
    with stopping.ctrl_c():
        report = importing.run_import(entries, search=args.search, recheck=args.recheck, restart=args.restart,
                                      limit=args.limit, log=lambda line: print(line, flush=True))
    print()
    for line in importing.report_lines(report):
        print(line)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="job-watch registry import", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    add_arguments(parser)
    run(parser.parse_args(argv))
