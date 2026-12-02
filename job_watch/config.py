"""Technical settings. Personal settings are in user_config.py (see user_config.example.py)."""
from pathlib import Path
try:
    import user_config
except ModuleNotFoundError:
    raise SystemExit("Missing user_config.py: copy user_config.example.py to user_config.py and edit it.")

from user_config import (
    MIN_SCORE, MAX_DISPLAY,
    COMPANIES, PROFILE, CRITERIA, CODE_CRITERIA, KEPT_DOMAINS, RSS_FEEDS,
)
from job_watch.offers.criteria import load_settings

# Criteria of the user, validated at startup (a problem stops the program with a clear message)
SETTINGS = load_settings(PROFILE, CRITERIA, CODE_CRITERIA, KEPT_DOMAINS, RSS_FEEDS, COMPANIES)

# Paths: every data file under DATA_DIR (out of Git); personal data under PERSONAL_DIR, read and
# written by matching/ and application/ only
BASE_DIR = Path(__file__).parent.parent
DATA_DIR = BASE_DIR / "data"
PERSONAL_DIR = DATA_DIR / "personal"
DB_PATH = DATA_DIR / "offers.db"
REGISTRY_PATH = DATA_DIR / "career_sites.json"
# Gemini requests counted today per model (job_watch/quota.py): no personal data, out of Git
GEMINI_USAGE_PATH = DATA_DIR / "gemini_usage.json"
# Journal of the runs (job_watch/report.py): logs/<date>.log, public run information only, out of Git
LOG_DIR = BASE_DIR / "logs"
# Terminal app: display settings chosen in the app (theme), kept between two launches; not personal
UI_SETTINGS_PATH = DATA_DIR / "ui_settings.json"
UI_THEME_DEFAULT = "tokyo-night"
# Offers table: widest Company and Title columns (characters), cut with "…"; narrower when the
# terminal is too narrow for every column
TUI_COMPANY_WIDTH = 20
TUI_TITLE_WIDTH = 45
# Note column of the Match results (stored, blocking gaps, why an offer was not matched), cut with "…"
TUI_NOTE_WIDTH = 40
# Note column of the Collect table: where the offers of each source went (a long sentence)
TUI_SOURCE_NOTE_WIDTH = 100
# Offers tab: the preview panel (40 % of the width) is shown from this terminal width, hidden below
TUI_PREVIEW_MIN_WIDTH = 110
# Below this width for Company and Title together, the First seen column shows the relative date
# only ("2 weeks ago") to leave them more room
TUI_TEXT_MIN_WIDTH = 30

# LLM chain for public web data, the same for every task (triage, list extraction, list agent,
# criteria, page judge): tried in order, the first one is the preferred one. (provider, model, enabled).
# Free tiers only; quotas per model on the Gemini API (AI Studio, Rate limits). A daily quota spent
# skips that model for the rest of the run; a per-minute limit (requests or tokens) is waited for.
MODEL_CHAIN = [
    ("gemini", "gemini-3.5-flash-lite", True),      # 500 requests per day
    ("gemini", "gemini-3.1-flash-lite", True),      # 500 per day
    ("gemini", "gemini-3.8-flash", True),           # 20 per day
    ("gemini", "gemini-3.6-flash", True),           # 20 per day
    ("gemini", "gemini-3-flash-preview", True),     # 20 per day
    ("gemini", "gemini-4-hydrogen", True),          # 20 per day
    ("mistral", "mistral-small-latest", False),     # free tier not active
    ("ollama", "qwen3:8b", True),                   # local, last resort
]
LOCAL_PROVIDERS = {"ollama"}
# Daily request quotas of the Gemini free tier per model (AI Studio, Rate limits), shown next to the
# requests counted today (job_watch/quota.py); a model missing here is shown without a limit
GEMINI_DAILY_LIMITS = {
    "gemini-3.5-flash-lite": 500, "gemini-3.1-flash-lite": 500, "gemini-3.8-flash": 20, "gemini-3.6-flash": 20,
    "gemini-3-flash-preview": 20, "gemini-4-hydrogen": 20,
}
# Requirements of an ad (matching, brick 1): extracted once per matched offer and stored, the base of
# the matching. Public data only (the ad). Every other task keeps MODEL_CHAIN. First 3.1-flash-lite
# with the focus (measured: 88 % of the must requirements without soft skills against the larger
# model, 1 call, 500 requests a day, rarely overloaded), then the larger models as fallback (about
# 20 requests a day each), then 3.5-flash-lite (overloaded often), then the local model.
# Seconds per cloud request of this chain: the larger models answered 504 DEADLINE_EXCEEDED on long
# ads within the 30 s of the other tasks.
REQUIREMENTS_TIMEOUT = 90
REQUIREMENTS_CHAIN = [
    ("gemini", "gemini-3.1-flash-lite", True),
    ("gemini", "gemini-3.8-flash", True),
    ("gemini", "gemini-3.6-flash", True),
    ("gemini", "gemini-3-flash-preview", True),
    ("gemini", "gemini-4-hydrogen", True),
    ("gemini", "gemini-3.5-flash-lite", True),
    ("ollama", "qwen3:8b", True),
]
# Techniques of the extraction, measured with evals/check_requirements.py: only the requirements part
# of the ad (found by its headings, plus the lines about conditions such as a work permit), a second
# extraction by the next cloud model merged in code, a second pass of the same model for the
# requirements missed (both: no gain measured)
REQUIREMENTS_FOCUS = True
REQUIREMENTS_UNION = False
REQUIREMENTS_MISSED_PASS = False
# When only local models are left (every cloud model skipped for the run), at most this many offers
# are still answered by the criteria during the run; the others wait for the next run (they stay new)
LOCAL_ONLY_MAX_CRITERIA = 5
# Offers per triage call, by model ("provider:model"), else by provider, of the model that answers
# (a batch passed to the next model of the chain is split again with that model's size)
TRIAGE_BATCH_SIZE = {"gemini": 25, "mistral": 25, "ollama": 10, "default": 10}
OLLAMA_THINK = False     # qwen3 reasoning ("thinking"): slower; off by default
OLLAMA_NUM_CTX = 24576   # context size in tokens; fits a 30000-character page in 11 GB of VRAM
OLLAMA_SEED = 42         # fixed sampling seed of the local model (temperature is 0 too)

# Matching against the profile (step 2): personal data, local models only. llm.local_models() stops
# the program if this chain holds a cloud model. The profile is read only at run time, on this computer.
PROFILE_PATH = PERSONAL_DIR / "profile.md"
# Answers of the matching (quotes of the profile: personal data), never in offers.db
MATCH_DB_PATH = PERSONAL_DIR / "matching.db"
MATCH_CHAIN = [
    ("ollama", "qwen3:8b", True),
]
# Reasoning of the local model for the matching tasks (the requirements of an ad go to MODEL_CHAIN
# first: this applies to its local fallback). With structured output in the same call, qwen3 gave
# unstable lists; so one call reasons in free text, a second one puts that draft in the schema.
MATCH_THINK = True
# Limits of each local call of the matching: the stream is closed past the deadline (seconds), and
# the generated tokens are capped (reasoning included). Either one: the offer fails, the next one goes.
MATCH_TIMEOUT = 180
MATCH_DRAFT_MAX_TOKENS = 6000       # call 1/2: reasoning and free-text draft
MATCH_FORMAT_MAX_TOKENS = 3000      # call 2/2: the list in the schema
# Comparison of the requirements with the profile (brick 2): one call per offer, reasoning on
MATCH_COMPARE_TIMEOUT = 300
MATCH_COMPARE_MAX_TOKENS = 10000
# Sections of the profile that may prove a requirement, by category (names as in the profile titles,
# without number, accents or case); a category not listed accepts every section. "experience_years":
# an experience requirement with min_years. A line of another section: the verdict becomes unknown.
MATCH_SECTIONS = {
    "language": ("langues",),
    "education": ("formation",),
    "certification": ("resume",),
    "experience_years": ("resume", "experience professionnelle"),
}
# Match score (brick 3): sum(weight x value) / sum(weight), in percent
MATCH_WEIGHTS = {"must": 2, "nice": 1, "soft_skill": 0.25}     # soft_skill: whatever its kind
MATCH_VALUES = {"covered": 1, "partial": 0.5, "missing": 0, "unknown": 0.25}
# Fewer must requirements kept (quotes checked) than this: the percent is not shown as a score ("1 req.
# only"), the offer is left out of the best match of Home and sorted after the offers matched well
MATCH_MIN_REQUIREMENTS = 3
# Factor of a covered requirement by the level of the line that proves it (no level: 1.0). A must
# proved by [Cours], [En cours], "(ancien)" or "(léger)" is capped at partial; a nice one counts as Labo.
MATCH_LEVEL_VALUES = {"Pro": 1.0, "Projet": 0.8, "Labo": 0.6}
MATCH_BLOCKING_YEARS_MARGIN = 1     # min_years above the total experience + this: a blocking gap

# Application documents (step 3): personal data, local models only (MATCH_CHAIN). The model chooses
# items of the catalog by id, the code inserts their exact text into the Typst template.
TEMPLATES_DIR = PERSONAL_DIR / "templates"
CV_TEMPLATE_PATH = TEMPLATES_DIR / "CV.typ"
CATALOG_PATH = PERSONAL_DIR / "catalog.md"     # projects, skills and letter sentences: CV and letter
OLD_CATALOG_PATH = PERSONAL_DIR / "cv_catalog.md"     # its former name: refused with a clear message
APPLICATIONS_DIR = PERSONAL_DIR / "applications"     # nothing of step 3 is written elsewhere
CV_MAX_PROJECTS = 4
CV_MIN_PROJECTS = 2         # fewer to fit one page: the CV fails with its reason
CV_MIN_SKILLS_PER_CATEGORY = 2  # a category shown with fewer is completed by the code, else left out
CV_MAX_PAGES = 1
CV_CHOICE_TIMEOUT = 300
CV_CHOICE_MAX_TOKENS = 8000
# Cover letter (brick 2). Its language: everything that depends on it (template name in TEMPLATES_DIR,
# date, prompt, forbidden phrases, equivalent terms) is in application/letter_lang.py, one entry per
# language. Supported: "fr".
LETTER_LANGUAGE = "fr"
# Which data goes where: the company paragraph and the growth sentence read the ad only (public
# data): cloud first, local fallback. The contribution reads the catalog (personal data): local models
# only, checked by llm.local_models() as MATCH_CHAIN (a cloud model stops the program).
# Public texts: the larger models first (one call per letter, their small daily quota is enough), then
# the lite ones, then the local fallback; LETTER_PUBLIC_TIMEOUT seconds per cloud model, then the next.
# 3-flash-preview first: the only one that answered every time in the real tests (3.8 and 3.6: 503/504).
LETTER_PUBLIC_CHAIN = [
    ("gemini", "gemini-3-flash-preview", True),
    ("gemini", "gemini-3.8-flash", True),
    ("gemini", "gemini-3.6-flash", True),
    ("gemini", "gemini-4-hydrogen", True),
    ("gemini", "gemini-3.1-flash-lite", True),
    ("gemini", "gemini-3.5-flash-lite", True),
    ("ollama", "qwen3:8b", True),
]
LETTER_PUBLIC_TIMEOUT = 30
# The contribution: the local model chooses and ranks the "lettre" sentences of the catalog (their
# exact text is inserted by the code), then writes one bridge sentence. Its reasoning failed every
# time on gemma4: off.
LETTER_LOCAL_CHAIN = [("ollama", "gemma4:12b", True)]
LETTER_LOCAL_THINK = False
LETTER_MIN_SENTENCES = 2        # fewer "lettre" entries in the catalog: the program stops and says what to fill
LETTER_MAX_SENTENCES = 3
LETTER_BRIDGE_MAX_WORDS = 30
# Words of each public text (min, max), accepted LETTER_WORDS_TOLERANCE words outside; the growth text is one sentence
LETTER_WORDS = {"COMPANY_PARAGRAPH": (40, 60), "GROWTH_SENTENCE": (6, 30)}
LETTER_WORDS_TOLERANCE = 5
LETTER_MAX_SENTENCE_WORDS = 35  # public texts: a longer sentence is refused
LETTER_MAX_RETRIES = 2      # new calls after texts refused by the checks; then a visible hole in the letter
LETTER_RETRY_TEMPERATURE = 0.5  # temperature of those new calls (a new seed each), else the same answer comes back
# One page: more than LETTER_MAX_PAGES, the chosen sentence ranked last is taken out (down to
# LETTER_MIN_SENTENCES), then the public texts are asked again with budgets times LETTER_SHRINK, at
# most LETTER_PAGE_RETRIES times; then the letter fails.
LETTER_MAX_PAGES = 1
LETTER_PAGE_RETRIES = 2
LETTER_SHRINK = 0.85
LETTER_TIMEOUT = 300        # local calls
# Local calls of the letter (choice, bridge sentence, fallback of the public texts): their own context
# size (11 GB of VRAM; the matching keeps OLLAMA_NUM_CTX), and the tokens they may generate.
LETTER_LOCAL_NUM_CTX = 8192
LETTER_LOCAL_MAX_TOKENS = 3000          # generated at most by a call with reasoning
LETTER_LOCAL_MAX_TOKENS_NO_THINK = 800  # by a call without reasoning
LETTER_AD_MAX_CHARS = 12000     # text of the ad given to the models
# No invention: a named tool or technology in a text must be in the sources of that text. Named:
# the names of this list, and every word shaped like a tool name (a capital inside the word, 2+
# capitals, a letter then a digit: PyTorch, AWS, S3), except LETTER_TERM_EXCEPTIONS. Generic words
# (security, network, detection) are not checked. Plurals and the equivalences of the language
# (IA = AI) count as the same term.
LETTER_TECH_TERMS = ["Python", "Java", "JavaScript", "TypeScript", "Rust", "Kotlin", "Scala", "Bash", "PowerShell",
                     "Linux", "Windows", "Docker", "Kubernetes", "Terraform", "Ansible", "Jenkins", "Git", "Kafka",
                     "Spark", "React", "Angular", "Django", "Flask", "Splunk", "Wazuh", "Suricata", "Elasticsearch",
                     "Grafana", "Prometheus", "Azure", "Oracle", "Salesforce", "Jira", "Wireshark", "Nmap", "Pandas",
                     "TensorFlow", "PyTorch"]
LETTER_TERM_EXCEPTIONS = ["IA", "AI", "IT", "CV", "RH", "HR", "SA", "AG", "CH", "PME"]
# Typst CLI (a snap install reads and writes only non-hidden folders of the home directory)
TYPST_BIN = "typst"
TYPST_TIMEOUT = 120

# Web access
USER_AGENT = "job-watch/0.1 (personal job search project)"
MAX_PAGE_CHARS = 8000   # page text is truncated to this size
# List agent budgets, enforced in code (the agent's own stop reason is not trusted)
AGENT_MAX_LLM_CALLS = 50                  # agent turns per job list (UBS, 13 pages: about 30)
AGENT_MAX_CLICKS_WITHOUT_NEW_CONTENT = 3  # consecutive pagination clicks that bring no line never seen
MAX_DETAIL_PAGES = 20   # offer pages opened per career-site run (detail phase)
# Links of active offers checked at each collection, the ones checked the longest ago (matching/links.py)
LINK_CHECK_PER_RUN = 15
MISSING_DETAILS_PER_RUN = 10   # offers without ad text whose page is opened again at each collection
MISSING_DETAILS_TRIES = 3      # tries of a page refused before the collection stops trying (the app still can)
DETAIL_PAUSE_SECONDS = 2     # pause between two offer pages, out of politeness to the site
DETAIL_MAX_CHARS = 20000     # raw text kept per offer page (detail extraction, then the ad text of the offer)
ROBOTS_TIMEOUT = 10     # seconds

# Domains never fetched, whatever their robots.txt says (terms of use forbid automated access)
BLOCKED_DOMAINS = ["jobs.ch", "jobup.ch", "jobscout24.ch", "linkedin.com", "indeed.com"]

# Domains never accepted as the website of a company (Add a company): encyclopedias, social networks,
# job boards, shops and resellers, media. A proposal on one of them keeps the company, without a website
NOT_COMPANY_SITES = [
    "wikipedia.org", "wikidata.org", "linkedin.com", "facebook.com", "instagram.com", "youtube.com", "x.com",
    "twitter.com", "tiktok.com", "indeed.com", "jobs.ch", "jobup.ch", "jobscout24.ch", "glassdoor.com",
    "glassdoor.ch", "kununu.com", "galaxus.ch", "digitec.ch", "nettoshop.ch", "brack.ch", "amazon.com",
    "amazon.de", "ebay.com", "ebay.ch", "ricardo.ch", "manor.ch", "zalando.ch", "moneyhouse.ch", "zefix.ch",
    "bloomberg.com", "reuters.com", "crunchbase.com",
]
