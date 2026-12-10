"""Technical settings. Personal settings are in settings.toml and criteria.toml (examples/ of the package), read
here once and given under the same names as the technical ones (config.MIN_SCORE, config.SETTINGS...).
Every file of the user is in the job-watch folder (paths.py: ~/job-watch/ or $JOB_WATCH_HOME)."""
from dotenv import load_dotenv

from job_watch.paths import DATA_DIR, ENV_FILE, EXAMPLES_DIR, HOME, LOG_DIR  # noqa: F401
from job_watch.user_settings import config_files, load_user_config

# Personal settings, validated at startup (a problem stops the program with a clear message); CONFIG_FILES:
# the files read (settings.toml and criteria.toml, or the former user_config.toml alone)
USER, SETTINGS = load_user_config()
CONFIG_FILES = config_files(HOME)
# API keys: the .env of the job-watch folder only (never one found elsewhere); a variable already set
# in the environment wins
load_dotenv(ENV_FILE)
MIN_SCORE, MAX_DISPLAY = USER.min_score, USER.max_display
# Local models (settings.toml, [local_models]: one default model, optionally another one per task):
# the matching, the CV and the local fallback of the chains on public data; the contribution of the letter
LOCAL_MODEL, LETTER_LOCAL_MODEL = USER.local_models.model("match"), USER.local_models.model("letter")

# Paths: every data file under DATA_DIR (HOME/data); personal data under PERSONAL_DIR, read and
# written by matching/ and application/ only
PERSONAL_DIR = DATA_DIR / "personal"
DB_PATH = DATA_DIR / "offers.db"
REGISTRY_PATH = DATA_DIR / "career_sites.json"
# Gemini requests counted today per model (job_watch/quota.py): no personal data, out of Git
GEMINI_USAGE_PATH = DATA_DIR / "gemini_usage.json"
# Journal of the runs (job_watch/report.py): LOG_DIR (HOME/logs)/<date>.log, public run information only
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

# LLM chain for public web data, the same for every task (triage, list extraction, list agent,
# criteria, page judge): tried in order, the first one is the preferred one. (provider, model, enabled).
# Free tiers only; quotas per model on the Gemini API (AI Studio, Rate limits). A daily quota spent
# skips that model for the rest of the run; a per-minute limit (requests or tokens) is waited for.
PUBLIC_CHAIN = [
    ("gemini", "gemini-3.5-flash-lite", True),      # 500 requests per day
    ("gemini", "gemini-3.1-flash-lite", True),      # 500 per day
    ("gemini", "gemini-3.8-flash", True),           # 20 per day
    ("gemini", "gemini-3.6-flash", True),           # 20 per day
    ("gemini", "gemini-3-flash-preview", True),     # 20 per day
    ("gemini", "gemini-4-hydrogen", True),          # 20 per day
    ("kie", "gemini-3-8-flash", True),              # paid relay: only once every free model is out (KIE_*)
    ("kie", "gemini-3-6-flash", True),              # paid relay: when Kie 3.8 Flash is unavailable
    ("ollama", LOCAL_MODEL, True),                  # local, last resort
]
LOCAL_PROVIDERS = {"ollama"}
# Kie (kie.ai): a paid relay of Gemini 3.8 Flash, then 3.6 Flash when 3.8 is unavailable (OpenAI-compatible
# endpoint, one per model, structured output by function calling). Used for public data only (PUBLIC_CHAIN), and only once every free Gemini model is out for the
# run (daily quota, billing, key refused, overload cap); its answers are cloud answers, never redone. Off
# without KIE_API_KEY (.env) or with [kie] daily_budget_usd = 0 (settings.toml). Prices in USD per million
# tokens, as listed by Kie (2026-12, with a promotion until 2026-12-31): the spend of today, counted from the
# tokens of each answer, is kept in KIE_USAGE_PATH (no content) and stops Kie at the daily budget (shared by
# both models, same prices)
KIE_BASE_URLS = {"gemini-3-8-flash": "https://api.kie.ai/gemini-3-8-flash-openai/v1",
                 "gemini-3-6-flash": "https://api.kie.ai/gemini-3-6-flash-openai/v1"}
KIE_PRICE_IN_USD = 0.225
KIE_PRICE_OUT_USD = 1.125
KIE_TIMEOUT = 60                # seconds per request
# Kie unavailable (maintenance 455, a 5xx code, a paused channel): new attempts after these waits (within the
# overload budget of the company), then that Kie model is out for the run and the next one is tried
KIE_UNAVAILABLE_WAITS = (10, 30)    # seconds
KIE_DAILY_BUDGET_USD = USER.kie.daily_budget_usd
KIE_USAGE_PATH = DATA_DIR / "kie_usage.json"
# Daily request quotas of the Gemini free tier per model (AI Studio, Rate limits), shown next to the
# requests counted today (job_watch/quota.py); a model missing here is shown without a limit
GEMINI_DAILY_LIMITS = {
    "gemini-3.5-flash-lite": 500, "gemini-3.1-flash-lite": 500, "gemini-3.8-flash": 20, "gemini-3.6-flash": 20,
    "gemini-3-flash-preview": 20, "gemini-4-hydrogen": 20,
}
# Requests per minute of the Gemini free tier per model (AI Studio, Rate limits): during an import or a
# collection (llm.paced), the requests to one model are spaced by 60 / its limit seconds, so that the
# limit per minute is not reached; a model missing here gets GEMINI_MINUTE_DEFAULT (the lowest one seen)
GEMINI_MINUTE_LIMITS = {"gemini-3.5-flash-lite": 15, "gemini-3.1-flash-lite": 15, "gemini-3-flash-preview": 5}
GEMINI_MINUTE_DEFAULT = 5
# Requirements of an ad (matching, brick 1): extracted once per matched offer and stored, the base of
# the matching. Public data only (the ad). Every other task keeps PUBLIC_CHAIN. First 3.1-flash-lite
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
    ("ollama", LOCAL_MODEL, True),
]
# Techniques of the extraction, measured with evals/check_requirements.py: only the requirements part
# of the ad (found by its headings, plus the lines about conditions such as a work permit), a second
# extraction by the next cloud model merged in code, a second pass of the same model for the
# requirements missed (both: no gain measured)
REQUIREMENTS_FOCUS = True
REQUIREMENTS_UNION = False
REQUIREMENTS_MISSED_PASS = False
# Local models measured good enough to replace Gemini for a time on the decisions about public data (list
# agent, extraction, triage, criteria), when the user allows it (llm.decision_models). Any other one is
# never used for them: a user may have a weak model. Their results stay provisional (offers/provisional.py)
MEASURED_LOCAL_MODELS = ("gemma4:12b",)
# Offers judged by a local model that a collection gives to Gemini again, at most
LOCAL_REDO_PER_RUN = 50
# Offers per triage call, by model ("provider:model"), else by provider, of the model that answers
# (a batch passed to the next model of the chain is split again with that model's size)
TRIAGE_BATCH_SIZE = {"gemini": 25, "ollama": 10, "default": 10}
# Listing titles per criteria call of a Gemini model (offers/ask_criteria.py); a local model gets one per call
CRITERIA_BATCH_SIZE = 10
# Reasoning ("thinking") of a local model, per local chain: PUBLIC_THINK for the local fallback of
# PUBLIC_CHAIN (the default of llm._client), MATCH_THINK, LETTER_LOCAL_THINK. Slower; off by default here
PUBLIC_THINK = False
OLLAMA_NUM_CTX = 24576   # context size in tokens; fits a 30000-character page in 11 GB of VRAM
OLLAMA_SEED = 42         # fixed sampling seed of the local model (temperature is 0 too)

# Matching against the profile (step 2): personal data, local models only. llm.local_models() stops
# the program if this chain holds a cloud model. The profile is read only at run time, on this computer.
PROFILE_PATH = PERSONAL_DIR / "profile.md"
# Answers of the matching (quotes of the profile: personal data), never in offers.db
MATCH_DB_PATH = PERSONAL_DIR / "matching.db"
MATCH_CHAIN = [
    ("ollama", LOCAL_MODEL, True),
]
# Reasoning of the local model for the matching tasks (the requirements of an ad go to PUBLIC_CHAIN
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
# Sections of the profile that may prove a requirement, by category (settings.toml, [match_sections])
MATCH_SECTIONS = {category: tuple(sections) for category, sections in USER.match_sections.items()}
# Match score (brick 3): sum(weight x value) / sum(weight), in percent
MATCH_WEIGHTS = {"must": 2, "nice": 1, "soft_skill": 0.25}     # soft_skill: whatever its kind
MATCH_VALUES = {"covered": 1, "partial": 0.5, "missing": 0}     # unknown: left out of the percent
# Fewer must requirements kept (quotes checked) than this: the percent is not shown as a score ("1 req.
# only"), the offer is left out of the best match of Home and sorted after the offers matched well
MATCH_MIN_REQUIREMENTS = 3
# Factor of a covered requirement by the level of the line that proves it: its tag, the lowest of its tag and
# its marks "(ancien)", "(léger)" (settings.toml, [match_levels]). A must proved by [Cours], [En cours],
# "(ancien)" or "(léger)" is capped at partial. A line without any tag: 0 for a skill or a tool
# (MATCH_UNTAGGED_CATEGORIES), 1.0 for the others (a degree, a language)
MATCH_LEVEL_VALUES = USER.match_levels
MATCH_UNTAGGED_CATEGORIES = ("skill", "tool")
# Label of a matched offer (matching/labels.py): Apply from this percent; Check when more than this share of
# the must requirements (soft skills apart) are unknown (settings.toml, [match_labels])
MATCH_APPLY_MIN = USER.match_labels.apply_min
MATCH_UNKNOWN_MAX = USER.match_labels.unknown_max
# The match percent: the coverage of the requirements (the score above) and the fit of the role, weighted
# (settings.toml, [match_labels]). The fit of the role: ROLE_FIT of the class of its role (role_class of the
# extraction: targeted, adjacent, unknown; off_target is Not eligible), plus SIGNAL_POINTS per signal of
# criteria.toml found (whole words): a positive one in the title or the ad, a negative one in the title only;
# each kind at most SIGNAL_MAX_POINTS, kept from 0 to 100
MATCH_COVERAGE_WEIGHT = USER.match_labels.coverage_weight
MATCH_ROLE_WEIGHT = USER.match_labels.role_weight
ROLE_FIT = {"targeted": USER.match_labels.role_fit_targeted, "adjacent": USER.match_labels.role_fit_adjacent,
            "unknown": USER.match_labels.role_fit_unknown}
SIGNAL_POINTS = {"positive": 10, "negative": -15}
SIGNAL_MAX_POINTS = {"positive": 20, "negative": -30}
# Years of experience asked when the profile has fewer (matching/eligibility.py): from
# MATCH_YEARS_ASKED_NOT_ELIGIBLE asked the offer is Not eligible; from MATCH_YEARS_ASKED_LONG_SHOT at most Long
# shot; below, nothing
MATCH_YEARS_ASKED_NOT_ELIGIBLE = USER.match_labels.years_asked_not_eligible
MATCH_YEARS_ASKED_LONG_SHOT = USER.match_labels.years_asked_long_shot
# The level of the position (seniority of the extraction) that is Not eligible
MATCH_EXCLUDED_SENIORITY = tuple(USER.match_labels.excluded_seniority)
# A soft blocker (a degree above the profile, a required language the profile does not list): at most Long
# shot; Not eligible with a second one, with MATCH_YEARS_ASKED_LONG_SHOT or more years asked above the profile,
# or under MATCH_LONG_SHOT_MIN (matching/eligibility.py)
MATCH_LONG_SHOT_MIN = USER.match_labels.long_shot_min
# Several years of experience required without a number (experience_vague of the extraction): as many years asked
MATCH_VAGUE_YEARS = USER.match_labels.vague_years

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
LETTER_LANGUAGE = USER.letter.language     # settings.toml, [letter]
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
    ("ollama", LOCAL_MODEL, True),
]
LETTER_PUBLIC_TIMEOUT = 30
# The contribution: the local model chooses and ranks the "lettre" sentences of the catalog (their
# exact text is inserted by the code), then writes one bridge sentence. Its reasoning failed every
# time on gemma4: off.
LETTER_LOCAL_CHAIN = [("ollama", LETTER_LOCAL_MODEL, True)]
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
# No invention: the named tools of the letter (settings.toml, [letter])
LETTER_TECH_TERMS = USER.letter.tech_terms
LETTER_TERM_EXCEPTIONS = USER.letter.term_exceptions
# Typst CLI (a snap install reads and writes only non-hidden folders of the home directory)
TYPST_BIN = USER.tools.typst     # settings.toml, [tools]
TYPST_TIMEOUT = 120

# Web access
USER_AGENT = "job-watch/0.1 (personal job search project)"
MAX_PAGE_CHARS = 8000   # page text is truncated to this size
# List agent budgets, enforced in code (the agent's own stop reason is not trusted)
AGENT_MAX_LLM_CALLS = 50                  # agent turns per job list (UBS, 13 pages: about 30)
AGENT_MAX_CLICKS_WITHOUT_NEW_CONTENT = 3  # consecutive pagination clicks that bring no line never seen
MAX_DETAIL_PAGES = 20   # offer pages opened per career-site run (detail phase)
# A company whose list was read completely, with no offer left for later, or failed because of the site, less
# than this many hours ago is skipped by a collection (offers/career_sites.companies_to_read): a stopped collection
# goes on where it stopped; 3 failures of the site in a row set it aside (listed.SET_ASIDE_AFTER). job-watch
# collect --all, or [R] in the Collect tab, reads every list again (settings.toml, [collect])
COLLECT_SKIP_HOURS = USER.collect.reread_hours
# A company whose robots.txt or start page is behind a Cloudflare challenge is put aside this many days (never
# solved, never waited for); [R] or --all reads it. 3 challenges in a row set it aside, to check by hand
CHALLENGE_PAUSE_DAYS = 7
# When only the local model is left, a collection goes on with it (settings.toml, [collect]); else it stops after
# the current company. job-watch collect --continue-local does it for one run.
CONTINUE_LOCAL = USER.collect.continue_local
# Pre-filter of the listed offers by the code, before any LLM call (offers/prefilter.py; settings.toml, [collect]):
# the location names another country than these, or the title holds one of these words. Empty: no filter.
COLLECT_COUNTRIES = USER.collect.countries
SENIORITY_WORDS = USER.collect.seniority_words
EXCLUDE_TITLE_WORDS = USER.collect.exclude_title_words
AD_LANGUAGES = USER.collect.ad_languages      # languages accepted for the text of an ad (only German is recognised)
LIST_MAX_PAGES = USER.collect.max_pages   # pages read at most per job list: past it, the reading is not complete
# Links of active offers checked at each collection, the ones checked the longest ago (matching/links.py)
LINK_CHECK_PER_RUN = 15
MISSING_DETAILS_PER_RUN = 10   # offers without ad text whose page is opened again at each collection
MISSING_DETAILS_TRIES = 3      # tries of a page refused before the collection stops trying (the app still can)
DETAIL_PAUSE_SECONDS = 2     # pause between two offer pages, out of politeness to the site
DETAIL_MAX_CHARS = 20000     # raw text kept per offer page (detail extraction, then the ad text of the offer)
ROBOTS_TIMEOUT = 10     # seconds
# robots.txt read successfully, kept per site for this long, shared by every run (web/access.py): public data
ROBOTS_CACHE_PATH = DATA_DIR / "robots_cache.json"
ROBOTS_CACHE_HOURS = 24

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
