"""Personal settings of the user, in the job-watch folder (paths.py): settings.toml (how the app behaves)
and criteria.toml (what the user looks for: criteria, RSS feeds, companies); templates in examples/ of the
package. Read once at startup and validated; a problem stops the program with one line per problem, under
the name of its file. A missing folder or file says to run job-watch init.

The former single file, user_config.toml, is still read when it is there alone (job-watch doctor warns;
job-watch init splits it: settings_split.py).
"""
import tomllib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError, field_validator, model_validator

from job_watch import paths
from job_watch.offers.criteria import Settings, load_settings
from job_watch.settings_split import CRITERIA_NAME, OLD_NAME, SETTINGS_NAME, file_of

SETTINGS_EXAMPLE = paths.EXAMPLES_DIR / "settings.example.toml"
CRITERIA_EXAMPLE = paths.EXAMPLES_DIR / "criteria.example.toml"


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


class CollectSettings(BaseModel):
    """The collection: how long a company list read completely is not read again (hours, 0: read every
    time), whether a collection goes on with the local model when Gemini cannot answer (else it stops
    after the current company), the pre-filter of the listed offers by the code (offers/prefilter.py:
    countries, seniority words, other title words to exclude, languages accepted for the text of an ad;
    empty: no filter) and the pages read at most per job list."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    reread_hours: float = Field(default=20, ge=0)
    continue_local: StrictBool = False         # true or false only ("yes" would read as true)
    countries: list[str] = []
    seniority_words: list[str] = []
    exclude_title_words: list[str] = []
    ad_languages: list[str] = ["fr", "en"]      # ISO 639-1 codes; empty: no filter
    max_pages: int = Field(default=10, ge=1)

    @field_validator("countries")
    @classmethod
    def _countries(cls, value: list[str]) -> list[str]:
        from job_watch.offers.prefilter import country_code
        unknown = [name for name in value if not country_code(name)]
        if unknown:
            raise ValueError(f"unknown country {', '.join(unknown)} (a name or an ISO code, as \"France\" or \"FR\")")
        return value

    @field_validator("seniority_words", "exclude_title_words")
    @classmethod
    def _words(cls, value: list[str]) -> list[str]:
        if any(not word.strip() for word in value):
            raise ValueError("an empty word")
        return [word.strip() for word in value]

    @field_validator("ad_languages")
    @classmethod
    def _languages(cls, value: list[str]) -> list[str]:
        codes = [code.strip().lower() for code in value]
        wrong = [code for code in codes if len(code) != 2 or not code.isalpha()]
        if wrong:
            raise ValueError(f"not a language code: {', '.join(wrong)} (two letters, as \"fr\" or \"en\")")
        return codes


class KieSettings(BaseModel):
    """Kie, the paid relay used once every free Gemini model is out for the run: the most spent per day, in
    USD (0: Kie off)."""
    model_config = ConfigDict(extra="forbid")
    daily_budget_usd: float = Field(default=0, ge=0)


# Keys of [match_labels] before 3.8.0 (a gap of years), read as the new ones (the number of years asked) when
# those are missing: the old thresholds of Not eligible and of the soft blockers; years_gap_ok has none
OLD_YEARS_KEYS = {"years_gap_not_eligible": "years_asked_not_eligible", "soft_years_gap": "years_asked_long_shot",
                  "years_gap_ok": None}


class MatchLabelSettings(BaseModel):
    """The label of a matched offer (matching/labels.py): the match percent from which it is Apply, and the
    share of must requirements (soft skills apart) left unknown above which it is Check. The match percent:
    coverage of the requirements and fit of the role, weighted (coverage_weight, role_weight); the fit of the
    role starts from the class of the role given by the extraction (role_fit_targeted, role_fit_adjacent,
    role_fit_unknown; an off-target role is Not eligible). Years of experience asked when the profile has
    fewer (matching/eligibility.py): from years_asked_not_eligible asked the offer is Not eligible, from
    years_asked_long_shot at most Long shot, below nothing. The level of the position: excluded_seniority is
    Not eligible. A soft blocker (a degree above the profile, a required language the profile does not
    list): at most Long shot; Not eligible with a second one, with years_asked_long_shot or more asked above
    the profile, or under long_shot_min. Several years of experience required without a number count as
    vague_years asked. The keys before 3.8.0 (years_gap_not_eligible, soft_years_gap, years_gap_ok) are read
    when the new ones are missing (OLD_YEARS_KEYS)."""
    model_config = ConfigDict(extra="forbid")
    apply_min: float = Field(default=70, ge=0, le=100)
    unknown_max: float = Field(default=0.25, ge=0, le=1)
    coverage_weight: float = Field(default=0.5, ge=0)
    role_weight: float = Field(default=0.5, ge=0)
    role_fit_targeted: float = Field(default=80, ge=0, le=100)
    role_fit_adjacent: float = Field(default=50, ge=0, le=100)
    role_fit_unknown: float = Field(default=50, ge=0, le=100)
    years_asked_not_eligible: float = Field(default=3, gt=0)
    years_asked_long_shot: float = Field(default=2, gt=0)
    excluded_seniority: list[Literal["intern", "junior", "mid", "senior", "lead"]] = ["senior", "lead"]
    long_shot_min: float = Field(default=40, ge=0, le=100)
    vague_years: int = Field(default=3, ge=1, le=40)

    @model_validator(mode="before")
    @classmethod
    def _old_years_keys(cls, data):
        if not isinstance(data, dict):
            return data
        data = dict(data)
        for old, new in OLD_YEARS_KEYS.items():
            value = data.pop(old, None)
            if new and value is not None:
                data.setdefault(new, value)
        return data

    @model_validator(mode="after")
    def _consistent(self):
        if self.coverage_weight + self.role_weight <= 0:
            raise ValueError("coverage_weight and role_weight cannot both be 0")
        if self.years_asked_long_shot > self.years_asked_not_eligible:
            raise ValueError("years_asked_long_shot cannot be above years_asked_not_eligible")
        if self.long_shot_min > self.apply_min:
            raise ValueError("long_shot_min cannot be above apply_min")
        return self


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
    collect: CollectSettings = CollectSettings()
    kie: KieSettings = KieSettings()
    profile: str
    kept_domains: list
    rss_feeds: list = []
    criteria: list
    code_criteria: list = []
    companies: dict = {}
    signals: dict = {}
    roles: dict = {}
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


def _read(text: str, name: str) -> dict:
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise SystemExit(f"Invalid {name}: {error}") from None


def _validate(raw: dict, where) -> tuple[UserConfig, Settings]:
    """The settings of the values of every file (where: the file name of a top-level key); SystemExit
    with one line per problem, under the name of its file."""
    problems: dict[str, list[str]] = {}
    try:
        user = UserConfig.model_validate(raw)
    except ValidationError as error:
        for problem in error.errors():
            where_ = ".".join(str(part) for part in problem["loc"])
            message = {"extra_forbidden": "unknown key (typo?)", "missing": "missing key"}.get(
                problem["type"], problem["msg"].removeprefix("Value error, "))
            problems.setdefault(where(str(problem["loc"][0])), []).append(f"- {where_}: {message}")
        raise SystemExit("\n".join(f"Invalid {name}:\n" + "\n".join(lines) for name, lines in problems.items())) from None
    settings = load_settings(user.profile, user.criteria, user.code_criteria, user.kept_domains, user.rss_feeds,
                             user.companies, file_name=where("criteria"), signals=user.signals, roles=user.roles)
    return user, settings


def parse(text: str, name: str = OLD_NAME) -> tuple[UserConfig, Settings]:
    """The settings of one TOML text holding every key (the former user_config.toml); SystemExit with one
    line per problem."""
    return _validate(_read(text, name), lambda _key: name)


def parse_files(settings_text: str, criteria_text: str) -> tuple[UserConfig, Settings]:
    """The settings of settings.toml and criteria.toml; a key in the other file is named with its place."""
    settings, criteria = _read(settings_text, SETTINGS_NAME), _read(criteria_text, CRITERIA_NAME)
    origin = {key: name for name, raw in ((SETTINGS_NAME, settings), (CRITERIA_NAME, criteria)) for key in raw}
    misplaced = [(name, key) for key, name in origin.items() if key in UserConfig.model_fields and file_of(key) != name]
    if misplaced:
        raise SystemExit("\n".join(f"Invalid {name}:\n- {key}: belongs in {file_of(key)}" for name, key in misplaced))
    # A problem under the file its key comes from (a missing key: the file it belongs to)
    return _validate({**settings, **criteria}, lambda key: origin.get(key, file_of(key)))


def config_files(home: Path) -> list[Path]:
    """The files of the settings: settings.toml and criteria.toml, or the former user_config.toml when it
    is there alone (read for one more version)."""
    old = home / OLD_NAME
    new = [home / SETTINGS_NAME, home / CRITERIA_NAME]
    return [old] if old.exists() and not any(path.exists() for path in new) else new


def load_user_config(home: Path | None = None) -> tuple[UserConfig, Settings]:
    """The settings of the files of the job-watch folder (paths.HOME by default)."""
    home = paths.HOME if home is None else home
    if not home.is_dir():
        raise SystemExit(f"No job-watch folder yet ({paths.shown(home)}): run `job-watch init` to create it, "
                         f"then fill in your settings (or set {paths.ENV_HOME} to another folder).")
    files = config_files(home)
    missing = [paths.shown(path) for path in files if not path.exists()]
    if missing:
        raise SystemExit(f"Missing {' and '.join(missing)}: run `job-watch init` (it adds what is missing and never "
                         f"overwrites a file).")
    if len(files) == 1:
        return parse(files[0].read_text(encoding="utf-8"), files[0].name)
    return parse_files(*(path.read_text(encoding="utf-8") for path in files))
