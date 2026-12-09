"""Split the former single settings file, user_config.toml, into settings.toml (how the app behaves) and
criteria.toml (what the user looks for: criteria, RSS feeds, companies), for job-watch init.

The text is split, not the values: comments, order and layout stay as the user wrote them. A comment
block right above a key or a table goes with it; a free comment stays in the file of what precedes it.
The result is checked before anything is written: the two files read together give exactly the values
of the former file, with no key in both; otherwise nothing changes and the former file stays in use.
The former file is renamed to a copy (user_config.toml.bak), and no file is ever overwritten.
Reads no setting (it runs before any of them is valid): tomllib and paths only.
"""
import tomllib
from pathlib import Path

SETTINGS_NAME, CRITERIA_NAME, OLD_NAME = "settings.toml", "criteria.toml", "user_config.toml"
# The top-level keys of criteria.toml; every other key belongs to settings.toml
CRITERIA_KEYS = ("profile", "kept_domains", "rss_feeds", "criteria", "code_criteria", "companies", "signals", "roles")
# The head of the former example, wrong once split (the new heads replace it)
OLD_HEAD = ("# Personal settings template. Copy this file to user_config.toml and edit it.\n"
            "# Read once at startup and checked: a problem stops the program with one line per problem.\n")

SETTINGS_HEAD = ("# job-watch settings: how the app behaves. What you look for (criteria, RSS feeds, companies) "
                 "is in criteria.toml.\n# Split from user_config.toml by job-watch init (a copy of it: {backup}).\n\n")
CRITERIA_HEAD = ("# job-watch criteria: what you look for and where. How the app behaves is in settings.toml.\n"
                 "# Split from user_config.toml by job-watch init (a copy of it: {backup}).\n\n")


class SplitError(Exception):
    """The former file cannot be split safely (why, said to the user)."""


def file_of(key: str) -> str:
    """The file a top-level key belongs to."""
    return CRITERIA_NAME if key in CRITERIA_KEYS else SETTINGS_NAME


def _statements(lines: list[str]):
    """(kind, lines) in order: "blank", "comment", "table" (a [table] or [[array]] header, with its first
    key) or "key" (a key = value, over several lines for a multi-line value), each the shortest run of
    lines that TOML reads alone."""
    i = 0
    while i < len(lines):
        stripped = lines[i].strip()
        if not stripped or stripped.startswith("#"):
            yield ("blank" if not stripped else "comment"), [lines[i]], ""
            i += 1
            continue
        for j in range(i + 1, len(lines) + 1):
            try:
                read = tomllib.loads("".join(lines[i:j]))
                break
            except tomllib.TOMLDecodeError:
                continue
        else:
            raise SplitError(f"line {i + 1} cannot be read")
        yield ("table" if stripped.startswith("[") else "key"), lines[i:j], next(iter(read), "")
        i = j


def split_text(text: str) -> tuple[str, str]:
    """(settings text, criteria text) of a user_config.toml text, without the heads; checked: SplitError."""
    try:
        whole = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise SplitError(f"it is not valid TOML ({error})") from None
    out: dict[str, list[str]] = {SETTINGS_NAME: [], CRITERIA_NAME: []}
    current, pending, in_tables = SETTINGS_NAME, [], False
    body = text.removeprefix(OLD_HEAD)
    for kind, lines, key in _statements(body.splitlines(keepends=True)):
        if kind == "comment":
            pending += lines                    # goes with what comes right after it
            continue
        if kind == "blank":
            out[current] += pending + lines
        else:
            if kind == "table" or not in_tables:
                current = file_of(key)
            in_tables |= kind == "table"
            out[current] += pending + lines
        pending = []
    out[current] += pending
    settings, criteria = ("".join(out[name]).strip("\n") + "\n" for name in (SETTINGS_NAME, CRITERIA_NAME))
    read_settings, read_criteria = tomllib.loads(settings), tomllib.loads(criteria)
    if set(read_settings) & set(read_criteria) or {**read_settings, **read_criteria} != whole:
        raise SplitError("its values would change once split")
    return settings, criteria


def backup_path(home: Path) -> Path:
    """The first free name for the copy of the former file: user_config.toml.bak, .bak2..."""
    for number in range(1, 1000):
        path = home / f"{OLD_NAME}.bak{number if number > 1 else ''}"
        if not path.exists():
            return path
    raise SplitError("no free name for its copy")


def split_old_config(home: Path) -> str:
    """Split home/user_config.toml when it is there and neither settings.toml nor criteria.toml is: what was
    done, said in one line ("" when there was nothing to do). SplitError: nothing changed."""
    old, settings_path, criteria_path = home / OLD_NAME, home / SETTINGS_NAME, home / CRITERIA_NAME
    if not old.exists() or settings_path.exists() or criteria_path.exists():
        return ""
    settings, criteria = split_text(old.read_text(encoding="utf-8"))
    backup = backup_path(home)
    written = []
    try:
        for path, text in ((settings_path, SETTINGS_HEAD.format(backup=backup.name) + settings),
                           (criteria_path, CRITERIA_HEAD.format(backup=backup.name) + criteria)):
            with path.open("x", encoding="utf-8") as file:      # "x": never overwrite a file
                written.append(path)
                file.write(text)
        old.rename(backup)
    except OSError as error:
        for path in written:                    # all or nothing: the former file stays in use
            path.unlink(missing_ok=True)
        raise SplitError(f"the files could not be written ({error.strerror or error})") from None
    return f"{OLD_NAME} split into {SETTINGS_NAME} and {CRITERIA_NAME} (copy kept: {backup.name})"
