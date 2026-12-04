# job-watch

![Tests](https://github.com/sid-lucas/job-watch-agent/actions/workflows/tests.yml/badge.svg)

An LLM agent that collects job offers, sorts them by the user's preferences, and helps prepare applications.

The user defines the target companies, the criteria and a profile. job-watch reads the career pages, scores each offer against the criteria, computes a match with the profile, and drafts a CV and a cover letter adapted to each offer. Everything is left for human review: nothing is ever applied for or sent.

Core idea: use agents for security, and secure agents.

## How it works

```
career sites + RSS -> collect -> score -> match -> CV and letter -> human review
```

- **Collect**: an agent walks each job list (pagination, "load more", cookie banners). The code extracts the offers and stores them in SQLite.
- **Score**: an LLM answers the criteria for each ad, with a quote from the ad. The code checks the quote and computes the score.
- **Match**: a local model compares the ad's requirements with the profile.
- **Generate**: a local model picks entries from the user's catalog; the code inserts their exact text into Typst templates. An LLM also writes a few short sentences of the letter, checked by the code.

## Security

- The LLM only acts through tools, and the limits are in the code: allowed domains, robots.txt, step budgets, no clicks on apply or login buttons, every output validated.
- Web pages are treated as data, never as instructions. A local trap site tests this.
- Personal files (profile, catalog, CV, letters) are only read by local models (Ollama). Gemini gets public data (ads, job lists), plus the criteria and the short `profile` text of `user_config.toml`.
- No keys or personal files in the repository: they live in `~/job-watch/`.

## Install

Requirements: Python 3.14, pipx, [Ollama](https://ollama.com), [Typst](https://typst.app), a Gemini API key, and optionally a Serper API key (to add companies from the app).

```bash
pipx install git+https://github.com/sid-lucas/job-watch-agent@v3.2
ollama pull gemma4:12b
job-watch init
job-watch setup-browser
job-watch doctor
```

`init` creates `~/job-watch/` with example files to fill in: settings and criteria, keys, profile, catalog, templates. `doctor` lists what is still missing.

**Local model.** Ollama is a separate program: install it from [ollama.com/download](https://ollama.com/download) and keep it running. One model, `gemma4:12b`, does all the local work (matching, CV, letter). It is an 8 GB download and uses about 9 GB of video memory: a graphics card with 11 GB or more is recommended. With less, Ollama runs part of the model on the processor, which is much slower, and long calls can reach their time limit.

To use another model, download it with `ollama pull` and change one setting in `~/job-watch/user_config.toml`:

```toml
[local_models]
default = "qwen3:8b"       # lighter: 5 GB download, faster, less accurate
# letter = "gemma4:12b"    # optional: another model for one task (match, letter)
```

## Usage

```bash
job-watch
```

A terminal app with five tabs: Home, Offers, Collect, Match, Generate. Keys are shown on screen; `[CTRL+P]` opens the settings.

Every step is also available from the command line: `job-watch --help`.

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