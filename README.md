# job-watch

An LLM agent that watches IT job offers in Switzerland, and the code that keeps it safe.

job-watch reads the job lists of a set of target companies, scores each offer against the user's own
criteria, compares the best ones with a personal profile, and drafts a CV and a cover letter for human
review. It is built on one idea: **use agents for security, and secure agents**. The LLM makes the
decisions that depend on page content; the code provides the harness around it: tools, guardrails,
budgets, validation, storage and evaluation.

## What it does

```
Career sites and RSS -> collect -> score -> match -> generate -> human review
```

- **Collect.** For each company of a registry of verified job lists, an LLM agent walks the list
  (pagination, "load more" controls, cookie banners) and the code extracts and checks the offers; an
  RSS feed adds more. New offers are deduplicated and stored in SQLite; their links are checked later,
  and closed offers are marked.
- **Score.** The LLM answers the user's questions about each ad (dealbreakers and points), each answer
  backed by a quote of the ad. The code checks every quote against the text and computes the score: the
  model never scores.
- **Match.** The requirements of an ad are extracted (public data, cloud model) and compared with the
  user's profile by a **local model only**. Proofs are line ids of the profile, read and checked by the
  code, which computes the match percent and the blocking gaps.
- **Generate.** A one-page CV and a cover letter, built from the user's own catalog and Typst templates
  by a local model: the model chooses entries by id and the code inserts their exact text. Every written
  sentence is checked; a text that fails the checks is left marked to write by hand.
- **Human review.** The program writes files. It never sends, applies or submits anything.

Everything runs from a keyboard-driven terminal app, or from the command line.

## Design: agentic, with guardrails in code

Job lists differ from one site to the next: plain pages, Workday, Oracle, SuccessFactors, custom
JavaScript widgets. Early versions used site-specific rules (URL patterns, CSS selectors, name
matching); rules tuned on one list of companies failed on another. job-watch therefore uses one general
agent, held by strict limits, and measures it on several company lists.

**The LLM decides** what depends on the page: where the job list is, which control leads to the next
page, which offers the page lists, how the user's criteria apply to an ad.

**The code enforces** everything else:

- the agent acts only through tools, each with its guardrails in code;
- only allowed URLs (the host of the job list), robots.txt checked before every page;
- a limited number of steps, pages and searches per run;
- never a click on apply, login, submit or register controls, never a form submitted;
- every LLM output validated (Pydantic schemas, quotes found in the text, ids that exist);
- a stop reason, a budget and a log for every run.

## Security and privacy

- **Web content is untrusted.** Pages and ads are passed between tags and treated as data, never as
  instructions; a local trap site (`tests/trap_site/`) with injected instructions, login forms and
  disguised controls tests the guarded browser session end to end.
- **Polite access.** robots.txt is respected; bot protections are never bypassed and the browser never
  pretends to be a human. A blocked domain stays blocked.
- **Personal data stays local.** The profile, the catalog, the CV and the letters are only ever read by
  local models (Ollama). A cloud model in a chain that reads personal data stops the program before any
  call, and tests check which modules may read personal files. Only public data (ads, job lists) goes to
  cloud models.
- **No secrets in the repository.** API keys live in `.env`, personal settings in `user_config.py`, and
  personal files and databases in `data/`, all ignored by git.

## Evaluation

The behaviour that depends on an LLM is measured with evaluations that call a real model, kept apart
from the unit tests:

- **Page judge** (`evals/check_page_judge.py`): whether a page is accepted as a company's job list,
  on pages verified by hand.
- **List agent** (`evals/check_list_agent.py`): collection on 12 job lists checked by hand, from two
  different company lists (banks and security, watchmakers): offers found against the total stated by
  the page, offers grounded in the page, sample titles found on the first and later pages, pages
  reached, stop reason, LLM calls and time. `--quick` runs 3 cases after each small change.
- **List navigation** (`evals/check_list_navigation.py`): the same cases, navigation only: pages
  reached, furthest sample seen, stop reason, calls and tokens.
- **Requirements** (`evals/check_requirements.py`): extraction of the requirements of an ad against a
  frozen expected output: must requirements found (also without soft skills), kind correct,
  alternatives grouped, minimum years. The real cases are whole ads of real companies and stay local;
  the repository holds a fictitious example of the format (`evals/cases/requirements.example.json`).

Results vary from one run to another; each run can write a report to `evals/reports/` (kept locally).
The unit and end-to-end tests run without network or LLM: `python -m pytest`.

## Requirements

- Python 3.14 and the packages of `requirements.txt`
- Playwright with Chromium (headless browser)
- [Ollama](https://ollama.com) with `qwen3:8b` (matching) and `gemma4:12b` (cover letter)
- The [Typst](https://typst.app) CLI (CV and letter PDFs)
- A Gemini API key (public data: job lists, criteria, requirements, public parts of the letter)
- A Serper API key, only to search the career sites of new companies when building the registry

## Setup

```bash
git clone https://github.com/sid-lucas/job-watch-agent.git
cd job-watch-agent
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
ollama pull qwen3:8b
ollama pull gemma4:12b
```

Personal settings (target companies, criteria, RSS feeds), not committed:

```bash
cp user_config.example.py user_config.py
```

API keys, in a `.env` file at the project root (not committed):

```
GEMINI_API_KEY=...
SERPER_API_KEY=...
```

Personal files, in `data/personal/` (not committed, read by local models only):

```
data/personal/
  profile.md              your profile (format: tests/fixtures/profile_example.md)
  catalog.md              projects, skills and letter sentences for the CV and the letter
                          (format: tests/fixtures/catalog_example.md)
  templates/CV.typ        your Typst CV (example: tests/fixtures/templates/CV.typ)
  templates/LETTER.typ    your Typst cover letter (example: tests/fixtures/templates/LETTER.typ)
```

The examples are fictitious and show every field. Settings and criteria are checked at startup: a
problem stops the program with a message that names it.

## Usage

```bash
python main.py
```

The terminal app has five tabs, switched with `[1]` to `[5]`:

- **Home**: counts of the database, the best match, the last collection and link check.
- **Offers**: the kept offers, best match first, with a preview of the selected one.
  `[ENTER] Open` the detail, `[l] Open link`, `[SPACE] Select` for Generate, `[x] Dismiss/restore`,
  `[f] Filter` (active, dismissed, closed, all), `[p] Preview`.
- **Offer detail**: score with its reasons and quotes, match with each requirement and its proof, the
  ad. `[a] Fetch ad text`, `[s] Score`, `[m] Match`, `[v] CV`, `[t] Letter`, `[b] CV and letter`,
  `[k] Check link`, `[o] Open folder`, `[ESC] Back`.
- **Collect**: `[c] Collect` (RSS and career sites), `[r] RSS`, `[w] Career sites`, `[o] Companies`,
  `[a] Add a company`, `[k] Check all links`, `[s] Stop after this one`.
- **Match**: `[m] Match` the offers waiting, best score first; `[s] Stop after this offer`.
- **Generate**: the selected offers; `[v] CV only`, `[t] Letter only`, `[b] CV and letter`,
  `[s] Stop after this offer`.

`[CTRL+P] Settings` opens the command palette: theme, Gemini quotas, and the personal files to edit
(opened in `$VISUAL` or `$EDITOR`, else nano or vi). `[q] Quit`.

The same steps from the command line (run from the project root):

```bash
python -u -m scripts.collect                     # collect, score and store new offers
python -u -m scripts.collect --sources rss       # one source only (rss, career_sites)
python -m scripts.show_offers --top 20           # best kept offers (read only)
python -u -m scripts.match_offers --top 3        # match the best offers against the profile (local)
python -u -m scripts.apply --offer-id N          # CV and cover letter for one offer (local)
python -m scripts.rescore --dry-run              # apply changed criteria to stored answers, no LLM call

python -m scripts.build_registry                 # find the career sites of new companies (Serper)
python -m scripts.resolve_registry               # propose a job list URL for each company
python -m scripts.verify_registry                # confirm the job lists with the page judge
python -m scripts.add_registry_entry "NAME" URL  # add a known job list
python -m scripts.show_registry                  # registry overview (read only)

python -u -m evals.check_list_agent --quick      # evaluations (real LLM calls)
python -m pytest                                 # tests (no network, no LLM)
```

Each script describes its options at the top of its file.

## Project structure

```
job_watch/              application code
  offers/               sources, triage, criteria, score, storage (SQLite)
  list_agent/           the list agent (LangGraph), offer extraction, detail pages
  registry/             registry of the companies' job lists
  judges/               LLM judge of career pages
  matching/             requirements of an ad, match against the profile (local models only)
  application/          CV and cover letter (local models only)
  tui/                  the terminal app (Textual)
  web/                  web access: robots.txt, guarded browser session, link checks, web search
  config.py, llm.py     technical settings, LLM chains with fallbacks
scripts/                command-line entry points
evals/                  evaluations with a real LLM
tests/                  unit and end-to-end tests, a local trap site
docs/design-notes.md    how things work and why
main.py                 the terminal app
user_config.example.py  template of the personal settings
```

How each part works, and why: [docs/design-notes.md](docs/design-notes.md).

## Tech stack

Python, LangGraph, LangChain, Pydantic, Playwright, Textual, SQLite, Gemini (public data) and Ollama
(personal data), Typst.

## Known limitations

- Some career sites block automated access in their robots.txt; their offers are not read.
- The job list of some companies is not found automatically (empty lists, lists behind a search form,
  unusual domains).
- The list agent can still miss or repeat a page on some sites.
- The requirements extraction misses some requirements of an ad, mostly soft skills and conditions
  stated outside the requirements part.
- The score criteria are answered by an LLM: a quote must exist in the ad, but it may not always
  support the answer, so some offers are kept or rejected wrongly.
- An ad published as an empty template gives too few requirements to score a match; the app says so
  instead of showing a percent.
- The cover letter is in French only.
- Job alert e-mails are not read yet.

## Roadmap

- **Done:** RSS source; registry of verified job lists; the list agent on career sites; criteria and
  score with checked quotes; requirements and local matching; CV and cover letter; the terminal app.
- **Next:** job alert e-mails as a source; checking offers from other sources against the career sites;
  notification of the best offers; security hardening (containers, more prompt injection tests).
- **Later:** an agent for companies whose job list is not found; dedicated readers for common recruiting
  platforms.

## License

MIT, see [LICENSE](LICENSE).
