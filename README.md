# job-watch

[![Tests](https://github.com/sid-lucas/job-watch-agent/actions/workflows/tests.yml/badge.svg)](https://github.com/sid-lucas/job-watch-agent/actions/workflows/tests.yml)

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
- **No secrets in the repository.** API keys, personal settings, personal files and databases live in
  `~/job-watch/`, outside the repository.

## Evaluation

The behaviour that depends on an LLM is measured with evaluations that call a real model, kept apart
from the unit tests:

- **Page judge** (`evals/check_page_judge.py`): whether a page is accepted as a company's job list,
  on pages verified by hand (`evals/cases/page_judge.json`).
- **List agent** (`evals/check_list_agent.py`): collection on 12 job lists checked by hand, from two
  different company lists (banks and security, watchmakers): offers found against the total stated by
  the page, offers grounded in the page, sample titles found on the first and later pages, pages
  reached, stop reason, LLM calls and time. `--quick` runs 3 cases after each small change;
  `--navigation` measures the navigation only (pages reached, furthest sample seen, calls and tokens).
- **Requirements** (`evals/check_requirements.py`): extraction of the requirements of an ad against a
  frozen expected output: must requirements found (also without soft skills), kind correct,
  alternatives grouped, minimum years. The real cases are whole ads of real companies and stay local;
  the repository holds a fictitious example of the format (`evals/cases/requirements.example.json`).

Results vary from one run to another; each run can write a report to `evals/reports/` (kept locally).
The unit and end-to-end tests run without network or LLM, in parallel, in a temporary folder:
`python -m pytest`.

## Requirements

- Python 3.14 (the dependencies are in `pyproject.toml`; exact versions tested together: `requirements.lock`)
- The Chromium of Playwright (headless browser): `job-watch setup-browser` installs it
- [Ollama](https://ollama.com) with `qwen3:8b` (matching and CV) and `gemma4:12b` (cover letter), or
  [other local models](#local-models)
- The [Typst](https://typst.app) CLI (CV and letter PDFs)
- A Gemini API key (public data: job lists, criteria, requirements, public parts of the letter)
- A Serper API key, only to add a company from the app (one web search to identify it and find its job list)

## Installation

With [pipx](https://pipx.pypa.io), which keeps job-watch and its dependencies in their own environment:

```bash
pipx install git+https://github.com/sid-lucas/job-watch-agent@v3.2
job-watch setup-browser              # the Chromium of Playwright
ollama pull qwen3:8b
ollama pull gemma4:12b
job-watch init                       # your folder, ~/job-watch/, with examples to fill in
job-watch doctor                     # what is ready, what is missing and how to fix it
```

pipx takes the latest compatible version of each dependency. To get the exact versions tested together:

```bash
pipx install --pip-args="--constraint=https://raw.githubusercontent.com/sid-lucas/job-watch-agent/v3.2/requirements.lock" \
  git+https://github.com/sid-lucas/job-watch-agent@v3.2
```

Another version: the same command with `--force` and its tag. `pipx uninstall job-watch` removes the program
and keeps `~/job-watch/`.

### Your files

Your files live in one folder, `~/job-watch/` (or the folder named by `JOB_WATCH_HOME`), outside the
repository. `job-watch init` creates it with examples to fill in, and never overwrites a file:

```
~/job-watch/
  user_config.toml        your settings: criteria, RSS feeds, companies, letter (each setting explained)
  .env                    your API keys: GEMINI_API_KEY, SERPER_API_KEY (readable by you only)
  data/                   databases and registry (created by the app)
  data/personal/          read by local models only
    profile.md            your profile
    catalog.md            projects, skills and letter sentences for the CV and the letter
    templates/CV.typ      your Typst CV
    templates/LETTER.typ  your Typst cover letter
    applications/         the CVs and letters written
  logs/                   the journal of the collections (public run information only)
```

The examples are fictitious and show every field. Settings and criteria are checked at startup: a
problem stops the program with a message that names it.

`job-watch doctor` checks what job-watch needs outside Python (Chromium, Ollama and its models, Typst, the
API keys) and says which steps can run; each step also checks what it needs before it starts.

### Local models

The local models are set in `user_config.toml`; without this section, these defaults are used:

```toml
[local_models]
match = "qwen3:8b"       # matching and CV, and the local fallback when no Gemini model answers
letter = "gemma4:12b"    # contribution of the cover letter
```

`job-watch doctor` checks that the chosen models are installed and gives the `ollama pull` command if
not. Only the defaults are tested: another model gives a warning, without blocking. The `match` model
must support reasoning ("thinking" on its Ollama page).

### From a checkout (development)

```bash
git clone https://github.com/sid-lucas/job-watch-agent.git
cd job-watch-agent
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.lock     # exact versions, pytest included
pip install -e . --no-deps           # the job-watch command, from this checkout
job-watch setup-browser
python -m pytest
```

## Usage

```bash
job-watch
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

The same steps from the command line:

```bash
job-watch collect                          # collect, score and store new offers
job-watch collect --sources rss            # one source only (rss, career_sites)
job-watch match --top 3                    # match the best offers against the profile (local)
job-watch generate --offer-id N            # CV and cover letter for one offer (local)
job-watch rescore --dry-run                # apply changed criteria to stored answers, no LLM call
job-watch registry add "NAME" URL          # add a known job list (page judge, no web search)
job-watch registry show                    # registry overview (read only)
job-watch doctor                           # what job-watch needs, and which steps can run
job-watch --help                           # every command; job-watch <command> --help: its options
```

From the checkout, for development:

```bash
python -u -m evals.check_list_agent --quick      # evaluations (real LLM calls)
python -m pytest                                 # tests (no network, no LLM, in parallel)
```

## Project structure

```
src/job_watch/             the package
  offers/                  sources, triage, criteria, score, storage (SQLite)
  list_agent/              the list agent (LangGraph), offer extraction, detail pages
  registry/                registry of the companies' job lists
  judges/                  LLM judge of career pages
  matching/                requirements of an ad, match against the profile (local models only)
  application/             CV and cover letter (local models only)
  tui/                     the terminal app (Textual)
  cli/                     the job-watch command and its subcommands
  web/                     web access: robots.txt, guarded browser session, link checks, web search
  examples/                fictitious settings, profile, catalog and Typst templates
  config.py, llm.py        technical settings, LLM chains with fallbacks
evals/                     evaluations with a real LLM (not in the package)
tests/                     unit and end-to-end tests, a local trap site (not in the package)
docs/design-notes.md       how things work and why
pyproject.toml             the package, its dependencies and the job-watch command
requirements.lock          the exact versions tested together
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
