"""Progress lines of the runs: shown on the terminal exactly as before, and kept in logs/<date>.log.

    report.say("fetch_rss: jobs.ch: 12 offers")   # terminal (or the app, later) + journal
    report.open_log()                            # entry points of the collection only

The journal is written only after open_log() (main.py, collection scripts); without it, say() is a
plain print. Its lines are run information about public data (companies, counts, offer titles,
errors): personal data (profile, matching answers, letters) never goes through it, and logs/ is
outside data/personal/ and out of Git.
"""
import contextlib
import logging
import traceback
from collections.abc import Callable, Iterator
from datetime import date
from pathlib import Path

from job_watch import config

LOGGER = logging.getLogger("job_watch.run")
LOGGER.setLevel(logging.INFO)
LOGGER.propagate = False                     # only the journal file, never the root logger


def _print(line: str) -> None:
    print(line, flush=True)


_echo: Callable[[str], None] = _print


def say(line: str) -> None:
    """One progress line: shown, and written to the journal when it is open (without the blank lines
    that only space out the terminal output)."""
    _echo(line)
    if line.strip():
        LOGGER.info(line.strip("\n"))


def note(line: str) -> None:
    """A line for the journal only (start of a run, its command line), not shown."""
    LOGGER.info(line)


def failure(line: str) -> None:
    """An error that does not stop the run (inside an except block): the line, the short traceback on
    stderr as before, and the full traceback in the journal."""
    _echo(line)
    traceback.print_exc(limit=3)
    LOGGER.error(line.strip("\n"), exc_info=True)


@contextlib.contextmanager
def echo_to(echo: Callable[[str], None]) -> Iterator[None]:
    """Send the lines somewhere else than the terminal while the block runs (the terminal app)."""
    global _echo
    previous, _echo = _echo, echo
    try:
        yield
    finally:
        _echo = previous


def log_path(day: date | None = None) -> Path:
    return config.LOG_DIR / f"{(day or date.today()).isoformat()}.log"


def open_log(day: date | None = None) -> Path:
    """Append the lines of this process to config.LOG_DIR/<date>.log (once per process and file)."""
    path = log_path(day)
    for handler in LOGGER.handlers:
        if isinstance(handler, logging.FileHandler) and Path(handler.baseFilename) == path.resolve():
            return path
    path.parent.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(path, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%H:%M:%S"))
    LOGGER.addHandler(handler)
    return path


def close_log() -> None:
    """Stop writing the journal (tests, or the end of a run in the app)."""
    for handler in list(LOGGER.handlers):
        LOGGER.removeHandler(handler)
        handler.close()
