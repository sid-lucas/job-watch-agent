# job-watch

![Tests](https://github.com/sid-lucas/job-watch-agent/actions/workflows/tests.yml/badge.svg)

An LLM agent that watches IT job offers in Switzerland and helps me apply.

It reads the career pages of companies I follow, scores each offer against my criteria, compares the best ones with my profile, and drafts a CV and a cover letter that I review myself. It never applies or sends anything.

The idea behind it: use agents for security, and secure agents.

## How it works

```
career sites + RSS -> collect -> score -> match -> CV and letter -> my review
```

- **Collect**: an agent walks each job list (pagination, "load more", cookie banners). The code extracts the offers and stores them in SQLite.
- **Score**: an LLM answers my criteria for each ad, with a quote from the ad. The code checks the quote and computes the score.
- **Match**: a local model compares the ad's requirements with my profile.
- **Generate**: a local model picks entries from my own catalog; the code inserts their exact text into Typst templates.

## Security

- The LLM only acts through tools, and the limits are in the code: allowed domains, robots.txt, step budgets, no clicks on apply or login buttons, every output validated.
- Web pages are treated as data, never as instructions. A local trap site tests this.
- My personal data (profile, CV, letters) is only read by local models (Ollama). Only public data (ads, job lists) goes to Gemini.
- No keys or personal files in the repository: they live in `~/job-watch/`.

## Install

You need Python 3.14, [Ollama](https://ollama.com), [Typst](https://typst.app), a Gemini API key, and optionally a Serper API key (to add companies from the app).

```bash
pipx install git+https://github.com/sid-lucas/job-watch-agent@v3.2
ollama pull gemma4:12b
job-watch init
job-watch setup-browser
job-watch doctor
```

`init` creates `~/job-watch/` with example files to fill in (settings, keys, profile, catalog, templates). `doctor` tells you what is still missing.

The local model can be changed in `user_config.toml`, depending on your machine.

## Use

```bash
job-watch
```

A terminal app with five tabs: Home, Offers, Collect, Match, Generate. Keys are shown on screen; `[CTRL+P]` opens the settings.

Everything also works from the command line: `job-watch --help`.

## Development

```bash
git clone https://github.com/sid-lucas/job-watch-agent.git
cd job-watch-agent
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.lock
pip install -e . --no-deps
python -m pytest
```

Evaluations with a real LLM are in `evals/`. Design details: [docs/design-notes.md](docs/design-notes.md).

## Limitations

- Some sites block bots in robots.txt; their offers are skipped.
- Some job lists are not found automatically.
- LLM answers can be wrong: a quote may exist without really supporting the answer.
- The cover letter is in French only.

## License

MIT