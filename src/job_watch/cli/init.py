"""Create the job-watch folder (~/job-watch/, or $JOB_WATCH_HOME) with the examples to fill in.

    job-watch init

Adds what is missing and never overwrites a file: running it again is safe. The examples are
fictitious: replace them with your own. .env is readable by you only (chmod 600). Reads no setting:
it works before any of them exists.

A former user_config.toml (the single settings file before v3.5) is split into settings.toml and
criteria.toml, with its comments, and renamed to user_config.toml.bak; when it cannot be split safely,
nothing changes and it stays in use.
"""
import argparse
import shutil
from pathlib import Path

from job_watch import paths
from job_watch.settings_split import OLD_NAME, SplitError, split_old_config

# (path in the job-watch folder, example in the package, what it is for)
FILES = (
    ("settings.toml", "settings.example.toml", "your settings: score, local model, labels, letter"),
    ("criteria.toml", "criteria.example.toml", "what you look for: criteria, RSS feeds, companies"),
    (".env", "env.example", "your API keys: GEMINI_API_KEY (needed), SERPER_API_KEY (to add companies)"),
    ("data/personal/profile.md", "profile_example.md", "your profile, read by local models only"),
    ("data/personal/catalog.md", "catalog_example.md", "projects, skills and letter sentences for the CV and letter"),
    ("data/personal/templates/CV.typ", "templates/CV.typ", "your Typst CV"),
    ("data/personal/templates/LETTER.typ", "templates/LETTER.typ", "your Typst cover letter"),
)
NEXT_STEPS = """
Next steps:
  1. job-watch setup-browser    install the browser that reads the career sites
  2. job-watch doctor           what is ready, what is missing (Ollama, its model...) and the command to run
  3. job-watch                  open the app"""
FOLDERS = ("data/personal/applications", "logs")


SETTINGS_FILES = ("settings.toml", "criteria.toml")


def init(home: Path) -> tuple[list[tuple[str, bool, str]], str]:
    """Create the folder, its subfolders and the missing files: (path, created, what it is for) per file,
    and what was done to a former user_config.toml (one line, "" when nothing)."""
    home.mkdir(parents=True, exist_ok=True)
    for folder in FOLDERS:
        (home / folder).mkdir(parents=True, exist_ok=True)
    try:
        split = split_old_config(home)
    except SplitError as error:
        split = f"{OLD_NAME} kept as it is, still in use: it could not be split ({error})"
    # Not split and still the file in use: no example settings next to it (they would replace it)
    kept_old = (home / OLD_NAME).exists() and not any((home / name).exists() for name in SETTINGS_FILES)
    done = []
    for name, example, purpose in FILES:
        if kept_old and name in SETTINGS_FILES:
            continue
        target = home / name
        created = not target.exists()
        if created:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(paths.EXAMPLES_DIR / example, target)
        if name == ".env":
            target.chmod(0o600)                 # API keys: readable by the user only, even when kept
        done.append((name, created, purpose))
    return done, split


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="job-watch init", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.parse_args(argv)
    home = paths.HOME
    existed = home.is_dir()
    done, split = init(home)
    print(f"job-watch folder: {paths.shown(home)}" + (" (already there)" if existed else " (created)"))
    if split:
        print(f"  {split}")
    width = max(len(name) for name, _, _ in done) + 2
    for name, created, purpose in done:
        print(f"  {'created' if created else 'kept   '}  {name:<{width}}{purpose}")
    if any(created for _, created, _ in done):
        print("\nThe files created are fictitious examples. Fill in .env, settings.toml and criteria.toml, replace the "
              "profile, the catalog and the templates with your own.")
    elif not split:
        print("\nNothing to add: every file is there (none was changed).")
    print(NEXT_STEPS)
