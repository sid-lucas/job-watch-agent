"""The CV catalog (config.CV_CATALOG_PATH, Markdown) and the Typst templates: personal data, read
only at run time and only while MATCH_CHAIN holds local models only.

Format of the catalog (see tests/fixtures/cv_catalog_example.md):

    ## Projets
    ### detection-lab
    - ligne: - *Laboratoire de détection* (projet personnel) : Wazuh et Suricata sur Docker
    - mots-clés: SIEM, Wazuh, Docker

    ## Compétences
    ### python
    - catégorie: Langages
    - élément: Python
    - mots-clés: Python, scripts
    - toujours: oui

Ids: lowercase letters, digits, "-" or "_", unique in the catalog. "ligne" is the exact Typst line of
the project in the CV (a list item, "- ..."); "élément" the exact text of the skill in its category.
"toujours: oui" (optional, skills only): the skill is on every CV, whatever the model chooses, and is
never taken out to fit one page. English keys (line, keywords, category, item, always: yes) and
section names (Projects, Skills) are accepted too.
"""
from pathlib import Path
import re
import unicodedata

from pydantic import BaseModel

from job_watch import config
from job_watch.application.letter_lang import letter_language, letter_template_path
from job_watch.llm import local_models

_ID = re.compile(r"[a-z0-9][a-z0-9_-]*")
_KEYS = {"ligne": "line", "line": "line", "mots-cles": "keywords", "keywords": "keywords", "categorie": "category",
         "category": "category", "element": "item", "item": "item", "toujours": "always", "always": "always"}
_YES, _NO = ("oui", "yes", "true"), ("non", "no", "false", "")


class Project(BaseModel):
    id: str
    line: str               # exact Typst line, inserted as it is
    keywords: list[str]


class Skill(BaseModel):
    id: str
    category: str
    item: str               # exact text, inserted as it is
    keywords: list[str]
    always: bool = False    # on every CV, never taken out


class Catalog(BaseModel):
    projects: list[Project]
    skills: list[Skill]

    def project(self, item_id: str) -> Project | None:
        return next((p for p in self.projects if p.id == item_id), None)

    def skill(self, item_id: str) -> Skill | None:
        return next((s for s in self.skills if s.id == item_id), None)

    def categories(self) -> list[str]:
        """Categories in their order in the catalog."""
        return list(dict.fromkeys(s.category for s in self.skills))


class CatalogError(ValueError):
    """The catalog does not follow its format; the message names the entry."""


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold().strip()


def parse_catalog(text: str) -> Catalog:
    section, entries, current = None, {"projects": [], "skills": []}, None
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.rstrip()
        if line.startswith("## "):
            name = _fold(line[3:])
            section = "projects" if name.startswith(("projet", "project")) else \
                "skills" if name.startswith(("competence", "skill")) else None
            current = None
            continue
        if line.startswith("### ") and section:
            item_id = line[4:].strip()
            if not _ID.fullmatch(item_id):
                raise CatalogError(f"line {number}: id {item_id!r}: lowercase letters, digits, - or _ only")
            current = {"id": item_id, "line_number": number}
            entries[section].append(current)
            continue
        field = re.match(r"^-\s*([^:]+?)\s*:\s?(.*)$", line)
        if field and current is not None and _fold(field.group(1)) in _KEYS:
            current[_KEYS[_fold(field.group(1))]] = field.group(2).strip()
    projects, skills, seen = [], [], set()
    for kind, required in (("projects", ("line",)), ("skills", ("category", "item"))):
        for entry in entries[kind]:
            if entry["id"] in seen:
                raise CatalogError(f"line {entry['line_number']}: id {entry['id']!r} used twice")
            seen.add(entry["id"])
            missing = [key for key in required if not entry.get(key)]
            if missing:
                raise CatalogError(f"{entry['id']} (line {entry['line_number']}): missing {', '.join(missing)}")
            keywords = [k.strip() for k in entry.get("keywords", "").split(",") if k.strip()]
            if kind == "projects" and "always" in entry:
                raise CatalogError(f"{entry['id']}: 'toujours' is for skills only")
            if kind == "projects":
                if not entry["line"].startswith("- "):
                    raise CatalogError(f"{entry['id']}: the line must be a Typst list item starting with '- '")
                projects.append(Project(id=entry["id"], line=entry["line"], keywords=keywords))
            else:
                always = _fold(entry.get("always", ""))
                if always not in _YES + _NO:
                    raise CatalogError(f"{entry['id']}: 'toujours' is 'oui' or 'non', not {entry['always']!r}")
                skills.append(Skill(id=entry["id"], category=entry["category"], item=entry["item"], keywords=keywords,
                                    always=always in _YES))
    if not projects:
        raise CatalogError("no project: a section '## Projets' with '### id' entries is needed")
    return Catalog(projects=projects, skills=skills)


def _read(path: Path, what: str) -> str:
    local_models(config.MATCH_CHAIN)            # stops here if the chain holds a cloud model
    if not path.is_file():
        raise SystemExit(f"Missing {what}: {path}")
    return path.read_text(encoding="utf-8")


def read_catalog() -> Catalog:
    try:
        return parse_catalog(_read(config.CV_CATALOG_PATH, "CV catalog (see tests/fixtures/cv_catalog_example.md)"))
    except CatalogError as error:
        raise SystemExit(f"CV catalog {config.CV_CATALOG_PATH}: {error}") from None


def read_template(path: Path) -> str:
    return _read(path, "Typst template")


def read_cv_template() -> str:
    return read_template(config.CV_TEMPLATE_PATH)


def read_letter_template() -> str:
    """The template of the letter in config.LETTER_LANGUAGE (an unsupported language stops the program)."""
    return read_template(letter_template_path(letter_language()))
