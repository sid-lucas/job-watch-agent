"""The registry of the companies' job lists on the command line (the app adds companies with Collect, a).

    job-watch registry add "COMPANY" URL     # a known job list: robots.txt, then the page judge (1 LLM call)
    job-watch registry import FILE [--dry-run] [--search]    # a list of organisations (cli/registry_import.py)
    job-watch registry show                  # status and job list of each company (read only)

add makes no web search (no Serper credit): the page judge must confirm a job list owned by the company,
otherwise nothing is written and the reason is printed. import does the same for each line "Name | URL" of
a file, and finds the lines "Name" by web search with --search only; it resumes where it stopped.
"""
import argparse

from job_watch import checks
from job_watch.cli import registry_import
from job_watch.registry.add import check_known_list
from job_watch.registry.store import load_registry, save_registry

STATUSES = ("ok", "blocked", "not_found", "to_check")


def add(company: str, url: str) -> None:
    checks.require("registry_add")             # Chromium: the page judge reads the rendered page
    registry = load_registry()
    result = check_known_list(company, url, registry)
    if not result.added:
        print(f"REFUSED  {company}: {result.reason}")
        raise SystemExit(1)
    registry[company] = result.entry
    save_registry(registry)
    print(f"ADDED    {company}: {result.entry['jobs_url']}\n         {result.reason}")


def show() -> None:
    registry = load_registry()
    for status in STATUSES:
        companies = sorted(c for c, e in registry.items() if e["status"] == status)
        print(f"\n{status.upper()} ({len(companies)})")
        for company in companies:
            entry = registry[company]
            checked = "judge" if "verified" in entry else "rules only"
            print(f"  {company:26} {checked:11} {entry['jobs_url'] or '-'}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="job-watch registry", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    adding = commands.add_parser("add", help="add a company from a known job list URL (page judge, no web search)")
    adding.add_argument("company", help="name of the company, as it will appear in the registry")
    adding.add_argument("url", help="URL of its job list")
    importing = commands.add_parser("import", help="import a list of organisations (Name or Name | URL per line)",
                                    description=registry_import.__doc__,
                                    formatter_class=argparse.RawDescriptionHelpFormatter)
    registry_import.add_arguments(importing)
    commands.add_parser("show", help="status and job list of each company (read only)")
    args = parser.parse_args(argv)
    if args.command == "add":
        add(args.company, args.url)
    elif args.command == "import":
        registry_import.run(args)
    else:
        show()
