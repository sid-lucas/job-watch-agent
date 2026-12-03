"""The files edited by hand, from the command palette: opened in the user's editor, the app suspended
meanwhile. The app never reads them: it only hands their path over."""
import os
import shlex
import shutil
import subprocess
from pathlib import Path

from textual.app import App, SuspendNotSupported

from job_watch import config

# The editor when neither $VISUAL nor $EDITOR is set: the first found on the PATH
DEFAULT_EDITORS = ("nano", "vi")


def edit_file(app: App, path: Path, help_text: str) -> None:
    """Open a file in $VISUAL or $EDITOR (neither set: nano, else vi, found on the PATH), the app
    suspended meanwhile (the terminal is the editor's).
    The app never reads the file: it only hands its path over. Not during a long task (it may read
    the file)."""
    shown = path.relative_to(config.BASE_DIR) if path.is_relative_to(config.BASE_DIR) else path
    if app.task:
        app.notify("Wait for the task running to end before editing a file.", severity="warning", timeout=5)
        return
    if not path.exists():
        app.notify(f"Missing file: {shown}. {help_text}.", severity="warning", timeout=8)
        return
    editor = (os.environ.get("VISUAL") or os.environ.get("EDITOR")
              or next((name for name in DEFAULT_EDITORS if shutil.which(name)), ""))
    if not editor:
        app.notify(f"No editor found: install nano, or export EDITOR=vim (code --wait...), then restart the "
                   f"app. File: {shown}", severity="warning", timeout=10)
        return
    try:
        with app.suspend():
            done = subprocess.run([*shlex.split(editor), str(path)], check=False)
    except SuspendNotSupported:
        app.notify(f"This terminal cannot hand over to an editor: open {shown} yourself.", severity="warning",
                   timeout=8)
        return
    except OSError as error:
        app.notify(f"The editor {editor!r} could not start ({error.strerror or error}).", severity="error",
                   timeout=8)
        return
    if done.returncode:
        app.notify(f"The editor ended with code {done.returncode}: {shown}", severity="warning", timeout=6)
    elif path == config.USER_CONFIG_PATH:
        app.notify("Settings saved? Restart the app to use them.", timeout=6)
    else:
        app.notify(f"Done: {shown}. Used from the next run.", timeout=4)
