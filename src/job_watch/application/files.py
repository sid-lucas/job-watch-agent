"""The files the user edits by hand (settings, profile, catalog, templates), for the command palette
of the terminal app: their paths only. The app never reads them: it hands a path to the user's
editor ($VISUAL or $EDITOR), which runs in the terminal while the app is suspended."""
from pathlib import Path

from pydantic import BaseModel

from job_watch import config
from job_watch.application.letter_lang import LANGUAGES, letter_template_path


class EditableFile(BaseModel):
    name: str                   # in the palette: "Edit profile"
    path: Path
    help: str                   # what it holds, and how to start it when it is missing


def editable_files() -> list[EditableFile]:
    template = (letter_template_path(LANGUAGES[config.LETTER_LANGUAGE]) if config.LETTER_LANGUAGE in LANGUAGES
                else config.TEMPLATES_DIR / "LETTER.typ")
    if len(config.CONFIG_FILES) == 1:          # the former single file, user_config.toml
        settings = [EditableFile(name="Edit settings", path=config.CONFIG_FILES[0],
                                 help="Personal settings (former single file). Split it: job-watch init")]
    else:
        settings = [EditableFile(name="Edit settings", path=config.CONFIG_FILES[0],
                                 help="Settings: score, local model, labels, letter. Start: job-watch init"),
                    EditableFile(name="Edit criteria", path=config.CONFIG_FILES[1],
                                 help="What you look for: criteria, RSS feeds, companies. Start: job-watch init")]
    return [
        *settings,
        EditableFile(name="Edit profile", path=config.PROFILE_PATH,
                     help="Your profile, compared with the ads (local models only)"),
        EditableFile(name="Edit catalog", path=config.CATALOG_PATH,
                     help="Projects, skills and letter sentences, for the CV and the letter"),
        EditableFile(name="Edit CV template", path=config.CV_TEMPLATE_PATH, help="The Typst template of the CV"),
        EditableFile(name="Edit letter template", path=template, help="The Typst template of the letter"),
    ]
