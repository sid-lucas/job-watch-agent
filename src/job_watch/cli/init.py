"""Create the job-watch folder (~/job-watch/, or $JOB_WATCH_HOME) with the examples to fill in.

    job-watch init

Adds what is missing and never overwrites a file: running it again is safe. The examples are
fictitious: replace them with your own. .env is readable by you only (chmod 600). Reads no setting:
it works before any of them exists.
"""
import argparse
import shutil
from pathlib import Path

from job_watch import paths

# (path in the job-watch folder, example in the package, what it is for)
FILES = (
    ("user_config.toml", "user_config.example.toml", "your settings: criteria, RSS feeds, companies, letter"),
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


def init(home: Path) -> list[tuple[str, bool, str]]:
    """Create the folder, its subfolders and the missing files: (path, created, what it is for) per file."""
    home.mkdir(parents=True, exist_ok=True)
    for folder in FOLDERS:
        (home / folder).mkdir(parents=True, exist_ok=True)
    done = []
    for name, example, purpose in FILES:
        target = home / name
        created = not target.exists()
        if created:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(paths.EXAMPLES_DIR / example, target)
        if name == ".env":
            target.chmod(0o600)                 # API keys: readable by the user only, even when kept
        done.append((name, created, purpose))
    return done


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="job-watch init", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.parse_args(argv)
    home = paths.HOME
    existed = home.is_dir()
    done = init(home)
    print(f"job-watch folder: {paths.shown(home)}" + (" (already there)" if existed else " (created)"))
    width = max(len(name) for name, _, _ in done) + 2
    for name, created, purpose in done:
        print(f"  {'created' if created else 'kept   '}  {name:<{width}}{purpose}")
    if any(created for _, created, _ in done):
        print("\nThe files created are fictitious examples. Fill in .env and user_config.toml, replace the "
              "profile, the catalog and the templates with your own.")
    else:
        print("\nNothing to add: every file is there (none was changed).")
    print(NEXT_STEPS)
