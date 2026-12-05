"""The job-watch command: the terminal app by default, the steps as subcommands.

    job-watch init                  # create the job-watch folder (~/job-watch/) with examples to fill in
    job-watch doctor                # check what job-watch needs (Chromium, Ollama, Typst, keys)
    job-watch                       # the terminal app
    job-watch collect [...]         # collect, score and store new offers (RSS and career sites)
    job-watch match [...]           # requirements of the best offers, compared with the profile (local)
    job-watch generate [...]        # CV and cover letter of one offer (local)
    job-watch rescore [...]         # scores again from the stored answers after a change of criteria
    job-watch registry add|show     # the registry of the companies' job lists
    job-watch <command> --help      # the options of a command

Ctrl+C stops a command without a traceback: collect, match and generate stop at the next safe point and
say what is kept (a second Ctrl+C quits at once). Each subcommand parses its own options. Modules are imported only when their command runs: --help and
--version never read the settings.
"""
import importlib
import sys
from importlib.metadata import PackageNotFoundError, version

# command -> (module, one line of help)
COMMANDS = {
    "init": ("job_watch.cli.init", "create the job-watch folder (~/job-watch/) with examples to fill in"),
    "doctor": ("job_watch.cli.doctor", "check Chromium, Ollama and its models, Typst, the API keys"),
    "setup-browser": ("job_watch.cli.setup_browser", "install the Chromium of Playwright for job-watch"),
    "collect": ("job_watch.cli.collect", "collect, score and store new offers (RSS and career sites)"),
    "match": ("job_watch.cli.match", "requirements of the best offers, compared with the profile (local)"),
    "generate": ("job_watch.cli.generate", "CV and cover letter of one offer (local)"),
    "rescore": ("job_watch.cli.rescore", "scores again from the stored answers after a change of criteria"),
    "registry": ("job_watch.cli.registry", "the registry of the companies' job lists: add, show"),
}
# Tools for the development of job-watch, left out of the main help
DEV_COMMANDS = {
    "check-model": ("job_watch.cli.check_model", "check that a model works for every task before enabling it"),
    "collect-site": ("job_watch.cli.collect_site", "collect one job list and print what was found (writes nothing)"),
    "forget-company": ("job_watch.cli.forget_company", "delete the stored offers of a company, to collect it again"),
}


def package_version() -> str:
    try:
        return version("job-watch")
    except PackageNotFoundError:            # run from a checkout that was never installed
        return "unknown (not installed)"


def usage(commands: dict, prefix: str = "job-watch") -> str:
    width = max(len(name) for name in commands) + 2
    lines = [f"usage: {prefix} [command] [options]", "", "commands:"]
    lines += [f"  {name:<{width}}{text}" for name, (_module, text) in commands.items()]
    if prefix == "job-watch":
        lines = lines[:1] + ["", "With no command: the terminal app."] + lines[1:]
        lines += ["", f"{prefix} <command> --help: the options of a command. {prefix} --version: the version."]
    return "\n".join(lines)


def run(commands: dict, argv: list[str], prefix: str) -> None:
    name, rest = argv[0], argv[1:]
    if name in ("-h", "--help"):
        print(usage(commands, prefix))
        return
    if name not in commands:
        raise SystemExit(f"{prefix}: unknown command {name!r}\n\n{usage(commands, prefix)}")
    from job_watch.stopping import Cancelled
    try:
        importlib.import_module(commands[name][0]).main(rest)
    except (KeyboardInterrupt, Cancelled):
        # Ctrl+C in a command without a stop of its own, or a second Ctrl+C: no traceback. The databases
        # roll back what they were writing, a document is written in a copy of its folder (stopping.py).
        print("\nStopped at once (Ctrl+C): what was saved before is kept, the step in progress was not saved "
              "and is done again on the next run.", file=sys.stderr)
        raise SystemExit(130) from None


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        from job_watch.tui.app import main as app
        app()
    elif argv[0] == "--version":
        print(f"job-watch {package_version()}")
    elif argv[0] == "dev":
        if len(argv) == 1:
            raise SystemExit(usage(DEV_COMMANDS, "job-watch dev"))
        run(DEV_COMMANDS, argv[1:], "job-watch dev")
    else:
        run(COMMANDS, argv, "job-watch")
