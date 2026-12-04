"""The catalog (config.CATALOG_PATH, Markdown: CV and letter) and the Typst templates: personal data, read
only at run time and only while MATCH_CHAIN holds local models only.

Format of the catalog (see examples/catalog_example.md of the package, copied by job-watch init to
data/personal/catalog.md of the job-watch folder):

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

    ## Lettre
    ### soc-job
    - lettre: Depuis 2025, je trie les alertes d'un SIEM dans une banque.
    - mots-clés: SOC, SIEM, alertes

Ids: lowercase letters, digits, "-" or "_", unique in the catalog. "ligne" is the exact Typst line of
the project in the CV (a list item, "- ..."); "élément" the exact text of the skill in its category.
"toujours: oui" (optional, skills only): the skill is on every CV, whatever the model chooses, and is
never taken out to fit one page.
"lettre" (optional under a project; required in the section "## Lettre", for what is not a project:
a job, a degree...): one sentence of the cover letter, plain text, inserted exactly as written (the
local model only chooses and ranks the entries). English keys (line, keywords, category, item,
always: yes, letter) and section names (Projects, Skills, Letter) are accepted too.
"""
from pathlib import Path
import re

from pydantic import BaseModel

from job_watch import config, paths
from job_watch.application.letter_lang import letter_language, letter_template_path
from job_watch.llm import local_models
from job_watch.text import fold

_ID = re.compile(r"[a-z0-9][a-z0-9_-]*")
_KEYS = {"ligne": "line", "line": "line", "mots-cles": "keywords", "keywords": "keywords", "categorie": "category",
         "category": "category", "element": "item", "item": "item", "toujours": "always", "always": "always",
         "lettre": "letter", "letter": "letter"}
_YES, _NO = ("oui", "yes", "true"), ("non", "no", "false", "")


class Project(BaseModel):
    id: str
    line: str               # exact Typst line, inserted as it is
    keywords: list[str]
    letter: str = ""        # one sentence of the cover letter, plain text, inserted as it is


class LetterEntry(BaseModel):
    """What the cover letter can say: a project with a "lettre" sentence, or an entry of "## Lettre"."""
    id: str
    letter: str             # one sentence, plain text, inserted as it is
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
    letters: list[LetterEntry] = []     # the entries of "## Lettre"

    def letter_entries(self) -> list[LetterEntry]:
        """Every sentence the letter can use: projects with "lettre" first, then the "## Lettre" entries."""
        return [*(LetterEntry(id=p.id, letter=p.letter, keywords=p.keywords) for p in self.projects if p.letter),
                *self.letters]

    def project(self, item_id: str) -> Project | None:
        return next((p for p in self.projects if p.id == item_id), None)

    def skill(self, item_id: str) -> Skill | None:
        return next((s for s in self.skills if s.id == item_id), None)

    def categories(self) -> list[str]:
        """Categories in their order in the catalog."""
        return list(dict.fromkeys(s.category for s in self.skills))


class CatalogError(ValueError):
    """The catalog does not follow its format; the message names the entry."""


def parse_catalog(text: str) -> Catalog:
    section, entries, current = None, {"projects": [], "skills": [], "letters": []}, None
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.rstrip()
        if line.startswith("## "):
            name = fold(line[3:]).strip()
            section = "projects" if name.startswith(("projet", "project")) else \
                "skills" if name.startswith(("competence", "skill")) else \
                "letters" if name.startswith(("lettre", "letter")) else None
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
        if field and current is not None and fold(field.group(1)).strip() in _KEYS:
            current[_KEYS[fold(field.group(1)).strip()]] = field.group(2).strip()
    projects, skills, letters, seen = [], [], [], set()
    for kind, required in (("projects", ("line",)), ("skills", ("category", "item")), ("letters", ("letter",))):
        for entry in entries[kind]:
            if entry["id"] in seen:
                raise CatalogError(f"line {entry['line_number']}: id {entry['id']!r} used twice")
            seen.add(entry["id"])
            missing = [key for key in required if not entry.get(key)]
            if missing:
                raise CatalogError(f"{entry['id']} (line {entry['line_number']}): missing {', '.join(missing)}")
            keywords = [k.strip() for k in entry.get("keywords", "").split(",") if k.strip()]
            if kind != "skills" and "always" in entry:
                raise CatalogError(f"{entry['id']}: 'toujours' is for skills only")
            if kind == "skills" and "letter" in entry:
                raise CatalogError(f"{entry['id']}: 'lettre' is for projects and the '## Lettre' section only")
            if kind == "letters":
                letters.append(LetterEntry(id=entry["id"], letter=entry["letter"], keywords=keywords))
            elif kind == "projects":
                if not entry["line"].startswith("- "):
                    raise CatalogError(f"{entry['id']}: the line must be a Typst list item starting with '- '")
                projects.append(Project(id=entry["id"], line=entry["line"], keywords=keywords,
                                        letter=entry.get("letter", "")))
            else:
                always = fold(entry.get("always", "")).strip()
                if always not in _YES + _NO:
                    raise CatalogError(f"{entry['id']}: 'toujours' is 'oui' or 'non', not {entry['always']!r}")
                skills.append(Skill(id=entry["id"], category=entry["category"], item=entry["item"], keywords=keywords,
                                    always=always in _YES))
    if not projects:
        raise CatalogError("no project: a section '## Projets' with '### id' entries is needed")
    return Catalog(projects=projects, skills=skills, letters=letters)


def _read(path: Path, what: str) -> str:
    local_models(config.MATCH_CHAIN)            # stops here if the chain holds a cloud model
    if not path.is_file():
        raise SystemExit(f"Missing {what}: {paths.shown(path)}. Run `job-watch init` to get an example to fill in "
                         f"(it never overwrites a file).")
    return path.read_text(encoding="utf-8")


def read_catalog() -> Catalog:
    try:
        if not config.CATALOG_PATH.is_file() and config.OLD_CATALOG_PATH.is_file():
            raise SystemExit(f"The catalog is now {config.CATALOG_PATH.name} (CV and letter): rename "
                             f"{config.OLD_CATALOG_PATH} to {config.CATALOG_PATH.name}")
        return parse_catalog(_read(config.CATALOG_PATH, "catalog"))
    except CatalogError as error:
        raise SystemExit(f"Catalog {config.CATALOG_PATH}: {error}") from None


def read_template(path: Path) -> str:
    return _read(path, "Typst template")


def read_cv_template() -> str:
    return read_template(config.CV_TEMPLATE_PATH)


def read_letter_template() -> str:
    """The template of the letter in config.LETTER_LANGUAGE (an unsupported language stops the program)."""
    return read_template(letter_template_path(letter_language()))
