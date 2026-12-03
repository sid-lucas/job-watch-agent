"""Step 3, brick 2: the whole letter (simulated models, fake Typst) and job-watch generate (cli/generate.py)."""
from datetime import date

import pytest

from job_watch import config, llm
from job_watch.application import cv, letter, letter_public, letter_texts
from job_watch.application.catalog import parse_catalog, read_cv_template, read_letter_template
from job_watch.application.letter import make_letter
from job_watch.application.letter_texts import BRIDGE, COMPANY, GROWTH

import test_application_letter_texts as t

CATALOG = t.CATALOG
TODAY = date(2026, 12, 1)
FOLDER_NAME = "2026-12-01_banque-fictive_analyste-soc_7"   # the offer id last


class FakeTypst:
    """Writes a fake PDF with the pages given, one value per compilation (the last one repeats)."""

    def __init__(self, *pages):
        self.pages, self.sources = list(pages), []

    def __call__(self, typ, pdf):
        self.sources.append(typ.read_text(encoding="utf-8"))
        pages = self.pages.pop(0) if len(self.pages) > 1 else self.pages[0]
        pdf.write_bytes(f"<< /Type /Pages /Count {pages} >>".encode())


@pytest.fixture
def out(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "APPLICATIONS_DIR", tmp_path / "applications")
    return tmp_path / "applications" / FOLDER_NAME


def make(typst, dry_run=False):
    return make_letter(t.OFFER, t.RESULTS, CATALOG, read_letter_template(), t.FR, dry_run=dry_run,
                       compile_pdf=typst, today=TODAY)


# ---------- the letter written ----------

def test_a_complete_letter_on_one_page(monkeypatch, out):
    t.fake_models(monkeypatch)
    typst = FakeTypst(1)
    result = make(typst)
    assert result.failure == "" and result.pages == 1 and result.calls == 3 and result.folder == out
    assert sorted(p.name for p in out.iterdir()) == ["LETTER.pdf", "LETTER.typ", "notes.md"]
    typ = (out / "LETTER.typ").read_text(encoding="utf-8")
    assert typ == typst.sources[0]
    assert "pour le poste «Analyste SOC» (réf. SOC\\-2026\\-14) au sein de votre entreprise." in typ
    assert "Genève, le 1er décembre 2026" in typ
    # the sentences of the catalog, exactly (escaped for Typst), in their order, then the bridge sentence
    contribution = " ".join(letter.typst_text(x) for x in (t.SENTENCES["soc-job"], t.SENTENCES["log-tool"], t.BRIDGE_TEXT))
    assert contribution in typ and "À RÉDIGER" not in typ
    notes = (out / "notes.md").read_text(encoding="utf-8")
    assert notes.startswith("# Letter: Analyste SOC @ Banque Fictive") and "Reference: SOC-2026-14" in notes
    assert f"- soc-job: {t.SENTENCES['soc-job']}" in notes and f"Bridge sentence: {t.BRIDGE_TEXT}" in notes
    assert "Call 1 public (ollama:fake), last version:\n- COMPANY_PARAGRAPH: ok" in notes
    assert "Call 1 local (ollama:fake), last version:\n- BRIDGE_SENTENCE: ok" in notes


def test_a_public_text_still_refused_is_a_visible_hole_and_the_pdf_is_produced(monkeypatch, out):
    invented = t.COMPANY_TEXT.replace("un projet concret", "un projet concret avec PyTorch")
    t.fake_models(monkeypatch, public=[t.public_answer(company=invented)] * 3)
    result = make(FakeTypst(1))
    assert result.failure == "" and [h.tag for h in result.texts.holes] == [COMPANY]
    typ = (out / "LETTER.typ").read_text(encoding="utf-8")
    assert '#text(fill: red, weight: "bold")[\\[À RÉDIGER : paragraphe entreprise\\]]' in typ
    assert "PyTorch" not in typ and (out / "LETTER.pdf").is_file()
    notes = (out / "notes.md").read_text(encoding="utf-8")
    assert "INCOMPLETE: 1 text(s) to write" in notes and "### COMPANY_PARAGRAPH: TO WRITE" in notes
    hole = notes.split("## Holes (texts to write)")[1]
    assert "'PyTorch' is not in the quotes given" in hole and "Last refused version:\n\n" + invented in hole


def test_a_bridge_still_refused_is_a_hole_after_the_sentences(monkeypatch, out):
    t.fake_models(monkeypatch, local=[t.choice("soc-job", "log-tool"), *[t.bridge("Actuellement, je contribue.")] * 3])
    result = make(FakeTypst(1))
    assert result.failure == "" and [h.tag for h in result.texts.holes] == [BRIDGE]
    typ = (out / "LETTER.typ").read_text(encoding="utf-8")
    assert (letter.typst_text(t.SENTENCES["log-tool"]) + ' #text(fill: red, weight: "bold")'
            '[\\[À RÉDIGER : phrase de liaison\\]]') in typ


def test_the_hole_mark_follows_the_language(monkeypatch):
    other = t.FR.model_copy(update={"missing_text": "[TO WRITE: {name}]",
                                    "text_names": {**t.FR.text_names, GROWTH: "growth sentence"}})
    assert letter.hole(GROWTH, other) == '#text(fill: red, weight: "bold")[\\[TO WRITE: growth sentence\\]]'


# ---------- one page ----------

def test_too_long_the_sentence_ranked_last_goes_first_then_shorter_public_texts(monkeypatch, out):
    monkeypatch.setattr(config, "LETTER_WORDS", {COMPANY: (20, 100), GROWTH: (6, 30)})
    public, local = t.fake_models(monkeypatch, public=[t.public_answer()] * 2,
                                  local=[t.choice("soc-job", "log-tool", "detection-lab"), t.bridge()])
    typst = FakeTypst(2, 2, 1)
    result = make(typst)
    assert result.failure == "" and result.pages == 1 and len(typst.sources) == 3
    assert result.steps == ["sentence detection-lab taken out (2 pages)",
                            "public texts asked again, shorter: COMPANY_PARAGRAPH 17-85, GROWTH_SENTENCE 5-26 (2 pages)"]
    assert [e.id for e in result.texts.chosen] == ["soc-job", "log-tool"] and len(local) == 2   # the bridge still passes
    assert "17 to 85 words" in public[1]["messages"][0][1]
    notes = (out / "notes.md").read_text(encoding="utf-8")
    assert "## To fit one page\n- sentence detection-lab taken out (2 pages)" in notes
    assert t.SENTENCES["detection-lab"].split(",")[0] not in typst.sources[-1]


def test_still_too_long_the_letter_fails(monkeypatch, out):
    monkeypatch.setattr(config, "LETTER_WORDS", {COMPANY: (10, 100), GROWTH: (3, 30)})
    t.fake_models(monkeypatch, public=[t.public_answer()] * 3)
    result = make(FakeTypst(2))
    assert result.failure == "still 2 pages with 2 sentences and 2 shorter versions of the public texts"
    assert sorted(p.name for p in out.iterdir()) == ["notes.md"]               # no letter longer than one page
    assert "FAILED: still 2 pages" in (out / "notes.md").read_text(encoding="utf-8")


def test_shrink_keeps_budgets_usable():
    assert letter.shrink({COMPANY: (40, 60), GROWTH: (6, 30)}) == {COMPANY: (34, 51), GROWTH: (5, 26)}
    assert letter.shrink({GROWTH: (6, 5)}) == {GROWTH: (5, 5)}


# ---------- dry run, template, notes ----------

def test_dry_run_writes_and_compiles_nothing(monkeypatch, out):
    t.fake_models(monkeypatch)
    result = make(lambda *a: pytest.fail("compiled"), dry_run=True)
    assert result.failure == "" and len(result.texts.texts) == 3 and not out.parent.exists()


def test_a_wrong_template_fails_before_any_call(monkeypatch, out):
    monkeypatch.setattr(letter, "public_texts", lambda *a, **k: pytest.fail("a model was called"))
    result = make_letter(t.OFFER, t.RESULTS, CATALOG, "{{DATE}}\n{{SALUTATION}}\n", t.FR,
                         compile_pdf=FakeTypst(1), today=TODAY)
    assert "{{SALUTATION}} of the template is not a letter tag" in result.failure


def test_cv_and_letter_share_notes_md_each_in_its_own_section(monkeypatch, out):
    import test_application_cv as tcv
    tcv.fake_choice(monkeypatch, tcv.choice(["log-tool", "ctf-team"], []))
    cv.make_cv(t.OFFER, tcv.RESULTS, CATALOG, read_cv_template(), compile_pdf=tcv.FakeTypst(10), today=TODAY)
    t.fake_models(monkeypatch, public=[t.public_answer()] * 2,
                  local=[t.choice("soc-job", "log-tool"), t.bridge(), t.choice("soc-job", "log-tool"), t.bridge()])
    make(FakeTypst(1))
    make(FakeTypst(1))                                                        # the letter again: its section replaced
    notes = (out / "notes.md").read_text(encoding="utf-8")
    assert notes.count("# CV: ") == 1 and notes.count("# Letter: ") == 1 and notes.index("# CV") < notes.index("# Letter")
    assert sorted(p.name for p in out.iterdir()) == ["CV.pdf", "CV.typ", "LETTER.pdf", "LETTER.typ", "notes.md"]


# ---------- job-watch generate (cli/generate.py) ----------

@pytest.fixture
def apply_offer(monkeypatch):
    """apply.py on the fictitious offer, its requirements and matching (no database)."""
    from job_watch.cli import generate as apply
    monkeypatch.setattr(apply.storage, "offer_by_id", lambda offer_id: {**t.OFFER, "key": "k"})
    monkeypatch.setattr(apply, "stored_requirements", lambda offer: ["a requirement"])
    monkeypatch.setattr(apply, "stored_results", lambda offer, requirements, profile: (t.RESULTS, ""))
    return apply


def test_apply_dry_run_shows_texts_sentences_checks_and_calls(monkeypatch, apply_offer, capsys):
    monkeypatch.setattr(apply_offer, "make_cv", lambda *a, **k: pytest.fail("the CV was started"))
    invented = "Je pourrais déployer vos services sur Kubernetes."
    t.fake_models(monkeypatch, local=[t.choice("soc-job", "log-tool"), t.bridge(invented), t.bridge()])
    apply_offer.main(["--offer-id", "7", "--letter-only", "--dry-run"])
    shown = capsys.readouterr().out
    assert "(dry run: nothing written)" in shown and "reference: SOC-2026-14" in shown
    assert "sentences chosen: soc-job, log-tool" in shown
    assert "BRIDGE_SENTENCE          REFUSED" in shown and "- 'Kubernetes' is not in the sentences" in shown
    assert "4 call(s) in all" in shown and "public call 1 (ollama:fake)" in shown and "local call 2 (ollama:fake)" in shown
    assert f"CONTRIBUTION_PARAGRAPH (sentences of the catalog, then the bridge):\n      {t.SENTENCES['soc-job']}" in shown
    assert shown.rstrip().endswith("dry run: nothing written")


def test_apply_announces_an_incomplete_letter(monkeypatch, apply_offer, capsys):
    invented = t.GROWTH_TEXT.replace("sur AWS", "sur AWS et GCP")
    t.fake_models(monkeypatch, public=[t.public_answer(growth=invented)] * 3)
    apply_offer.main(["--offer-id", "7", "--letter-only", "--dry-run"])
    shown = capsys.readouterr().out
    assert "[À RÉDIGER : phrase envie d'apprendre] (last refused version):" in shown
    assert "LETTER INCOMPLETE: 1 text(s) to write by hand" in shown


def test_apply_stops_when_the_catalog_has_too_few_letter_sentences(monkeypatch, apply_offer):
    monkeypatch.setattr(apply_offer, "read_catalog", lambda: parse_catalog("## Projets\n### a\n- ligne: - *A*\n"))
    monkeypatch.setattr(apply_offer.storage, "offer_by_id", lambda *a: pytest.fail("the offer was read"))
    with pytest.raises(SystemExit, match="The letter needs at least 2 sentences .* found 0"):
        apply_offer.main(["--offer-id", "7", "--letter-only", "--dry-run"])


def test_apply_makes_both_by_default_and_fails_clearly(monkeypatch, apply_offer, capsys):
    done = []
    monkeypatch.setattr(apply_offer, "make_cv", lambda *a, **k: done.append("cv") or cv.CvResult(
        selection=cv.Selection(projects=[], skills=[]), failure="2 projects needed"))
    monkeypatch.setattr(apply_offer, "make_letter", lambda *a, **k: done.append("letter") or letter.LetterResult(
        failure="no ad text stored for this offer"))
    with pytest.raises(SystemExit, match="FAILED: CV: 2 projects needed; letter: no ad text stored"):
        apply_offer.main(["--offer-id", "7", "--dry-run"])
    assert done == ["cv", "letter"]
    with pytest.raises(SystemExit):
        apply_offer.main(["--offer-id", "7", "--cv-only", "--letter-only"])


def test_apply_stops_on_an_unsupported_language_before_reading_the_offer(monkeypatch, apply_offer):
    monkeypatch.setattr(config, "LETTER_LANGUAGE", "de")
    monkeypatch.setattr(apply_offer.storage, "offer_by_id", lambda *a: pytest.fail("the offer was read"))
    with pytest.raises(SystemExit, match="LETTER_LANGUAGE 'de' is not supported"):
        apply_offer.main(["--offer-id", "7", "--letter-only"])


@pytest.mark.parametrize("argv", [["--offer-id", "1"], ["--offer-id", "1", "--letter-only", "--dry-run"]])
@pytest.mark.parametrize("name", ["MATCH_CHAIN", "LETTER_LOCAL_CHAIN"])
def test_apply_with_a_letter_stops_before_anything_with_a_cloud_model(monkeypatch, apply_offer, argv, name):
    monkeypatch.setattr(config, name, [("ollama", "qwen3:8b", True), ("gemini", "gemini-3.1-flash-lite", False)])
    monkeypatch.setattr(llm, "_client", lambda *a, **k: pytest.fail("a model client was built"))
    monkeypatch.setattr(apply_offer.storage, "offer_by_id", lambda *a: pytest.fail("the offer was read"))
    monkeypatch.setattr(apply_offer, "make_letter", lambda *a, **k: pytest.fail("the letter was started"))
    with pytest.raises(llm.CloudModelRefused):
        apply_offer.main(argv)


@pytest.mark.parametrize("name", ["MATCH_CHAIN", "LETTER_LOCAL_CHAIN"])
def test_the_letter_stops_before_any_call_with_a_cloud_model(monkeypatch, out, name):
    template = read_letter_template()
    monkeypatch.setattr(config, name, [("gemini", "gemini-3.1-flash-lite", True), ("ollama", "qwen3:8b", True)])
    monkeypatch.setattr(llm, "_client", lambda *a, **k: pytest.fail("a model client was built"))
    monkeypatch.setattr(letter_public, "structured_llm", lambda *a, **k: pytest.fail("the public call was made"))
    with pytest.raises(llm.CloudModelRefused):
        if name == "MATCH_CHAIN":
            make(lambda *a: pytest.fail("compiled"))            # the template is not even read
        else:
            make_letter(t.OFFER, t.RESULTS, CATALOG, template, t.FR, compile_pdf=lambda *a: pytest.fail("compiled"))
    assert not out.parent.exists()


# ---------- --local-model ----------

INSTALLED = [("qwen3:8b", 5_225_388_164), ("gemma4:12b", 8_100_000_000), ("gpt-oss:120b-cloud", 384),
             ("mistral:latest", 4_100_000_000)]


@pytest.mark.parametrize("name, chain", [("gemma4:12b", "gemma4:12b"), ("mistral", "mistral:latest")])
def test_local_model_replaces_the_local_chains_for_this_run_only(monkeypatch, apply_offer, capsys, name, chain):
    monkeypatch.setattr(llm, "_installed_models", lambda: INSTALLED)
    saved = config.MATCH_CHAIN, config.LETTER_LOCAL_CHAIN
    seen = {}
    def fake_letter(*args, **kwargs):
        seen["chains"] = config.MATCH_CHAIN, config.LETTER_LOCAL_CHAIN
        return letter.LetterResult()
    monkeypatch.setattr(apply_offer, "make_letter", fake_letter)
    apply_offer.main(["--offer-id", "7", "--letter-only", "--dry-run", "--local-model", name])
    assert seen["chains"] == ([("ollama", chain, True)],) * 2
    assert (config.MATCH_CHAIN, config.LETTER_LOCAL_CHAIN) == saved               # restored after the run
    assert f"models (--local-model {name}): letter contribution: {chain} (context 8192)" in capsys.readouterr().out


@pytest.mark.parametrize("name, message", [
    ("gpt-oss:120b-cloud", "an Ollama cloud model"), ("qwen3-coder:480b-cloud", "an Ollama cloud model"),
    ("llama9:70b", "llama9:70b is not a model installed on the local Ollama server \\(installed: qwen3:8b, "
                   "gemma4:12b, mistral:latest")])
def test_local_model_refuses_cloud_and_missing_models_before_anything(monkeypatch, apply_offer, name, message):
    monkeypatch.setattr(llm, "_installed_models", lambda: INSTALLED)
    monkeypatch.setattr(apply_offer, "read_profile", lambda: pytest.fail("the profile was read"))
    saved = config.MATCH_CHAIN
    with pytest.raises(SystemExit, match=message):
        apply_offer.main(["--offer-id", "7", "--local-model", name])
    assert config.MATCH_CHAIN == saved


def test_ollama_cloud_models_are_refused_by_the_local_guard_and_ollama_down_is_clear(monkeypatch):
    for name in ("gpt-oss:120b-cloud", "deepseek-v3.1:671b-cloud", "x:cloud", "cloud:1b"):
        with pytest.raises(llm.CloudModelRefused):
            llm.local_models([("ollama", name, True)])
    assert llm.local_models([("ollama", "cloudy:7b", True)]) == (("ollama", "cloudy:7b"),)
    def down():
        raise ConnectionError("refused")
    monkeypatch.setattr(llm, "_installed_models", down)
    with pytest.raises(SystemExit, match="Ollama is not reachable \\(ConnectionError\\)"):
        llm.installed_local_model("gemma4:12b")


def test_an_offer_without_matching_stops_with_the_command_to_run(monkeypatch, apply_offer):
    monkeypatch.setattr(apply_offer, "stored_results", lambda offer, requirements, profile:
                        (None, "not matched yet (job-watch match)"))
    monkeypatch.setattr(apply_offer, "make_letter", lambda *a, **k: pytest.fail("the letter was started"))
    with pytest.raises(SystemExit, match="No usable matching for offer 7 .*: run first "
                                         "job-watch match --offer-id 7"):
        apply_offer.main(["--offer-id", "7", "--letter-only", "--dry-run"])
