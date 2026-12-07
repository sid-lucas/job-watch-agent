"""Check what job-watch needs: the job-watch folder and its settings, the profile and its facts, Chromium,
Ollama and its models, Typst, the API keys (the Gemini key is tested with Google); then which steps can
run. Starts no browser and calls no model.

    job-watch doctor

Exit status 1 when a step cannot run; a missing Serper key only warns (it is optional: it only serves
to add a company from the app).
"""
import argparse

from job_watch import paths

# (step, as shown, options of checks.needs)
STEPS = (("collect", "Collect (RSS and career sites)", {}), ("match", "Match", {}),
         ("generate", "Generate CV and letter", {}), ("add_company", "Add a company", {}))


def collect_without_gemini() -> str:
    """What a collection does when Gemini cannot answer (settings.toml, [collect] continue_local)."""
    from job_watch import config
    from job_watch.llm import measured_local_models
    if not measured_local_models():
        return "stops without Gemini"
    if config.CONTINUE_LOCAL:
        return "goes on with the local model without Gemini (slow; continue_local in settings.toml)"
    return "stops without Gemini (continue_local = true in settings.toml: local model, slow)"


def line(ok: bool, name: str, detail: str, fix: str = "", indent: str = "", optional: bool = False) -> str:
    text = f"  {'✓' if ok else '!' if optional else '✗'} {indent}{name:<{18 - len(indent)}}{detail}"
    return text + (f"\n      → {fix}" if fix else "")


def show_profile() -> None:
    """The profile and its facts (matching/profile.py: read locally, shown here only): a line of a fact that
    cannot be read is named with what is expected. Never blocks a step: an unknown fact is checked by hand."""
    from job_watch.matching.profile import check_profile
    found = check_profile()
    if found is None:
        print(line(False, "Profile", "missing", "run: job-watch init", optional=True))
        return
    shown, problems, missing = found
    print(line(True, "Profile", shown))
    detail = "every one read" if not missing and not problems else ", ".join(filter(None, [
        f"{len(problems)} line(s) cannot be read" if problems else "",
        f"not given: {', '.join(missing)}" if missing else ""]))
    print(line(not problems and not missing, "facts", detail, indent="  ", optional=True))
    for problem in problems:
        print(f"      → {problem}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="job-watch doctor", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.parse_args(argv)
    from job_watch.user_settings import config_files
    files = config_files(paths.HOME)
    ready = paths.HOME.is_dir() and all(path.exists() for path in files)
    print(line(ready, "job-watch folder", paths.shown(paths.HOME), "" if ready else "run: job-watch init"))
    if not ready:
        raise SystemExit(1)
    from job_watch import checks                # reads and checks the settings (a problem stops here)
    if len(files) == 1:                         # the former single file
        print(line(False, "Settings", f"{paths.shown(files[0])} (former single file, read until the next "
                   "version)", "run: job-watch init (splits it into settings.toml and criteria.toml, keeps a copy)",
                   optional=True))
    else:
        print(line(True, "Settings", ", ".join(paths.shown(path) for path in files)))
    show_profile()
    found = checks.run(checks.all_names())
    for name, check in found.items():
        print(line(check.ok, check.name, check.detail, check.fix, indent="  " if name.startswith("model:") else "",
                   optional=check.optional))
    for warning in checks.untested_models():
        print(f"  ! {warning}")
    print("\nSteps:")
    blocked = False
    for step, label, options in STEPS:
        failed, warnings = checks.problems(step, found, **options)
        needed = [c for c in failed if not c.optional]
        blocked |= bool(needed)
        state = ("blocked: " + ", ".join(c.name for c in needed) if needed
                 else "off without " + ", ".join(c.name for c in failed) + " (optional)" if failed
                 else collect_without_gemini() if warnings and step == "collect"
                 else "ready" + (f" (without {', '.join(c.name for c in warnings)})" if warnings else ""))
        print(f"  {'✗' if needed else '!' if failed else '✓'} {label:<32}{state}")
    if blocked:
        raise SystemExit(1)
