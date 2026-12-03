"""Step 3, brick 1: the CV from the fictitious catalog and template (no LLM, no Typst: fakes)."""
import json
from datetime import date
from pathlib import Path

import pytest

from job_watch import config, llm
from job_watch.application import catalog as catalog_module, cv, document
from job_watch.text import fold
from job_watch.application.catalog import CatalogError, parse_catalog, read_catalog, read_template
from job_watch.matching.compare import Matched

CATALOG = read_catalog()                                    # the fictitious one (conftest)
TEMPLATE = read_template(config.CV_TEMPLATE_PATH)
OFFER = {"id": 7, "company": "Banque Fictive", "title": "SOC Analyst (80-100%)"}
RESULTS = [Matched(label="SIEM", kind="must", category="tool", verdict="covered"),
           Matched(label="Python", kind="must", category="skill", verdict="partial")]


def choice(projects, skills):
    return {"projects": projects, "skills": [{"category": c, "ids": ids} for c, ids in skills]}


def fake_choice(monkeypatch, raw):
    calls = []
    def local(messages, max_tokens, timeout, think=False, schema=None, chain=None):
        calls.append({"messages": messages, "think": think, "chain": chain})
        return json.dumps(raw), "ollama:fake"
    monkeypatch.setattr(cv, "local_call", local)
    return calls


class FakeTypst:
    """Writes a fake PDF whose number of pages grows with the items of the file: one per project
    line, one per skill of a skill line ("- *Category :* a, b")."""

    def __init__(self, items_per_page):
        self.items_per_page, self.calls = items_per_page, []

    def __call__(self, typ, pdf):
        lines = [line for line in typ.read_text(encoding="utf-8").splitlines() if line.startswith("- ")]
        items = sum(line.count(", ") + 1 if " :* " in line else 1 for line in lines)
        pages = 1 + max(0, items - 1) // self.items_per_page
        self.calls.append(items)
        pdf.write_bytes(b"%PDF-1.7\n<< /Type /Pages /Count " + str(pages).encode() + b" >>\n")


# ---------- catalog ----------

def test_the_catalog_example_follows_the_format():
    assert [p.id for p in CATALOG.projects] == ["detection-lab", "log-tool", "ctf-team", "bachelor-thesis"]
    assert CATALOG.categories() == ["Langages", "Sécurité", "Outils"]
    assert CATALOG.project("log-tool").line.startswith("- *Outil d'analyse de logs* (projet personnel) : ")
    assert CATALOG.skill("burp").item == "Burp Suite" and "SIEM" in CATALOG.skill("splunk").keywords


@pytest.mark.parametrize("text, message", [
    ("## Projets\n### Bad Id\n- ligne: - x", "lowercase letters"),
    ("## Projets\n### a\n- ligne: - x\n### a\n- ligne: - y", "used twice"),
    ("## Projets\n### a\n- mots-clés: x", "missing line"),
    ("## Projets\n### a\n- ligne: *x*", "list item"),
    ("## Projets\n### a\n- ligne: - x\n## Compétences\n### s\n- élément: Python", "missing category"),
    ("## Compétences\n### s\n- catégorie: A\n- élément: B", "no project"),
])
def test_a_catalog_outside_the_format_names_the_entry(text, message):
    with pytest.raises(CatalogError, match=message):
        parse_catalog(text)


def test_english_keys_are_accepted():
    found = parse_catalog("## Projects\n### a\n- line: - *A* (x) : y\n- keywords: k1, k2\n"
                          "## Skills\n### s\n- category: Tools\n- item: Git")
    assert found.projects[0].keywords == ["k1", "k2"] and found.skills[0].item == "Git"


# ---------- choice checked by the code ----------

def test_unknown_ids_are_ignored_with_the_reason():
    selection = cv.check_choice(choice(["log-tool", "nope", "python", "log-tool", "detection-lab"],
                                       [("Langages", ["python", "ghost", "ctf-team"]), ("Langages", ["splunk"])]),
                                CATALOG)
    assert [p.id for p in selection.projects] == ["log-tool", "detection-lab"]
    assert [s.id for s in selection.skills] == ["python", "splunk"]       # a refused id stays usable
    assert selection.ignored == ["nope: not a project of the catalog", "python: a skill, not a project",
                                 "log-tool: chosen twice", "ghost: not a skill of the catalog",
                                 "ctf-team: a project, not a skill",
                                 "splunk: given under 'Langages', kept in 'Sécurité'"]


def test_at_most_cv_max_projects(monkeypatch):
    monkeypatch.setattr(config, "CV_MAX_PROJECTS", 2)
    selection = cv.check_choice(choice(["log-tool", "detection-lab", "ctf-team"], []), CATALOG)
    assert len(selection.projects) == 2 and selection.ignored == ["ctf-team: over CV_MAX_PROJECTS (2)"]


def test_an_answer_outside_the_schema_chooses_nothing():
    selection = cv.check_choice({"projects": "all"}, CATALOG)
    assert selection.projects == [] and selection.ignored == ["answer outside the schema: nothing chosen"]


# ---------- the Typst file ----------

def test_the_exact_text_of_the_catalog_is_inserted_at_the_tags_not_in_comments():
    selection = cv.check_choice(choice(["ctf-team", "log-tool"], [("Outils", ["docker"]), ("Langages", ["bash", "python"])]),
                                CATALOG)
    text = cv.render(TEMPLATE, selection, CATALOG)
    assert (f"== Projets\n{CATALOG.project('ctf-team').line}\n{CATALOG.project('log-tool').line}\n\n"
            "== Compétences techniques\n- *Langages :* Bash, Python\n- *Outils :* Docker\n") in text
    assert "// {{PROJECTS}} : éléments de liste" in text                   # the comment is left as it is
    assert text.count("{{") == 2                                             # only the two in comments


def test_a_template_without_its_tags_or_with_another_tag_is_refused():
    selection = cv.check_choice(choice(["log-tool", "ctf-team"], []), CATALOG)
    with pytest.raises(cv.CvError, match="missing in the template"):
        cv.render("= CV\n{{PROJECTS}}\n", selection, CATALOG)
    with pytest.raises(cv.CvError, match=r"\{\{DATE\}\} of the template is not a CV tag"):
        cv.render("{{PROJECTS}}\n{{TECH_SKILLS}}\n{{DATE}}\n", selection, CATALOG)


def test_page_count_reads_the_page_tree(tmp_path):
    pdf = tmp_path / "x.pdf"
    pdf.write_bytes(b"<< /Type /Pages /Count 1 /Kids [3 0 R] >> << /Type /Pages /Count 3 >>")
    assert cv.page_count(pdf) == 3


# ---------- one page ----------

def test_items_ranked_last_are_taken_out_until_one_page(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "APPLICATIONS_DIR", tmp_path / "applications")
    fake_choice(monkeypatch, choice(["detection-lab", "log-tool", "ctf-team", "bachelor-thesis"],
                                    [("Sécurité", ["splunk", "wazuh"]), ("Langages", ["python", "bash"])]))
    typst = FakeTypst(items_per_page=9)          # 4 projects + 4 skills + git (toujours) + docker = 10 items
    result = cv.make_cv(OFFER, RESULTS, CATALOG, TEMPLATE, compile_pdf=typst, today=date(2026, 12, 1))
    assert result.failure == "" and result.pages == 1
    assert result.removed == ["project bachelor-thesis (2 pages)"]
    assert [p.id for p in result.selection.projects] == ["detection-lab", "log-tool", "ctf-team"]
    folder = tmp_path / "applications" / "2026-12-01_banque-fictive_soc-analyst_7"
    assert result.folder == folder and sorted(p.name for p in folder.iterdir()) == ["CV.pdf", "CV.typ", "notes.md"]
    notes = (folder / "notes.md").read_text(encoding="utf-8")
    assert "1. detection-lab" in notes and "- project bachelor-thesis (2 pages)" in notes


def test_then_skills_but_never_toujours_nor_under_the_category_minimum(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "APPLICATIONS_DIR", tmp_path / "applications")
    fake_choice(monkeypatch, choice(["detection-lab", "log-tool"], [("Sécurité", ["splunk", "wazuh", "burp"]),
                                                                    ("Langages", ["python", "bash"]),
                                                                    ("Outils", ["docker", "elastic"])]))
    # 2 projects + 3 + 2 + 3 skills (git added, toujours) = 10 items
    result = cv.make_cv(OFFER, RESULTS, CATALOG, TEMPLATE, compile_pdf=FakeTypst(items_per_page=8))
    assert result.failure == "" and result.removed == ["skill elastic (2 pages)", "skill burp (2 pages)"]
    kept = {s.id for s in result.selection.skills}
    assert "git" in kept and {"python", "bash", "splunk", "wazuh", "docker"} <= kept
    result = cv.make_cv(OFFER, RESULTS, CATALOG, TEMPLATE, compile_pdf=FakeTypst(items_per_page=1))
    assert result.failure.startswith("still 8 pages with 2 projects and no skill that can be taken out")


def test_toujours_skills_are_added_and_thin_categories_completed_or_left_out(monkeypatch):
    offer = {"company": "Bank", "title": "Analyste SOC"}
    results = [Matched(label="Linux", kind="must", category="skill", verdict="covered")]
    selection = cv.check_choice(choice(["log-tool", "ctf-team"], [("Langages", ["java"]), ("Sécurité", ["burp"])]),
                                CATALOG)
    done = cv.complete_skills(selection, CATALOG, offer, results)
    by_category = {c: [s.id for s in done.skills if s.category == c] for c in CATALOG.categories()}
    # bash matches "Linux"; splunk matches "SOC"; git is toujours and docker completes Outils
    assert by_category == {"Langages": ["java", "bash"], "Sécurité": ["burp", "splunk"], "Outils": ["git", "docker"]}
    assert done.changes == ["git: added in 'Outils' (toujours)",
                            "bash: added in 'Langages' to reach 2 skills (matches: Linux)",
                            "splunk: added in 'Sécurité' to reach 2 skills (matches: SOC)",
                            "docker: added in 'Outils' to reach 2 skills (matches: -)"]


def test_a_category_without_enough_skills_in_the_catalog_is_left_out(monkeypatch):
    small = parse_catalog("## Projets\n### a\n- ligne: - *A* : x\n## Compétences\n### rust\n- catégorie: Systèmes\n"
                          "- élément: Rust\n### git\n- catégorie: Outils\n- élément: Git\n- toujours: oui\n")
    selection = cv.check_choice(choice(["a"], [("Systèmes", ["rust"])]), small)
    done = cv.complete_skills(selection, small, OFFER, RESULTS)
    assert [s.id for s in done.skills] == ["git"]
    assert done.changes == ["git: added in 'Outils' (toujours)",
                            "'Systèmes': left out, 1 skill(s) in the catalog, at least 2 needed",
                            "'Outils': 1 skill(s) only, kept for its 'toujours' skills"]


def test_toujours_in_the_catalog():
    assert CATALOG.skill("git").always and not CATALOG.skill("python").always
    with pytest.raises(CatalogError, match="'oui' or 'non'"):
        parse_catalog("## Projets\n### a\n- ligne: - x\n## Compétences\n### s\n- catégorie: A\n- élément: B\n"
                      "- toujours: peut-être")
    with pytest.raises(CatalogError, match="skills only"):
        parse_catalog("## Projets\n### a\n- ligne: - x\n- toujours: oui")
    assert parse_catalog("## Projects\n### a\n- line: - x\n## Skills\n### s\n- category: A\n- item: B\n"
                         "- always: yes").skills[0].always


def test_fewer_valid_projects_than_the_minimum_are_completed_by_the_keyword_hint(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "APPLICATIONS_DIR", tmp_path / "applications")
    fake_choice(monkeypatch, choice(["log-tool", "ghost"], []))
    result = cv.make_cv(OFFER, RESULTS, CATALOG, TEMPLATE, compile_pdf=FakeTypst(10), today=date(2026, 12, 1))
    assert result.failure == "" and [p.id for p in result.selection.projects] == ["log-tool", "detection-lab"]
    assert "ghost: not a project of the catalog" in result.selection.ignored
    added = "project detection-lab: added by the code to reach 2 projects (matches: SIEM, SOC)"
    assert added in result.selection.changes
    assert f"## Completed by the code\n- {added}" in (result.folder / "notes.md").read_text(encoding="utf-8")


def test_a_catalog_with_too_few_projects_fails_before_anything_is_written(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "APPLICATIONS_DIR", tmp_path / "applications")
    small = parse_catalog("## Projets\n### a\n- ligne: - *A*\n")
    fake_choice(monkeypatch, choice(["a"], []))
    result = cv.make_cv(OFFER, RESULTS, small, TEMPLATE, compile_pdf=FakeTypst(10))
    assert result.failure == "1 project(s) in the catalog, at least CV_MIN_PROJECTS (2) are needed"
    assert not (tmp_path / "applications").exists()


def test_dry_run_writes_nothing(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "APPLICATIONS_DIR", tmp_path / "applications")
    calls = fake_choice(monkeypatch, choice(["log-tool", "ctf-team"], []))
    result = cv.make_cv(OFFER, RESULTS, CATALOG, TEMPLATE, dry_run=True, compile_pdf=lambda *a: pytest.fail("compiled"))
    assert [p.id for p in result.selection.projects] == ["log-tool", "ctf-team"] and result.pages is None
    assert not (tmp_path / "applications").exists()
    assert calls[0]["chain"] is None                                         # MATCH_CHAIN, local only
    assert "detection-lab: - *Laboratoire de détection*" in calls[0]["messages"][1][1]


def test_nothing_is_written_outside_the_applications_folder(monkeypatch, tmp_path):
    applications = tmp_path / "personal" / "applications"
    monkeypatch.setattr(config, "APPLICATIONS_DIR", applications)
    fake_choice(monkeypatch, choice(["log-tool", "ctf-team"], [("Langages", ["python"])]))
    before = set(tmp_path.rglob("*"))
    cv.make_cv(OFFER, RESULTS, CATALOG, TEMPLATE, compile_pdf=FakeTypst(10))
    written = set(tmp_path.rglob("*")) - before
    files = [p for p in written if p.is_file()]
    assert files and all(applications in p.parents for p in files)
    assert all(p == applications or p in applications.parents or applications in p.parents for p in written)
    sneaky = cv.output_folder({"company": "../..", "title": "../../../etc/passwd"}, date(2026, 12, 1))
    assert sneaky.parent == applications.resolve() and sneaky.name == "2026-12-01_x_etc-passwd"


def test_reasoning_too_long_or_timeout_gives_one_call_without_reasoning(monkeypatch):
    monkeypatch.setattr(config, "MATCH_THINK", True)
    thinks = []
    def local(messages, max_tokens, timeout, think=False, schema=None, chain=None):
        thinks.append(think)
        if think:
            raise llm.LocalCallFailed("timeout")
        return json.dumps(choice(["log-tool", "ctf-team"], [])), "ollama:fake"
    monkeypatch.setattr(cv, "local_call", local)
    assert cv.make_cv(OFFER, RESULTS, CATALOG, TEMPLATE, dry_run=True).failure == "" and thinks == [True, False]


def test_the_catalog_and_templates_are_refused_with_a_cloud_model_in_the_match_chain(monkeypatch):
    monkeypatch.setattr(config, "MATCH_CHAIN", [("ollama", "qwen3:8b", True), ("gemini", "g", False)])
    for read in (read_catalog, lambda: read_template(config.CV_TEMPLATE_PATH)):
        with pytest.raises(SystemExit, match="only hold local models"):
            read()
    monkeypatch.setattr(llm, "_client", lambda *a, **k: pytest.fail("a client was built"))
    with pytest.raises(SystemExit, match="only hold local models"):
        cv.ask_choice(OFFER, RESULTS, CATALOG)


# ---------- corrections after the first real CV ----------

def test_only_the_files_the_template_references_are_copied(monkeypatch, tmp_path):
    templates = tmp_path / "templates"
    (templates / "img").mkdir(parents=True)
    (templates / "CV.typ").write_text('// image("old.jpg") in a comment\n#import "style.typ": *\n'
                                      '#image("img/photo.jpg")\n{{PROJECTS}}\n{{TECH_SKILLS}}\n', encoding="utf-8")
    (templates / "style.typ").write_text('#let logo = image("logo.png")\n', encoding="utf-8")
    for name in ("img/photo.jpg", "logo.png", "old.jpg", "LETTER.typ", "LETTER.pdf", "CV.pdf", ".gitkeep", "unused.png"):
        (templates / name).write_bytes(b"x")
    monkeypatch.setattr(config, "CV_TEMPLATE_PATH", templates / "CV.typ")
    monkeypatch.setattr(config, "APPLICATIONS_DIR", tmp_path / "applications")
    fake_choice(monkeypatch, choice(["log-tool", "ctf-team"], []))
    result = cv.make_cv(OFFER, RESULTS, CATALOG, (templates / "CV.typ").read_text(encoding="utf-8"),
                        compile_pdf=FakeTypst(10))
    copied = sorted(p.relative_to(result.folder).as_posix() for p in result.folder.rglob("*") if p.is_file())
    assert copied == ["CV.pdf", "CV.typ", "img/photo.jpg", "logo.png", "notes.md", "style.typ"]


def test_a_category_written_differently_is_not_reported():
    selection = cv.check_choice(choice(["log-tool", "ctf-team"], [("[Langages] ", ["python"]), ("sécurité", ["splunk"]),
                                                                 ("Outils", ["bash"])]), CATALOG)
    assert [s.id for s in selection.skills] == ["python", "splunk", "bash"]
    assert selection.ignored == ["bash: given under 'Outils', kept in 'Langages'"]       # really another one


def test_projects_are_shown_to_the_model_with_their_matches_most_relevant_first():
    ai_offer = {"company": "Bank", "title": "Machine learning engineer"}
    results = [Matched(label="Python", kind="must", category="skill", verdict="covered"),
               Matched(label="Intrusion detection", kind="nice", category="skill", verdict="partial")]
    ranked = cv.ranked_projects(ai_offer, results, CATALOG)
    assert [(p.id, found) for p, found in ranked] == [
        ("bachelor-thesis", ["machine learning", "détection", "Python"]),     # accents ignored
        ("detection-lab", ["détection"]), ("log-tool", ["Python"]), ("ctf-team", [])]   # ties: catalog order
    prompt = cv.user_prompt(ai_offer, results, CATALOG)
    assert prompt.index("bachelor-thesis:") < prompt.index("detection-lab:") < prompt.index("ctf-team:")
    assert "| matches: machine learning, détection, Python" in prompt and "| matches: -" in prompt
    assert "ranked by relevance to THIS job" in cv.RULES


def test_keywords_match_whole_words_only():
    assert cv.matches(["SOC", "IA", "Docker"], fold("Associate engineer, Docker and IA", spaces=True)) == ["IA", "Docker"]


def test_folder_name_without_parentheses_cut_between_words():
    folder = cv.output_folder({"company": "Lombard Odier", "title": "Spécialiste Digital, IA & Excellence "
                                                                    "Opérationnelle – EAM (80-100%)"}, date(2026, 12, 1))
    assert folder.name == "2026-12-01_lombard-odier_specialiste-digital-ia-excellence-operationnelle"
    assert document.slug("Data Analyst (H/F)", 50) == "data-analyst"
    assert document.slug("abcdefghij klmnop", 12) == "abcdefghij" and document.slug("abcdefghijklmnop", 5) == "abcde"


@pytest.mark.allow_llm_client
def test_the_local_model_uses_temperature_0_and_a_fixed_seed():
    client = llm._client("ollama", "qwen3:8b")                        # built, never called
    assert client.temperature == 0 and client.seed == config.OLLAMA_SEED


# ---------- step 3 is local only ----------

CLOUD_CHAINS = [[("ollama", "qwen3:8b", True), ("gemini", "gemini-3.1-flash-lite", True)],
                [("gemini", "gemini-3.1-flash-lite", False), ("ollama", "qwen3:8b", True)]]     # even disabled


@pytest.mark.parametrize("chain", CLOUD_CHAINS)
def test_apply_stops_before_anything_with_a_cloud_model_in_the_match_chain(monkeypatch, chain):
    from job_watch.offers import storage
    from job_watch.cli import generate as apply
    monkeypatch.setattr(config, "MATCH_CHAIN", chain)
    monkeypatch.setattr(llm, "_client", lambda *a, **k: pytest.fail("a model client was built"))
    monkeypatch.setattr(storage, "offer_by_id", lambda *a: pytest.fail("the offer was read"))
    monkeypatch.setattr(apply, "make_cv", lambda *a, **k: pytest.fail("the CV was started"))
    for argv in (["--offer-id", "1", "--cv-only"], ["--offer-id", "1", "--cv-only", "--dry-run"]):
        with pytest.raises(llm.CloudModelRefused, match="only hold local models"):
            apply.main(argv)


@pytest.mark.parametrize("chain", CLOUD_CHAINS)
def test_the_cv_choice_stops_before_any_call_with_a_cloud_model(monkeypatch, tmp_path, chain):
    monkeypatch.setattr(config, "APPLICATIONS_DIR", tmp_path / "applications")
    monkeypatch.setattr(config, "MATCH_CHAIN", chain)
    monkeypatch.setattr(llm, "_client", lambda *a, **k: pytest.fail("a model client was built"))
    for dry_run in (True, False):          # the refusal stops the program, it is not turned into a failed CV
        with pytest.raises(llm.CloudModelRefused):
            cv.make_cv(OFFER, RESULTS, CATALOG, TEMPLATE, dry_run=dry_run, compile_pdf=lambda *a: pytest.fail("compiled"))
    assert not (tmp_path / "applications").exists()


def test_step_3_code_has_no_way_to_a_cloud_model():
    """Only letter_public.py (the ad only) may reach a cloud model, and it imports nothing that reads
    personal data; every other model call of step 3 is local_call on MATCH_CHAIN or LETTER_LOCAL_CHAIN."""
    import ast
    root = Path(__file__).resolve().parents[1]                         # the checkout
    cloud = {"structured_llm", "tool_llm", "call_with_retry", "_client", "llm_chain", "cloud_models", "_chain",
             "attempts_logged"}
    personal = ("job_watch.matching", "job_watch.application.catalog", "job_watch.application.cv",
                "job_watch.application.letter_texts", "job_watch.application.letter")
    package = root / "src" / "job_watch"
    for path in [*sorted((package / "application").glob("*.py")), package / "cli" / "generate.py"]:
        public = path.name == "letter_public.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "job_watch.llm" and not public:
                assert not {a.name for a in node.names} & cloud, f"{path.name} imports cloud access"
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [a.name for a in node.names] + [node.module or ""] if isinstance(node, ast.ImportFrom) \
                    else [a.name for a in node.names]
                assert not any(n.startswith(("langchain_google", "langchain_mistral", "google", "mistral"))
                               for n in names), f"{path.name} imports a cloud client"
                if public:
                    full = [f"{node.module}.{a.name}" for a in node.names] if isinstance(node, ast.ImportFrom) else names
                    assert not any(n == p or n.startswith(p + ".") for n in [*names, *full] for p in personal), \
                        f"letter_public.py imports personal data access: {names}"
            if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")) == "local_call":
                chains = [k.value for k in node.keywords if k.arg == "chain"]
                if public:
                    continue                    # the local fallback of the public chain, the ad only
                # the default chain (MATCH_CHAIN) or the letter's local chain, never another one
                assert all(isinstance(c, ast.Attribute) and c.attr == "LETTER_LOCAL_CHAIN" for c in chains), \
                    f"{path.name} passes another chain to local_call"


def test_the_former_catalog_name_is_refused_with_a_clear_message(monkeypatch, tmp_path):
    old, new = tmp_path / "cv_catalog.md", tmp_path / "catalog.md"
    old.write_text("## Projets\n### a\n- ligne: - *A*\n", encoding="utf-8")
    monkeypatch.setattr(config, "CATALOG_PATH", new)
    monkeypatch.setattr(config, "OLD_CATALOG_PATH", old)
    with pytest.raises(SystemExit, match=f"rename {old} to catalog.md"):
        read_catalog()
    new.write_text("## Projets\n### b\n- ligne: - *B*\n", encoding="utf-8")       # both: the new one is read
    assert [p.id for p in read_catalog().projects] == ["b"]


def test_which_documents_were_generated_for_each_offer(tmp_path, monkeypatch):
    """From the folders of data/personal/applications/ (named as output_folder does), the files never read."""
    from job_watch.application.document import Generated, generated_for
    monkeypatch.setattr(config, "APPLICATIONS_DIR", tmp_path / "applications")
    offers = [{"company": "Bank SA", "title": "Security Engineer (80-100%)"}, {"company": "Watch", "title": "SRE"},
              {"company": "Lab", "title": "Analyst"}, {"company": "None", "title": "Missing"}]
    assert generated_for(offers) == [Generated()] * 4                             # no folder yet
    def folder(name, *files):
        path = config.APPLICATIONS_DIR / name
        path.mkdir(parents=True)
        for file in files:
            (path / file).write_text("x")
        return path
    folder("2026-11-20_bank-sa_security-engineer", "CV.pdf")
    newest = folder("2026-11-30_bank-sa_security-engineer", "CV.typ", "CV.pdf", "LETTER.typ", "LETTER.pdf")
    folder("2026-11-29_watch_sre", "LETTER.pdf")
    folder("2026-11-28_lab_analyst", "CV.typ", "notes.md")                           # not compiled: none
    folder("bank-sa_security-engineer", "CV.pdf")                                     # not a dated folder
    assert generated_for(offers) == [
        Generated(folder=str(newest), cv=True, letter=True), Generated(folder=str(config.APPLICATIONS_DIR /
                                                                              "2026-11-29_watch_sre"), letter=True),
        Generated(), Generated()]


def test_the_offer_id_keeps_apart_two_offers_with_the_same_base_title(tmp_path, monkeypatch):
    from job_watch.application.document import Generated, folder_name, generated_for
    monkeypatch.setattr(config, "APPLICATIONS_DIR", tmp_path / "applications")
    eighty = {"id": 264, "company": "Proton", "title": "ML Engineer (80%)"}
    full = {"id": 265, "company": "Proton", "title": "ML Engineer (100%)"}
    old = {"id": 12, "company": "Bank", "title": "Analyst"}
    assert cv.output_folder(eighty, date(2026, 12, 1)).name == "2026-12-01_proton_ml-engineer_264"
    assert folder_name({"company": "Proton", "title": "ML Engineer"}) == "proton_ml-engineer"   # no id: as before
    for name in ("2026-12-01_proton_ml-engineer_264", "2026-11-20_bank_analyst"):         # the second: before ids
        (config.APPLICATIONS_DIR / name).mkdir(parents=True)
        (config.APPLICATIONS_DIR / name / "CV.pdf").write_text("x")
    found = generated_for([eighty, full, old])
    assert found[0].folder.endswith("_264") and found[0].cv
    assert found[1] == Generated()                                                  # the other offer: none
    assert found[2].folder.endswith("2026-11-20_bank_analyst")                       # a folder without id still found
    (config.APPLICATIONS_DIR / "2026-12-01_bank_analyst_12").mkdir()
    (config.APPLICATIONS_DIR / "2026-12-01_bank_analyst_12" / "LETTER.pdf").write_text("x")
    assert generated_for([old])[0].folder.endswith("_12")                            # by its id first
