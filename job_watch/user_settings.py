"""Personal settings of the user: user_config.toml at the project root (template: user_config.example.toml),
read once at startup and validated; a problem stops the program with one line per problem.

The former format, user_config.py, is no longer read: convert_python_config() turns it into TOML once
(scripts/convert_user_config.py), and a user_config.py still present stops the program with what to do.
JOB_WATCH_USER_CONFIG names another file (the tests use the example).
"""
import json
import os
import re
import runpy
import tomllib
from datetime import date
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from job_watch.offers.criteria import Settings, load_settings

BASE_DIR = Path(__file__).parent.parent
FILE_NAME = "user_config.toml"
EXAMPLE_NAME = "user_config.example.toml"
OLD_FILE_NAME = "user_config.py"
ENV_PATH = "JOB_WATCH_USER_CONFIG"


class LetterSettings(BaseModel):
    """The cover letter: its language, and the named tools a written text may only cite from its sources."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    language: str = Field(min_length=1)
    tech_terms: list[str]
    term_exceptions: list[str]


class ToolSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    typst: str = Field(min_length=1)            # the Typst CLI (a name on the PATH, or a path)


class UserConfig(BaseModel):
    """The whole file. profile, criteria, code_criteria, kept_domains, rss_feeds and companies are
    validated by offers/criteria.Settings (load_settings)."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    min_score: int
    max_display: int = Field(ge=1)
    profile: str
    kept_domains: list
    rss_feeds: list = []
    criteria: list
    code_criteria: list = []
    companies: dict = {}
    letter: LetterSettings
    match_sections: dict[str, list[str]]
    tools: ToolSettings


def config_path() -> Path:
    return Path(os.environ.get(ENV_PATH) or BASE_DIR / FILE_NAME)


def _check_old_file(path: Path) -> None:
    """user_config.py next to the settings: never read any more, so said clearly instead of ignored."""
    old = BASE_DIR / OLD_FILE_NAME
    if os.environ.get(ENV_PATH) or not old.exists():
        return
    if not path.exists():
        raise SystemExit(f"{OLD_FILE_NAME} is the former format of your settings and is no longer read. Convert it "
                         f"once: python -m scripts.convert_user_config (it writes {FILE_NAME}), check the result, "
                         f"then delete {OLD_FILE_NAME}.")
    raise SystemExit(f"{OLD_FILE_NAME} is no longer read: your settings are in {FILE_NAME}. Check that file, then "
                     f"delete {OLD_FILE_NAME}.")


def parse(text: str, name: str = FILE_NAME) -> tuple[UserConfig, Settings]:
    """The settings of a TOML text, validated; SystemExit with one line per problem."""
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise SystemExit(f"Invalid {name}: {error}") from None
    try:
        user = UserConfig.model_validate(raw)
    except ValidationError as error:
        lines = []
        for problem in error.errors():
            where = ".".join(str(part) for part in problem["loc"])
            message = {"extra_forbidden": "unknown key (typo?)", "missing": "missing key"}.get(
                problem["type"], problem["msg"].removeprefix("Value error, "))
            lines.append(f"- {where}: {message}")
        raise SystemExit(f"Invalid {name}:\n" + "\n".join(lines)) from None
    settings = load_settings(user.profile, user.criteria, user.code_criteria, user.kept_domains, user.rss_feeds,
                             user.companies, file_name=name)
    return user, settings


def load_user_config() -> tuple[UserConfig, Settings]:
    path = config_path()
    _check_old_file(path)
    if not path.exists():
        raise SystemExit(f"Missing {path.name}: copy {EXAMPLE_NAME} to {FILE_NAME} and edit it.")
    return parse(path.read_text(encoding="utf-8"), path.name)


# ---------- conversion of the former user_config.py (scripts/convert_user_config.py) ----------

# Names of user_config.py -> keys of user_config.toml
OLD_NAMES = {"MIN_SCORE": "min_score", "MAX_DISPLAY": "max_display", "PROFILE": "profile",
             "KEPT_DOMAINS": "kept_domains", "RSS_FEEDS": "rss_feeds", "CRITERIA": "criteria",
             "CODE_CRITERIA": "code_criteria", "COMPANIES": "companies"}
# Settings that were in job_watch/config.py and are personal now: taken from the example, which holds
# the values config.py had
MOVED = ("letter", "match_sections", "tools")
_BARE_KEY = re.compile(r"^[A-Za-z0-9_-]+$")


def _key(name: str) -> str:
    return name if _BARE_KEY.match(name) else json.dumps(name, ensure_ascii=False)


def _value(value, indent: str = "") -> str:
    """One TOML value: strings as basic strings (the JSON escapes are valid TOML), inline tables for
    dicts, arrays on several lines when long."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, dict):
        return "{ " + ", ".join(f"{_key(k)} = {_value(v)}" for k, v in value.items() if v is not None) + " }" \
            if value else "{}"
    if isinstance(value, (list, tuple)):
        items = [_value(v, indent + "    ") for v in value]
        line = "[" + ", ".join(items) + "]"
        if len(line) <= 100:
            return line
        rows, row = [], ""
        for item in items:                      # several items per line, lines of at most 100 characters
            if row and len(indent) + 4 + len(row) + len(item) + 2 > 100:
                rows.append(row.rstrip())
                row = ""
            row += item + ", "
        rows.append(row.rstrip())
        return "[\n" + "".join(f"{indent}    {r}\n" for r in rows) + indent + "]"
    raise ValueError(f"cannot be written in TOML: {value!r}")


def _table(values: dict) -> str:
    return "".join(f"{_key(k)} = {_value(v)}\n" for k, v in values.items() if v is not None)


def to_toml(settings: dict, header: str = "") -> str:
    """The settings as user_config.toml: the plain values first, then [letter], [match_sections],
    [tools], the arrays of tables (rss_feeds, criteria, code_criteria) and one table per company."""
    plain = {k: settings[k] for k in ("min_score", "max_display", "profile", "kept_domains") if k in settings}
    parts = [header, _table(plain)]
    for name in MOVED:
        parts.append(f"[{name}]\n" + _table(settings[name]))
    for name in ("rss_feeds", "criteria", "code_criteria"):
        for item in settings.get(name, []):
            parts.append(f"[[{name}]]\n" + _table(item))
    for company, values in settings.get("companies", {}).items():
        parts.append(f"[companies.{_key(company)}]\n" + _table(values))
    return "\n".join(part for part in parts if part)


def convert_python_config(old_path: Path, example_path: Path | None = None) -> tuple[str, list[str]]:
    """(TOML text, notes) from a user_config.py: its settings under their new names, the "domains" of
    the companies left out (no longer used), the moved settings taken from the example. The text is
    checked by parse() before it is returned."""
    values = runpy.run_path(str(old_path))
    example = tomllib.loads((example_path or BASE_DIR / EXAMPLE_NAME).read_text(encoding="utf-8"))
    settings, notes = {}, []
    for old, new in OLD_NAMES.items():
        if old in values:
            settings[new] = values[old]
    for company, entry in settings.get("companies", {}).items():
        if isinstance(entry, dict) and "domains" in entry:
            settings["companies"][company] = {k: v for k, v in entry.items() if k != "domains"}
            notes.append(f'companies["{company}"]: "domains" left out (no longer used)')
    for name in MOVED:
        settings[name] = example[name]
        notes.append(f"[{name}]: the values of {EXAMPLE_NAME} (formerly in job_watch/config.py)")
    ignored = sorted(name for name in values if name.isupper() and name not in OLD_NAMES)
    if ignored:
        notes.append(f"not converted (unknown settings): {', '.join(ignored)}")
    header = (f"# Personal settings of job-watch, converted from {OLD_FILE_NAME} on {date.today().isoformat()}.\n"
              f"# What each setting means: {EXAMPLE_NAME}.\n")
    text = to_toml(settings, header)
    parse(text, FILE_NAME)                      # the converted file must be valid as it is
    return text, notes
