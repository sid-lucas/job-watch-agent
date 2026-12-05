"""Shared by the documents of step 3 (CV, letter): the tags of a Typst template, text made safe for
Typst, compiling with the Typst CLI, counting pages, the output folder of an offer and the files a
template needs. No model call here; personal files are read by catalog.py only.
"""
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path
import re
import shutil
import subprocess
import unicodedata

from pydantic import BaseModel

from job_watch import config, stopping


class DocumentError(Exception):
    """A document cannot be produced (template, Typst, page count, folder): the message says why."""


# ---------- tags of a template ----------

def fill_tags(template: str, values: dict[str, str], kind: str) -> str:
    """The template with each {{TAG}} replaced by its value, line by line; tags in comment lines
    ("//") are left as they are. A tag of `values` missing from the template, or a tag left that is
    not one of them: DocumentError naming it."""
    lines, found = [], set()
    for line in template.splitlines():
        if line.lstrip().startswith("//"):
            lines.append(line)
            continue
        for tag, value in values.items():
            if "{{" + tag + "}}" in line:
                found.add(tag)
                line = line.replace("{{" + tag + "}}", value)
        left = re.findall(r"\{\{([A-Z_]+)\}\}", line)
        if left:
            raise DocumentError(f"tag {{{{{left[0]}}}}} of the template is not a {kind} tag ({', '.join(values)})")
        lines.append(line)
    missing = [tag for tag in values if tag not in found]
    if missing:
        raise DocumentError(f"tag(s) missing in the template: {', '.join('{{' + t + '}}' for t in missing)}")
    return "\n".join(lines) + "\n"


# Characters with a meaning in Typst markup (code, math, emphasis, labels, references, comments, lists,
# headings, non-breaking space, raw text): each one is escaped with a backslash and shown as it is.
_TYPST_SPECIAL = re.compile(r"([\\#$*_`<>@\[\]~/=+\-])")


def typst_text(text: str) -> str:
    """Plain text (from the web or the model) made safe to insert into Typst markup: it can neither run
    code (#...) nor change the layout. Whitespace is folded to single spaces (one kept at each end
    when there was some); a leading "1." is not turned into a numbered list."""
    folded = _TYPST_SPECIAL.sub(r"\\\1", " ".join(text.split()))
    folded = re.sub(r"^(\d+)\.", r"\1\\.", folded)
    if not folded:
        return ""
    return (" " if text[:1].isspace() else "") + folded + (" " if text[-1:].isspace() else "")


def typst_lines(lines: list[str]) -> str:
    """Lines of plain text, each made safe, joined by Typst line breaks."""
    return " \\\n".join(typst_text(line) for line in lines if line.strip())


# ---------- compiling, counting pages ----------

Compiler = Callable[[Path, Path], None]


def typst_compile(typ: Path, pdf: Path, font_dir: Path) -> None:
    """Compile with the Typst CLI (config.TYPST_BIN); fonts of `font_dir` (the templates folder) are found too."""
    binary = shutil.which(config.TYPST_BIN)
    if binary is None:
        raise DocumentError(f"Typst not found ({config.TYPST_BIN}): install the CLI, e.g. 'snap install typst'")
    try:
        done = subprocess.run([binary, "compile", "--font-path", str(font_dir), str(typ), str(pdf)],
                              capture_output=True, text=True, timeout=config.TYPST_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise DocumentError(f"Typst did not finish within {config.TYPST_TIMEOUT}s") from None
    if done.returncode != 0 or not pdf.is_file():
        detail = (done.stderr or done.stdout).strip()[:300] or "no message"
        raise DocumentError(f"Typst failed: {detail} (a snap install reads only non-hidden folders of the home directory)")


def page_count(pdf: Path) -> int:
    """Pages of a PDF: the largest /Count of its page tree."""
    counts = [int(n) for n in re.findall(rb"/Count\s+(\d+)", pdf.read_bytes())]
    if not counts:
        raise DocumentError(f"cannot read the number of pages of {pdf.name}")
    return max(counts)


# ---------- output folder ----------

def slug(text: str, size: int) -> str:
    """Folder-safe name: what is between parentheses left out ("(80-100%)"), cut between two words."""
    text = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", text)
    folded = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    name = re.sub(r"[^a-z0-9]+", "-", folded).strip("-")
    if len(name) > size:
        name = name[:size + 1].rsplit("-", 1)[0] if "-" in name[:size + 1] else name[:size]
    return name.strip("-") or "x"


def folder_name(offer: dict) -> str:
    """<company>_<title>_<id>: the id of the offer (its rowid in offers.db) keeps apart two offers of a
    company whose titles differ only by what slug() leaves out ("Engineer (80%)", "Engineer (100%)")."""
    name = f"{slug(offer['company'], 30)}_{slug(offer['title'], 50)}"
    return f"{name}_{offer['id']}" if offer.get("id") is not None else name


def output_folder(offer: dict, today: date | None = None) -> Path:
    """data/personal/applications/<date>_<company>_<title>_<id>/, checked to be inside APPLICATIONS_DIR.
    The CV and the letter of an offer written the same day share it."""
    name = f"{(today or date.today()).isoformat()}_{folder_name(offer)}"
    folder = (config.APPLICATIONS_DIR / name).resolve()
    if config.APPLICATIONS_DIR.resolve() not in folder.parents:
        raise DocumentError(f"output folder outside {config.APPLICATIONS_DIR}: {folder}")
    return folder


PARTIAL = "partial_"         # a document being written: never read as a dated folder (generated_for)


@contextmanager
def staged(folder: Path) -> Iterator[Path]:
    """A working copy of an output folder (its files, when it exists), next to it, to write one document
    in: it takes the place of the folder at the end. Stopped now (by the user or Ctrl+C) or failed before
    the end, the copy is removed and the folder stays as it was: never a document half written. Not hidden
    (".name"): a snap install of Typst reads only non-hidden folders."""
    work, old = folder.with_name(PARTIAL + folder.name), folder.with_name(PARTIAL + "old_" + folder.name)
    shutil.rmtree(work, ignore_errors=True)          # left by a run killed in the middle
    if folder.is_dir():
        shutil.copytree(folder, work)
    else:
        work.mkdir(parents=True)
    try:
        yield work
        stopping.check()                    # Typst stopped by Ctrl+C reads as a failure: drop it all the same
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise
    shutil.rmtree(old, ignore_errors=True)
    if folder.exists():
        folder.rename(old)
    work.rename(folder)
    shutil.rmtree(old, ignore_errors=True)


class Generated(BaseModel):
    """What step 3 already wrote for an offer: whether its CV and its letter exist (their PDF), and the
    folder; the files are never read here (for the terminal app)."""
    folder: str = ""
    cv: bool = False
    letter: bool = False

    @property
    def short(self) -> str:
        """The folder relative to data/personal/ ("applications/2026-12-01_proton_ml-engineer_264")."""
        if not self.folder:
            return ""
        try:
            return str(Path(self.folder).relative_to(config.PERSONAL_DIR))
        except ValueError:
            return self.folder


_DATED = re.compile(r"^\d{4}-\d{2}-\d{2}_")


def generated_for(offers: list[dict]) -> list[Generated]:
    """For each offer, its most recent folder of data/personal/applications/ (<date>_<company>_<title>_<id>,
    the name output_folder gives; else a folder written before the id was in the name,
    <date>_<company>_<title>) that holds its CV (CV.pdf) or its letter (any other PDF of the folder;
    the templates folder never brings PDF files); Generated() when none."""
    if not config.APPLICATIONS_DIR.is_dir():
        return [Generated() for _ in offers]
    by_name: dict[str, list[Path]] = {}
    for folder in config.APPLICATIONS_DIR.iterdir():
        if folder.is_dir() and _DATED.match(folder.name):
            by_name.setdefault(folder.name[11:], []).append(folder)
    cv_name = config.CV_TEMPLATE_PATH.with_suffix(".pdf").name
    found = []
    for offer in offers:
        names = [folder_name(offer), f"{slug(offer['company'], 30)}_{slug(offer['title'], 50)}"]   # by id first
        result = Generated()
        for name in dict.fromkeys(names):
            for folder in sorted(by_name.get(name, []), key=lambda f: f.name, reverse=True):
                pdfs = {path.name for path in folder.glob("*.pdf")}
                if pdfs:
                    result = Generated(folder=str(folder), cv=cv_name in pdfs, letter=bool(pdfs - {cv_name}))
                    break
            if result.folder:
                break
        found.append(result)
    return found


_PATH_LITERAL = re.compile(r'"([^"\n]+\.[A-Za-z0-9]{1,5})"')
# Never copied: PDF files (former outputs), the empty files that keep the folders in the repository
_NEVER_COPIED = (".pdf",)
_KEEP_FILES = (".gitkeep", ".keep")


def referenced_files(template: Path) -> list[Path]:
    """Files of the templates folder that a template references in its code (image("photo.jpg"),
    #import "x.typ", read(...)), and those its imported .typ files reference, in that folder only."""
    base, found, todo = template.parent.resolve(), [], [template]
    while todo:
        source = todo.pop()
        code = "\n".join(line for line in source.read_text(encoding="utf-8").splitlines()
                         if not line.lstrip().startswith("//"))
        for name in _PATH_LITERAL.findall(code):
            path = (source.parent / name.lstrip("/")).resolve()
            if (base not in path.parents or not path.is_file() or path in found or path == template.resolve()
                    or path.suffix.lower() in _NEVER_COPIED or path.name in _KEEP_FILES):
                continue
            found.append(path)
            if path.suffix == ".typ":
                todo.append(path)
    return found


def copy_assets(folder: Path, template: Path) -> list[str]:
    """Copy the files the template needs to compile (and nothing else), keeping their relative path."""
    base, copied = template.parent.resolve(), []
    for path in referenced_files(template):
        target = folder / path.relative_to(base)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
        copied.append(path.relative_to(base).as_posix())
    return copied


# ---------- notes.md, shared by the documents of an offer ----------

NOTES_FILE = "notes.md"


def update_notes(folder: Path, section: str) -> None:
    """Write one section of notes.md (it starts with "# <Kind>:"), keeping the sections of the other
    documents: running the CV again leaves the notes of the letter, and the other way round."""
    path, kind = folder / NOTES_FILE, section.split(":", 1)[0]
    parts = re.split(r"(?m)^(?=# )", path.read_text(encoding="utf-8")) if path.is_file() else []
    kept = [part.rstrip("\n") for part in parts if part.strip() and part.split(":", 1)[0] != kind]
    path.write_text("\n\n".join([*kept, section.rstrip("\n")]) + "\n", encoding="utf-8")
