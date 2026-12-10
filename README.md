# job-watch

![Tests](https://github.com/sid-lucas/job-watch-agent/actions/workflows/tests.yml/badge.svg)

An LLM agent that collects job offers, sorts them by the user's preferences, and helps prepare applications.

The user defines the target companies, the criteria and a profile. job-watch reads the career pages, scores each offer against the criteria, computes a match with the profile, and drafts a CV and a cover letter adapted to each offer. Everything is left for human review: nothing is ever applied for or sent.

Core idea: use agents for security, and secure agents.

## How it works

```
career sites + RSS -> collect -> score -> match -> CV and letter -> human review
```

- **Collect**: an agent walks each job list (pagination, "load more", cookie banners), up to a number of pages set in `settings.toml`. The code extracts the offers and stores them in SQLite. Before any LLM call, the code sets aside the offers located only in other countries and the titles with a seniority word or another excluded word, such as doctoral positions or open applications (lists in `settings.toml`). Once an ad is read, an ad written in a language not accepted in `settings.toml` is set aside without any LLM call (only German is recognised).
- **Score**: an LLM answers the criteria for each ad, with a quote from the ad. The code checks the quote and computes the score.
- **Match**: a local model compares the ad's requirements with the profile. The code computes the percent from the requirements covered and the fit of the role (its class against `[roles]` of `criteria.toml`, given by the extraction, and the words of `[signals]`), and the label from the conditions of the ad (role class, years of experience, degree, seniority, required languages).
- **Generate**: a local model picks entries from the user's catalog; the code inserts their exact text into Typst templates. An LLM also writes a few short sentences of the letter, checked by the code.

## Security

- The LLM only acts through tools, and the limits are in the code: allowed domains, robots.txt, step budgets, no clicks on apply or login buttons, every output validated.
- Web pages are treated as data, never as instructions. A local trap site tests this.
- Personal files (profile, catalog, CV, letters) are only read by local models (Ollama). Gemini gets public data (ads, job lists), plus the criteria and the short `profile` text of `criteria.toml`.
- No keys or personal files in the repository: they live in `~/job-watch/`.

## Install

Requirements: Python 3.14, pipx, [Ollama](https://ollama.com), [Typst](https://typst.app), a Gemini API key, and optionally a Serper API key (to add companies from the app).

```bash
pipx install git+https://github.com/sid-lucas/job-watch-agent@v3.2
job-watch init
job-watch setup-browser
```

`init` creates `~/job-watch/` with example files to fill in. API keys go in `~/job-watch/.env`.

Optional paid relay: with `KIE_API_KEY` in `.env` and `[kie] daily_budget_usd` above 0 in `settings.toml`, Kie (kie.ai, Gemini 3.8 Flash, then 3.6 Flash) answers once every free Gemini model is out for the run, up to that daily budget (public data only).

Choose a local model with reasoning ("thinking") that fits the memory of the graphics card, download it with `ollama pull`, and set it in `~/job-watch/settings.toml`:

```toml
[local_models]
default = "gemma4:12b"    # about 9 GB of video memory
```

If Ollama does not run at its default address, set `OLLAMA_HOST` in `~/job-watch/.env`.

`job-watch doctor` lists what is still missing.

## Usage

Files to fill in, all in `~/job-watch/`:

- `settings.toml`: general settings (minimum score, collection, local model, labels, letter).
- `criteria.toml`: what to look for (criteria, RSS feeds, companies).

A former `user_config.toml` is split into these two files by `job-watch init` (a copy is kept).
- `data/personal/profile.md`: the profile, used for the match. The more precise it is, the better the match. Keep the sections of the example.
- `data/personal/catalog.md`: projects, skills and sentences, used to generate the CV and the letter.
- `data/personal/templates/`: the CV and letter templates, in Typst. Keep the format of the examples, including the `{{...}}` tags.

`data/ui_settings.json` is written by the app only: theme, Offers display options and the start of the last visit, Collect sources and companies ticked.

```bash
job-watch
```

A terminal app with five tabs: Home, Offers, Collect, Match, Generate. Keys are shown at the bottom of the screen, `[?]` explains them, `[CTRL+P]` opens the settings. The same letter does the same thing everywhere: `[r]` runs the task of the tab, `[x]` stops it, `[h]` hides an offer. Companies to follow are added in Collect with `[n]`. In Offers, `[/]` searches and `[f]` opens the Display panel: a view (To apply, New, All), the offers per company (the best 1, 2 or 3, or all), the labels shown and other filters, kept between launches with the sort (a click on a column header). The line above the table says how many offers the best per company hide: All shows them. `[p]` shows or hides the preview of the selected offer at the right (from 110 columns). `[c]` checks the links of the ticked, displayed or all kept offers: those no longer online become Closed. An offer marked `↻` has a match made on another profile or other requirements: `[R]` in Match does it again.

Every step is also available from the command line: `job-watch --help`.

A list of companies is imported with `job-watch registry import FILE` (one per line, `Name` or `Name | URL`; `--dry-run` shows the cost first).

## Development

```bash
git clone https://github.com/sid-lucas/job-watch-agent.git
cd job-watch-agent
python -m venv .venv
echo 'export JOB_WATCH_HOME="$HOME/job-watch-dev"' >> .venv/bin/activate
source .venv/bin/activate
pip install -r requirements.lock
pip install -e . --no-deps
job-watch setup-browser
python -m pytest
```

With the virtual environment active, the development version uses `~/job-watch-dev/`; the version installed with pipx keeps `~/job-watch/`.

Evaluations with a real LLM are in `evals/`. Design details: [docs/design-notes.md](docs/design-notes.md).

## Limitations

- Some sites block bots in robots.txt; their offers are skipped.
- Some job lists are not found automatically.
- LLM answers can be wrong: a quote may exist without really supporting the answer.
- The cover letter is in French only.

## License

MIT