"""Personal settings of the user: user_config.toml in the job-watch folder (paths.py; template:
examples/user_config.example.toml in the package), read once at startup and validated; a problem stops
the program with one line per problem. A missing folder or file says to run job-watch init.
"""
import tomllib
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from job_watch import paths
from job_watch.offers.criteria import Settings, load_settings

FILE_NAME = paths.USER_CONFIG_PATH.name
EXAMPLE_PATH = paths.EXAMPLES_DIR / "user_config.example.toml"


class LetterSettings(BaseModel):
    """The cover letter: its language, and the named tools a written text may only cite from its sources."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    language: str = Field(min_length=1)
    tech_terms: list[str]
    term_exceptions: list[str]


class ToolSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    typst: str = Field(min_length=1)            # the Typst CLI (a name on the PATH, or a path)


class LocalModelSettings(BaseModel):
    """The Ollama models that run on this computer: one for every local task (default), and optionally
    another one for a task. The recommended ones per task: checks.RECOMMENDED_MODELS."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    default: str = Field(default="gemma4:12b", min_length=1)
    match: str | None = Field(default=None, min_length=1)       # matching, CV, local fallback on public data
    letter: str | None = Field(default=None, min_length=1)      # contribution of the cover letter

    def model(self, task: str) -> str:
        """The model of a task ("match", "letter"): its own when set, else the default one."""
        return getattr(self, task) or self.default


class MatchLabelSettings(BaseModel):
    """The label of a matched offer (matching/labels.py): the match percent from which it is Apply, and the
    share of must requirements (soft skills apart) left unknown above which it is Check."""
    model_config = ConfigDict(extra="forbid")
    apply_min: float = Field(default=70, ge=0, le=100)
    unknown_max: float = Field(default=0.25, ge=0, le=1)


# The value of a requirement shown by a line of the profile, by the level tag of that line ([Pro]...) and
# by its marks ("(ancien)", "(léger)"): the tags of the profile format (matching/profile.LEVELS)
LEVEL_VALUES = {"Pro": 1.0, "Projet": 0.8, "Labo": 0.6, "Cours": 0.5, "En cours": 0.5, "ancien": 0.6, "léger": 0.6}


def level_values(given: dict) -> dict[str, float]:
    """The values of [match_levels]: the defaults, replaced by the ones given (known names, 0 to 1)."""
    unknown = sorted(set(given) - set(LEVEL_VALUES))
    if unknown:
        raise ValueError(f"unknown level {', '.join(unknown)} (known: {', '.join(LEVEL_VALUES)})")
    wrong = [name for name, value in given.items() if not isinstance(value, (int, float)) or not 0 <= value <= 1]
    if wrong:
        raise ValueError(f"{', '.join(wrong)}: a number from 0 to 1")
    return {**LEVEL_VALUES, **{name: float(value) for name, value in given.items()}}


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
    match_labels: MatchLabelSettings = MatchLabelSettings()
    match_levels: dict = Field(default_factory=dict, validate_default=True)     # the defaults, completed

    @field_validator("match_levels")
    @classmethod
    def _levels(cls, value: dict) -> dict[str, float]:
        return level_values(value)
    tools: ToolSettings
    local_models: LocalModelSettings = LocalModelSettings()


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


def load_user_config(home: Path | None = None) -> tuple[UserConfig, Settings]:
    """The settings of user_config.toml in the job-watch folder (paths.HOME by default)."""
    home = paths.HOME if home is None else home
    if not home.is_dir():
        raise SystemExit(f"No job-watch folder yet ({paths.shown(home)}): run `job-watch init` to create it, "
                         f"then fill in your settings (or set {paths.ENV_HOME} to another folder).")
    path = home / FILE_NAME
    if not path.exists():
        raise SystemExit(f"Missing {paths.shown(path)}: run `job-watch init` (it adds what is missing and never "
                         f"overwrites a file).")
    return parse(path.read_text(encoding="utf-8"), path.name)
