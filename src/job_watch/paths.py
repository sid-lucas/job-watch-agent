"""Where job-watch keeps the files of its user: one folder, ~/job-watch/ by default, or $JOB_WATCH_HOME
(to try an empty folder, or a test one). It holds settings.toml and criteria.toml (settings), .env (API keys), data/ (databases,
registry, personal files) and logs/ (run journal); job-watch init creates it.

~/job-watch/ is a visible folder on purpose: the Typst snap reads and writes only non-hidden folders of
the home directory. Nothing here reads a file: the paths only.
"""
import os
from pathlib import Path

ENV_HOME = "JOB_WATCH_HOME"
DEFAULT_HOME = Path.home() / "job-watch"
EXAMPLES_DIR = Path(__file__).parent / "examples"      # shipped with the package


def home() -> Path:
    """The folder of the user's files: $JOB_WATCH_HOME (~ expanded), else ~/job-watch/."""
    return Path(os.environ.get(ENV_HOME) or DEFAULT_HOME).expanduser().absolute()


HOME = home()
SETTINGS_PATH = HOME / "settings.toml"
CRITERIA_PATH = HOME / "criteria.toml"
OLD_CONFIG_PATH = HOME / "user_config.toml"     # the former single file, read while it is alone
ENV_FILE = HOME / ".env"
DATA_DIR = HOME / "data"
LOG_DIR = HOME / "logs"


def shown(path: Path) -> str:
    """A path as said to the user: ~/job-watch/... rather than the whole home directory."""
    try:
        return "~/" + path.relative_to(Path.home()).as_posix()
    except ValueError:
        return str(path)
