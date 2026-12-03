"""Personal settings of the user: user_config.toml at the project root (template: examples/user_config.example.toml
in the package), read once at startup and validated; a problem stops the program with one line per problem.
JOB_WATCH_USER_CONFIG names another file (the tests use the example).
"""
import os
import tomllib
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from job_watch.offers.criteria import Settings, load_settings

BASE_DIR = Path(__file__).resolve().parents[2]     # the root of the checkout (src/job_watch/ -> ../..)
FILE_NAME = "user_config.toml"
EXAMPLES_DIR = Path(__file__).parent / "examples"   # shipped with the package
EXAMPLE_PATH = EXAMPLES_DIR / "user_config.example.toml"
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
    if not path.exists():
        raise SystemExit(f"Missing {path}: copy {EXAMPLE_PATH} to it and edit it.")
    return parse(path.read_text(encoding="utf-8"), path.name)
