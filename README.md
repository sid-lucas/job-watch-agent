# job-watch

Job monitoring system for IT positions in Switzerland.
It collects job offers from authorized sources, filters and scores them against a candidate profile, and prepares application drafts for human review.

## Setup

```bash
git clone git@github.com:sid-lucas/job-watch-agent.git
cd job-watch-agent
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
```

Personal settings (target companies, profile, criteria, kept triage domains, RSS feeds):

```bash
cp user_config.example.py user_config.py
```

Then edit `user_config.py`. This file is not committed: each user keeps their own.

API keys go in a `.env` file at the project root (not committed):

```
SERPER_API_KEY=...
GEMINI_API_KEY=...
MISTRAL_API_KEY=...     # optional: Mistral is disabled in MODEL_CHAIN by default (no free tier)
```

Local tools, needed for the matching and the CV (personal data never goes to a cloud model):

- [Ollama](https://ollama.com) with `ollama pull qwen3:8b`: the local model of `MATCH_CHAIN`, also the last fallback of the other chains.
- The [Typst](https://typst.app) CLI (`TYPST_BIN` in `job_watch/config.py`) to compile the CV.

Personal files go in `data/personal/` (not committed, never read by a cloud model):

```
data/personal/
  profile.md              your profile (format: tests/fixtures/profile_example.md)
  catalog.md              projects, skills and letter sentences the CV and the letter can use (format below)
  templates/CV.typ        your Typst CV with the tags {{PROJECTS}} and {{TECH_SKILLS}} (example: tests/fixtures/templates/)
  templates/LETTER.typ    your Typst cover letter, French (tags listed in the comment of tests/fixtures/templates/LETTER.typ)
  matching.db             written by scripts.match_offers
  applications/           written by scripts.apply, one folder per offer
```

## Project structure

```
job_watch/              application code (package)
  offers/               V1 pipeline: RSS and career sites -> triage -> criteria -> score -> SQLite (offers, listed_offers)
  list_agent/           V1.2 career sites: list agent (LangGraph), offer extraction, detail phase
  registry/             V1.1 career sites registry (storage, resolution rules, verification)
  matching/             step 2: requirements of an offer, match against the profile (profile: local models only)
  application/          step 3: application documents, CV and cover letter (local models only)
  judges/               LLM judge of career pages
  web/                  web access (robots.txt, fetching), headless browser, web search
  config.py, llm.py     technical settings, LLM chains and calls (cloud, and local-only for personal data)
scripts/                entry points: registry, offers, rescoring, matching, CV, model checks
evals/                  evaluations that call a real LLM (page judge, list agent, requirements extraction)
tests/                  unit and end-to-end tests, without LLM or network (python -m pytest)
docs/                   design notes
data/                   local database and registry, data/personal/ (not committed)
main.py                 entry point: the terminal app
user_config.example.py  template for personal settings
```

Run everything from the project root: `python main.py` (terminal app), and `python -m scripts.<name>` for scripts.

How things work and why: see [docs/design-notes.md](docs/design-notes.md).

## Usage

```bash
python main.py                         # terminal app (v3.1, in progress): home numbers, offers table
python -u -m scripts.collect           # RSS and career sites: collect, filter, score, store, list the best new ones
python -u -m scripts.collect --sources rss           # RSS feed only
python -u -m scripts.collect --sources career_sites --companies "Lombard Odier,ICRC"   # some registry companies only
python -u -m scripts.collect --db /tmp/try.db --registry /tmp/registry.json            # another database and registry
LLM_ONLY=ollama python -u -m scripts.collect ...     # local model only (Gemini quota exhausted)
python -m scripts.show_offers [--top N] [--company NAME] [--min-score S] [--source SRC]   # best kept offers of the whole database (read only)
python -u -m scripts.match_offers --top 3   # match % and gaps of the best offers vs the profile (local only; --details, --refresh)
python -u -m scripts.match_offers --requirements-only --offer-id N   # requirements of one ad only (public data, cloud first)
python -m scripts.match_offers --rescore [--dry-run]   # match scores again from the stored answers, no LLM call
python -m scripts.show_offers --by-match   # kept offers, best match first
python -u -m scripts.apply --offer-id N [--dry-run]   # one-page CV and cover letter for one offer (local only, Typst)
python -u -m scripts.apply --offer-id N --cv-only | --letter-only   # one of them
python -u -m scripts.apply --offer-id N --local-model gemma4:12b   # another installed Ollama model, this run only
python -u -m scripts.check_model gemini:MODEL   # structured output and tool calling of one model, before enabling it
```

Career sites (V1.2): for each registry company with status `ok`, an LLM agent walks the job list
(pagination and cookie banners only, guardrails in code), the code extracts and checks the offers and
stores every listed offer in `listed_offers`. New offers are triaged by domain, then the criteria of
`user_config.py` are answered on the listing data (a reject sets the offer aside), the pages of the
kept ones are opened and the criteria answered again on the page, then every offer, RSS included, is
scored by the same criteria and stored in `offers`, rejected ones with their reasons and quotes. The
titles set aside before the detail are listed at the end of the run. One company at a time, nothing written:
`python -u -m scripts.collect_career_site COMPANY URL --db /tmp/try.db --details`.

Career sites registry, in order:

```bash
python -m scripts.build_registry       # search the career sites of new target companies (Serper credits)
python -m scripts.resolve_registry     # propose a job list URL for each company (rules + headless browser)
python -m scripts.verify_registry      # confirm the job lists with the LLM page judge (Gemini calls)
python -m scripts.verify_registry --company "NAME"   # judge one entry again, even if verified (no Serper)
python -m scripts.show_registry        # overview of the registry (read only)
python -m scripts.add_registry_entry "COMPANY" URL   # add a known job list (robots.txt + page judge, no Serper)
```

Matching (step 2): the requirements of an ad are extracted once (public data, `REQUIREMENTS_CHAIN`, cloud first) and stored with the offer; each one is then compared with `data/personal/profile.md` by the local model, which answers a verdict and the ids of the profile lines that prove it; the code checks the lines, the levels and the languages, and computes the match % and the blocking gaps. CV (step 3): the local model chooses projects and skills of the catalog by id, the code inserts their exact text into the Typst template and keeps the CV on one page. Cover letter (step 3): the code fills the address, date, title and reference. The company paragraph and the growth sentence are written from the ad only (public data, cloud first, `LETTER_PUBLIC_CHAIN`). The contribution paragraph is not written freely: the local model (`LETTER_LOCAL_CHAIN`, gemma4:12b by default) ranks the `lettre` sentences of the catalog for the offer, the code inserts 2 to 3 of them exactly, and the model writes one bridge sentence (30 words at most) that links them to the job. The code checks every written text (sources, no named tool outside its sources, no number or administrative fact in the bridge, word budget, forbidden phrases) and asks again with the reasons, at a higher temperature; a text still refused is left as a red mark "[À RÉDIGER : ...]" to write by hand, with the reasons in `notes.md`. One page; the language is `LETTER_LANGUAGE` (French only so far).

`python -m evals.check_page_judge` runs the judge on pages verified by hand; `python -u -m evals.check_list_agent [--quick]` runs the list agent on 12 job lists checked by hand; `python -u -m evals.check_requirements` measures the extraction of the requirements against frozen outputs (run it when its instructions change).

Target companies (`COMPANIES`: tier, aliases, domains, context), your profile and your criteria (`PROFILE`, `CRITERIA`, `CODE_CRITERIA`) are set in `user_config.py`; see `user_config.example.py`. They are checked at startup: a problem stops the program with a message naming the criterion.
`python -m scripts.rescore [--db PATH] [--dry-run]` applies changed settings to the stored answers, without any LLM call; `--ask` asks again the offers whose questions changed (with `--reask-unrecorded`, also those whose answering model was not recorded), `--open-details` opens the pages of listed offers kept again later (`--dry-run` counts pages and calls first).

### Catalog (`data/personal/catalog.md`)

`scripts/apply.py` builds the CV from the template `data/personal/templates/CV.typ` and this catalog,
and the contribution paragraph of the letter from its `lettre` sentences: the local model chooses
entries by id, the code inserts their exact text. Example (fictitious, see
`tests/fixtures/catalog_example.md`; formerly `cv_catalog.md`, now refused with a message to rename it):

```markdown
## Projets

### job-watch
- ligne: - *job-watch* (projet personnel) : surveillance d'offres IT avec un agent LLM
- mots-clés: Python, LangGraph, LLM, agents
- lettre: J'ai construit en Python un agent LLM qui surveille des offres d'emploi, avec des garde-fous écrits en code.

## Lettre

### soc-job
- lettre: Depuis 2025, je trie les alertes d'un SIEM dans une banque et je rédige des règles de détection.
- mots-clés: SOC, SIEM, détection

## Compétences

### python
- catégorie: Programmation et scripting
- élément: Python
- mots-clés: Python, scripts

### git
- catégorie: Outils
- élément: Git
- mots-clés: Git
- toujours: oui
```

- `### id`: lowercase letters, digits, `-` or `_`, unique.
- `ligne:` the exact Typst line of the project (a list item starting with `- `); `élément:` the exact text of the skill.
- `mots-clés:` matched against the offer (title, requirements) to rank projects and complete thin categories.
- `toujours: oui` (optional, skills only): on every CV, never taken out to fit one page.
- A category shown with fewer than `CV_MIN_SKILLS_PER_CATEGORY` skills is completed by the code with the skills of that category that match the offer best, or left out.
- `lettre:` (optional under a project) one sentence of the cover letter, plain text, inserted exactly as written. The section `## Lettre` holds what is not a project (a job, a degree): `### id`, `lettre:`, `mots-clés:`. The letter needs at least `LETTER_MIN_SENTENCES` (2) of them; it uses 2 to 3, ranked by the local model for the offer.
- English keys are accepted too: `line`, `keywords`, `category`, `item`, `always: yes`, `letter` (section `## Letter`).

## Ideas

### Collection
- Read the job lists of the target companies' career sites (main source)
- Read job offers from the swissdevjobs.ch RSS feed
- Read job alert e-mails from LinkedIn, jobs.ch, jobup.ch, emploi-it.ch and Indeed
- Keep only offers related to IT
- Remove offers already seen

### Scoring
- The LLM answers the user's questions with a quote of the ad, checked in code; it never scores
- The code applies the rejects and points of each question, with the reasons and quotes shown
- Matching of the ad requirements against a Markdown profile, with a local LLM only
- Score with the reasons behind it: proofs are lines of the profile, read by the code

### Storage
- Local SQLite database, one row per job offer
- Fields: title, company, location, description, source, link, publication date, fetch date, score, status
- Status follows the application: new, interesting, applied, interview, rejected, offer, ignored

### Applications
- Draft adapted CV and cover letter for the best offers, from the user's own catalog and templates (nothing invented)
- Human validation before anything is sent: the program writes files, it never sends nor applies

### Security
- Personal documents never sent to a cloud model: every task reading them uses a local-only chain (`MATCH_CHAIN`, `LETTER_LOCAL_CHAIN`), and a cloud model in such a chain stops the program before any call; a task that also needs public data is split, and only its public part (the ad) may go to the cloud (checked by tests)
- Job offers treated as untrusted input (prompt injection)
- Each agent gets only the tools it needs
- E-mail access limited to a dedicated address

## Roadmap

```
Sources (career sites, RSS, e-mails) → triage → criteria → score → save → local matching → CV and letter drafts → human review
```

Step 1, collect and score:
- **V1 (done):** swissdevjobs RSS, deduplication, SQLite storage
- **V1.1 (done):** registry of the target companies' job lists (web search, rules, headless browser, LLM page judge, robots.txt check)
- **V1.2 (done, end to end):** read the job lists of the registered career sites (LLM agent for navigation, extraction and checks in code, detail pages), as the main source of offers; triage by domain; the user's criteria answered by the LLM with quotes checked in code, score computed by the code; rescore without LLM. Still missing: the judge that checks the total announced by the list
- **V1.3:** verify offers from other sources against the career sites (registry lookup, or on-demand search for unknown companies)
- **V1.4:** job alert e-mails (LinkedIn, jobup.ch, jobs.ch, emploi-it.ch, Indeed)

Step 2, matching:
- **V2 (done):** requirements of the ad (cloud, stored, frozen eval), compared with the profile by a local model only (proofs by line id, levels and languages checked in code), match % and blocking gaps, rescore without LLM

Step 3, application documents (local only):
- **V3 (in progress):** one-page CV from the user's catalog and Typst template, cover letter written by the local model and checked by the code (done, real test pending); next: a web search on the company for the letter
- **Then:** notification of the best offers; security hardening (Docker, prompt injection tests)
- **Later:** an agent (search, open page, follow link) for companies whose job list was not found; dedicated readers for common recruiting platforms (Workday, SmartRecruiters, Greenhouse...), faster and more reliable than the headless browser

### Known limitations

- Some swissdevjobs RSS links lead to the job list instead of the offer (offer removed or not available). A search link is shown for each offer as a fallback.
- The RSS feed gives no location.
- Career sites: the agent can skip or repeat a page and its stop reason is not trusted yet (the judge that compares the total announced by the page is still to come). Offers that leave a list are not marked.
- Some career sites block automated access in their robots.txt (e.g. all SuccessFactors sites seen so far); their offers are not read.
- The job list of some companies is not found automatically (empty lists, pages that need a search action, unusual domains). See the design notes for details.
- Requirements extraction: about 88 % of the must requirements of the frozen eval found by the first model (3.1-flash-lite); the reference is a model's output, not a human one.
- An offer stored without its ad text (detail page not opened) cannot be matched, nor get a letter.
- Cover letter: the facts of the contribution are the user's own sentences (no free writing on personal data); the written texts are checked for named tools only, so an invented generic claim in a public text or the bridge sentence passes. One quote not copied exactly refuses its whole text. The models may leave texts to write by hand.