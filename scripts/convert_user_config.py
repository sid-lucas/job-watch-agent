"""Convert the former personal settings, user_config.py, into user_config.toml (once).

Reads user_config.py (it runs it, as the program used to), writes user_config.toml with the same
settings under their new names, and says what changed: the "domains" of the companies are left out
(no longer used), the letter, profile sections and Typst settings come from user_config.example.toml
(they were in job_watch/config.py). The result is checked as the program checks it at startup.
Nothing is overwritten without --force, and user_config.py is never changed: delete it yourself once
the new file is right.

    python -m scripts.convert_user_config
    python -m scripts.convert_user_config --dry-run      # print the TOML, write nothing
"""
import argparse

from job_watch.user_settings import BASE_DIR, FILE_NAME, OLD_FILE_NAME, convert_python_config


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=f"Convert {OLD_FILE_NAME} into {FILE_NAME}.")
    parser.add_argument("--dry-run", action="store_true", help="print the TOML, write nothing")
    parser.add_argument("--force", action="store_true", help=f"overwrite an existing {FILE_NAME}")
    args = parser.parse_args(argv)
    old, new = BASE_DIR / OLD_FILE_NAME, BASE_DIR / FILE_NAME
    if not old.exists():
        raise SystemExit(f"No {OLD_FILE_NAME} to convert in {BASE_DIR}.")
    if new.exists() and not args.force and not args.dry_run:
        raise SystemExit(f"{FILE_NAME} already exists: nothing written (--force to overwrite it).")
    text, notes = convert_python_config(old)
    if args.dry_run:
        print(text)
    else:
        new.write_text(text, encoding="utf-8")
        print(f"Written: {new}")
    for note in notes:
        print(f"- {note}")
    if not args.dry_run:
        print(f"Check {FILE_NAME} (comments of {OLD_FILE_NAME} are not kept; the example explains each setting), "
              f"then delete {OLD_FILE_NAME}: the program stops while it is still there.")


if __name__ == "__main__":
    main()
