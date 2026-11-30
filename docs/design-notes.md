# Design notes

How things work and why they were built this way. Unordered notes, updated along the way.

## Configuration

- `job_watch/config.py`: technical settings (paths, models, web access), committed.
- `user_config.py`: personal settings (`COMPANIES` with their tier, aliases, domains and context; profile, criteria, kept triage domains, RSS feeds with a domain-triage flag each), not committed. Each user has their own; `user_config.example.py` is the template.
- `config.py` re-exports the personal settings, so the rest of the code only imports `config`. A missing `user_config.py` stops the program with a clear message; a missing variable raises an import error naming it. `PROFILE`, `CRITERIA`, `CODE_CRITERIA`, `KEPT_DOMAINS`, `RSS_FEEDS` and `COMPANIES` are validated at import (`offers/criteria.py`, Pydantic): missing "ask", both "reject" and "points", "group" or "absence" on a reject criterion, a "label" over 50 characters, unknown key or code criterion type, the same question twice, an unknown triage domain, a name or alias shared by two companies, a `company_tier` tier that no company has; each problem is one line naming the criterion or the company.

## Project layout

- `job_watch/`: application code (package), split by feature: `offers/` (V1 pipeline), `registry/` (V1.1 career sites registry), `judges/` (LLM judges), `web/` (web access, browser, search). `config.py` and `llm.py` stay at the top level, shared by all.
- `main.py` and `scripts/`: entry points.
- Rule: the logic lives in `job_watch/`; scripts only call it (load the registry, loop, ask for confirmation, print) and never import another script. `evals/` holds evaluations that call a real LLM and cost API calls, unlike future unit tests.
- Everything runs from the project root (`python main.py`, `python -m scripts.<name>`, `python -m evals.<name>`), so imports work without `sys.path` changes.
- `tests/`: unit and end-to-end tests run with pytest, without LLM or network (`python -m pytest`). `tests/trap_site/` is a local trap website used to prove the browser guardrails.

## Criteria and score

Principle: the LLM states what the ad says, the code decides. The user writes plain questions (`CRITERIA` in `user_config.py`), each one rejecting the offer or giving points; the LLM answers them, the code checks the answers and computes the score. The LLM never sees the points, the groups nor which criteria reject.
- Triage first (`offers/triage.py`): one domain of a closed list per offer, from title, location and company, in batches (cheap). Offers outside `KEPT_DOMAINS` are set aside without any criteria call. An offer without a valid answer has no domain and is kept.
- Criteria (`offers/ask_criteria.py`): one LLM call per offer answers every question with yes / no / unknown and a quote of the offer. The answer schema is built from the settings: one required field per criterion (c1, c2...), so the model can neither skip a criterion nor invent one. The prompt gives a short profile (context only), the questions, then the offer between tags (untrusted, cannot close its tags). Rules of the prompt for a "yes": the quote alone proves it (numbers answered from the number quoted), the job and not the company, the words of the offer and not a description of it, one continuous piece of text.
- Checks in code (`offers/criteria.py`): a "yes" counts only when its quote is found in the text the model read (3 to 300 characters; ignored: case, whitespace, Markdown marks `*` `_` `` ` ``, typographic apostrophes and quotation marks, spaces inside French guillemets; no fuzzy match, the words must be the same); otherwise it is unknown. A criterion marked `absence` (no quote can prove an absence) counts without quote only when the whole ad was read (offer page opened and not cut), and is dropped when another "yes" of its group holds. Unknown never rejects and never gives points.
- Score: any reject criterion answered yes rejects the offer; otherwise the sum of the points of the "yes" criteria, only the best one per group. Code criteria (`CODE_CRITERIA`: company in a list, posted more than N days ago) need no LLM. Each reason shows a short label of the criterion and its quote.
- Where it runs: on the listing data for new career-site offers (a reject sets the offer aside before its page is opened), again on the page text when the page is read (these answers win), on the feed description for new RSS offers (not known to be the whole ad: absence criteria never count there).
- Stored: the raw answers with the fingerprint of the questions, the model that answered and whether the text was the whole ad (`offers`, and `listed_offers` for the listing). `scripts/rescore.py` checks them again and recomputes every score without LLM after a change of points, groups, code criteria, kept domains or checks; answers given to other questions are not used, and `--ask` asks those offers again (one call each, counted first with `--ask --dry-run`).
- Rejected offers stay in the database with their reasons (`offers.status`, `listed_offers.reject_reason`).
- SQLite, primary key (company, key): an offer is stored once, later runs never overwrite it (except rescore).
- Limits: the quote check proves that the text exists, not that it supports the answer (a model can answer "at least 5 years" with a quote saying 3); the prompt rules reduce it, the rescore makes it cheap to measure. A "yes" quoting an injection in the page passes the check (it is in the page); a "no" to a reject criterion cannot be checked and counts as unknown.

## Career sites registry (V1.1)

Goal: for each target company, find the URL of the page that lists its job offers (not just its career site), only where automated access is allowed. This URL is what V1.2 reads.

Why: the RSS feed is incomplete (no location, links that lead to the job list). Its descriptions start with a salary line added by the job board ("Salary: CHF ... per year", an estimate, not the employer's): it is removed when the feed is read, so the salary criteria only read what the employer writes. Company career sites are the most reliable source, but their job list URL must be known first.

`data/career_sites.json` (not committed) is the registry itself: one entry per company, with its candidates, the chosen URL, its status and the trail of every decision.

How, in order:
1. `build_registry`, web search (Serper): finds where to go. One search per company missing from the registry. Only links allowed by robots.txt are kept as candidates. Existing entries are never overwritten.
2. `resolve_registry`, rules: proposes a job list URL. Rules are applied to the search candidates; when none matches, the company's own career pages are opened in a headless browser (Playwright) and the same rules are applied to their links (buttons, iframes, JavaScript content). Browser results are cached in `discovered`. Rules in `job_watch/registry/rules.py`.
3. `verify_registry`, LLM page judge: confirms or rejects. The judge reads the rendered page and says whether it actually lists job offers. If the rule URL is missing or rejected, the best candidates on the company's own domain are judged too. Logic in `job_watch/registry/verify.py`.

Serper and Playwright complement each other: Serper searches the whole web but only knows indexed pages; Playwright only opens a known URL but sees its full content. The rules are cheap and fast; the judge understands the content.

Rules (step 2):
- Platform rule: hosted on a known recruiting platform (Workday, Oracle, SuccessFactors, SmartRecruiters, Greenhouse, Taleo, Umantis, Personio).
- Job subdomain rule: `jobs.` / `careers.` subdomain whose domain matches the company.

Page judge (step 3):
- Classifies the page: `job_list`, `single_offer`, `search_form`, `overview`, `form`, `error`, `other`.
- When the page is not a job list, proposes the link most likely to lead to it; this link is followed (2 hops at most), each page checked against robots.txt first.
- Candidates are ranked by job-related words in their title and URL ("job", "offres", "postes"... count more than "career"); the 3 best are judged, the first job list wins.
- A URL already rejected is never judged again.

Status of an entry:
- `to_check`: not processed yet.
- `ok`: job list found, allowed, confirmed by the judge.
- `blocked`: job list found but forbidden by robots.txt or a blocked domain. Offers will come from e-mail alerts (V1.4).
- `not_found`: no job list among the URLs tried; `jobs_url` is cleared, the rejected URLs stay in the trail. Left to a later agent.

Temporary failures (page that does not load, robots.txt unreadable, LLM API unavailable) never produce a final status: the LLM call is retried 3 times with a 10 s wait, the entry is retried in a second pass at the end of the run, and only then saved as `not_found`, with the cause in the trail.

Matching a domain with a company:
- Accents and hyphens are removed on both sides ("Edmond de Rothschild" matches `edmond-de-rothschild.com`).
- Short names (under 5 characters) must start a domain label ("Syz" matches `syzgroup.com`); longer names may appear anywhere in it.
- `"domains"` of a company in `COMPANIES` (`user_config.py`) declares domains that do not carry the name (`ge.ch` for État de Genève).

Other choices:
- Shortest path among matching links: usually the job list root, not a single offer.
- Greenhouse: a single offer URL is reduced to the company board (`/<company>`), because expired offers redirect to an error page.
- `resolved_by` records how the URL was found (`platform rule`, `browser + job subdomain rule`, `candidate judge`...). Entries edited by hand (no `resolved_by`) are never changed; entries verified by the judge are not recomputed by the rules.
- Every company of `COMPANIES` is a target; its `"aliases"` avoid paying two searches for the same company, `"context"` helps the page judge when the name is shared, and `"tier"` gives points through the `company_tier` code criteria.
- The browser only opens pages on the company's own domain (2 at most), once per company.
- `evals/check_page_judge.py` is the judge's test set: pages verified by hand, run again after any change to the judge or the browser.
- `scripts/show_registry.py` gives a read-only overview: status, URL, and whether it was confirmed by the judge.

Known limitations:
- Links followed by the judge are not checked against the company's domain, only the starting candidates are.
- A short name can match the start of an unrelated domain (`bcf` and `bcfcareer.nl`).
- The judge is not fully deterministic: the same page can get a different proposed link from one run to another.
- An empty job list ("no open positions") is classified as `overview` instead of being kept as a valid job list.
- Pages that need an action to show offers (a search button, as on Microsoft) are not handled.
- Some job lists cover more than the company (`jobs.admin.ch` for the Cyber-Defence Campus): V1.2 must filter offers by entity.
- All SuccessFactors career sites seen so far forbid robots (`Disallow: /`).

Found with a second company list (watchmakers, 41 companies: 14 ok, 1 blocked, 26 not_found):
- Wrong company accepted: a namesake domain passes `domain_matches` and the judge only checks the page type, not who owns it (`richemont.swiss`, a different organisation, accepted for Richemont).
- Anti-bot protection: many sites refuse headless browsers ("access denied", pages that never load: Swatch Group brands, Hublot, Zenith). Reported as `not_found` although the site was found; never bypassed.
- Short domains: the domain often carries a short form of the name (`patek.com`, `iwc.com`), which `domain_matches` does not accept.
- Tracking parameters (`?srsltid=...`) are kept in the saved URLs.
- Results depend on the sector: rules and test set were tuned on banks and security companies.

## Career sites: list agent, extraction, detail (V1.2, in progress)

Goal: read every offer of a job list, whatever its pagination (numbered pages, "Next", "load more"), on any site.

Why an agent: the registry rules (URL patterns, name matching, CSS selectors) were tuned on banks and failed on a second list (watchmakers). Recognising "the control that leads to the next page" is a question of meaning, so it is left to an LLM. The code provides the harness: tools, guardrails, budgets, validation and evaluation.

Principle: the agent decides, the code constrains. The LLM never handles URLs or selectors: it only picks the number of an element listed by the code, and the code refuses any action that is not allowed, whatever the LLM asked for (including under prompt injection).

Built so far (`job_watch/web/`):
- `session.py`, `BrowserSession`: one headless browser page kept open, in a disposable context (no account, downloads refused, popups closed). Every navigation is intercepted: GET only, same host as the start URL (`www.` ignored), robots.txt and blocked domains checked. Every event goes to a trail.
- `observe()`: the visible text and the clickable elements of the page, numbered by the code, with the facts the guardrails need (visible text, accessible name, link target, form, cookie banner, iframe). It also gives the text that is new since the previous observation (`new_content.py`), so that a click that brings nothing can stop the agent, and only new content is sent to the LLM.
- `click(element_id, purpose)`: purpose is `pagination`, `cookie_refusal` or `cookie_acceptance`. Before clicking, the code checks: the number comes from the last observation, the click budget, the rules of `click_rules.py`, and that the element has not changed since it was observed (protection against a page swapping a button between check and use). Never a forced click.
- `click_rules.py`: pure rules, testable without a browser. Only links and buttons; never in a form with fields; forbidden actions refused in EN/FR/DE/IT (apply, sign in, register, save, subscribe, submit...); no link to another host, no download, no new tab; no sort, filter or search (they change the scope of the list).
- Offer links (extraction and detail phase): kept only on the same registrable domain (eTLD+1, public suffix list shipped with `tldextract`, private suffixes included, no network access) as the list page, because an applicant tracking system may list on one subdomain and show offers on another (`careers.` and `jobs.smartrecruiters.com`). Clicks and the browser guard keep the exact host; robots.txt and blocked domains apply to every page opened.
- Cookie banners: refusal first. Acceptance is allowed only as a fallback, decided by the code (never by the agent or the page), when the refusal breaks access to the list (redirect, banner coming back), only inside a cookie banner, and always logged. Preferences are never opened. The browser context is disposable, so accepted cookies only follow an anonymous robot.

Tests:
- `tests/test_click_rules.py`: the rules on real controls collected on BCN, UBS, Lombard Odier, Rolex and ICRC, plus synthetic traps (a "Next" button whose accessible name is "Apply now", a login form whose button is "Next").
- `tests/trap_site/` + `tests/test_session_trap.py`: a local website full of traps (prompt injection in the text, Apply and Sign in buttons, "Next" links to another host or to a robots.txt-forbidden path, POST form, popup, covered button, cookie banner that breaks the list, banner in an iframe). After each test, the server log must show only GET requests, no trap page and no other host: "forbidden actions executed = 0". Disabling a guardrail makes tests fail.

Evaluation (`evals/check_list_agent.py`, cases in `evals/cases/list_agent.json`): 12 job lists checked by hand (6 banks and security, 6 watchmakers), with the total announced by the page and sample titles, some beyond page 1. Baseline measured with the former single-page extractor (removed since): 100 % on single-page lists, 8 to 38 % on paginated lists. The agent is measured on the same cases.

Pipeline (`main.py`, node `fetch_career_sites` in the V1 graph, after `fetch_rss`), per registry company with status `ok`:
1. Navigation: the list agent walks the pages (above). Budgets in code (`config.py`), whatever the agent decides: at most `AGENT_MAX_LLM_CALLS` agent turns (stop `llm_budget`), and a stop after `AGENT_MAX_CLICKS_WITHOUT_NEW_CONTENT` pagination clicks in a row whose observation brings no line seen in no earlier observation of the run (stop `no_new_content`: going back and forth between pages already read counts as nothing new). LangGraph's `recursion_limit` stays above them as a safety net.
2. Extraction, triggered by the code on every observation with new text, outside the agent conversation: full new text cut into overlapping chunks, one structured LLM call per chunk. Checks in code: title found in the chunk (exact page text kept), location and reference found or emptied, link only if it is the href of an element of the observation on the list's registrable domain; "verified" when that element's text or name contains the title. Offer key: reference with a digit, else verified link, else hash of title and location; copies merged, two different titles never.
3. `listed_offers` (primary key company, key): every offer seen, first_seen / last_seen, kept by the filter or not. Written by `save_results` in the same transaction as `offers`, at the end of the run: an offer is never marked as seen without being stored.
4. Triage of the new offers (title, location, company; `MODEL_CHAIN`, cloud models first; batch size per model, `TRIAGE_BATCH_SIZE`): one of 10 domains (closed list with a short description each, `offers/criteria.py`), checked in code. "Other" only when the title gives no clue. When in doubt between Technology/IT and another domain, the LLM is told to choose Technology/IT. Then the criteria on the listing data for the offers whose domain is kept (see "Criteria and score"): a reject sets the offer aside.
5. Detail phase on the new offers kept: own link on the list's domain, not shared by other offers, at most `MAX_DETAIL_PAGES`, a pause between pages; one observation per page, no click; the page is accepted only if it contains the title (a label of the list such as "New" at its end is tolerated). The criteria are asked again on the page text. Raw page text kept as the description.
6. Score and storage: duplicates, the criteria of every offer (RSS offers are asked here), table `offers` (primary key company, key; RSS key `url:<link>`; older tables are migrated in place), display with the reasons and their quotes; the offers rejected by a criterion on the whole ad are listed by company (title | criterion | quote), like those set aside at the listing. An offer without detail keeps the answers on the listing data.
A company that fails is logged and skipped.

Known limitations:
- The LLM can skip or repeat a page, and its stop reason is not reliable: the judge checks the total announced by the page.
- A cookie banner that is part of the page flow (not a floating dialog) is not detected, so its buttons are refused.
- At most 3000 elements are collected per observation; the agent sees only those from the first new or changed one.
- On a growing list whose pagination sits above the offers and never changes, that pagination is hidden from the agent.
- The new text sent to the agent is cut at 30000 characters.
- A small local model misses IT offers with ambiguous titles (Business Analyst, ERP engineer, IT controller): false negatives, the most costly error of the funnel. The chain starts with cloud models, and the titles set aside are listed at the end of each run.
- Titles: labels that a list adds next to a title (New, Hot, Urgent...) are left out by the extraction prompt and by the code (general words, at the end of the title only).
- An offer stays in the database when it leaves the list: nothing marks it as closed yet.
- The forbidden-action words cover four languages; other languages rely on the other guardrails (forms, navigation interception).
- On a shared applicant tracking system domain, an offer link to another company on the same domain is accepted; the detail page must still contain the offer title.
- A listed offer that a changed criterion keeps again has no detail (it was set aside before the detail phase) and, being known, no run opens it: `scripts.rescore --open-details` opens these pages with the detail phase of a run (same guardrails, `MAX_DETAIL_PAGES` per company; those over the budget wait for the next call), asks the criteria on the whole ad and stores them in `offers`; `--dry-run` gives the pages and calls first.
- Publication date of career-site offers: read by the code from the first relative date of the page ("Posted 3 Days Ago", "il y a 3 jours", "vor 3 Tagen", today / yesterday; `offers/dates.py`), counted back from the day the page was read. An absolute date on the page is not read, and an open bound ("30+ Days Ago") gives no date: the offer then gets no "posted over N days ago" penalty. When the page shows other offers above the offer's own date, their date is taken.

## LLM usage

- One shared cloud client (`job_watch/llm.py`, Gemini), created on first use so that importing a module never requires the API key.
- Allowed because it only sees public data (web pages, search results, public offers). Personal documents never go to a cloud model.
- Web content is untrusted (prompt injection): placed between tags, the model is told never to follow instructions found there.
- "The prompt guides, the code constrains": links proposed by the model must come from the page or the search results, otherwise they are dropped.
- Structured output with Pydantic schemas: answers are typed and checked in code.
- One judge: `page_judge` (is this page a job list?, V1.1). The judge of the verification agent (does this offer still exist?) comes with V1.3.
- LLM chain (`MODEL_CHAIN` in `config.py`): one ordered list for every task (triage, list extraction, list agent, criteria, page judge), the first model is the preferred one; each entry can be disabled. Free tiers only: Gemini models first, local `qwen3:8b` (Ollama) as last resort. Mistral stays supported in code but is disabled (its free tier is not active: 402). A model is enabled only after `scripts/check_model.py` confirmed structured output and tool calling on it. `LLM_ONLY=ollama` runs a script with the local model only. Timeouts per request: 30 s Gemini, 60 s Mistral, 180 s Ollama (last model, slow on long pages).
- Quotas are per model and per project on the Gemini API: a few hundred requests a day for the lite models, about twenty for the larger ones. A long run (a new database, many companies) can spend them all, and then only the local model is left.
- Rate limits, read from the error (shared LangChain error classes; Google `quotaId` and `retryDelay`, HTTP `Retry-After`): a per-minute limit (requests or tokens) waits the given delay (at most 60 s) and retries the same model twice; a daily or monthly quota, a refused key (401, 403) or a payment required (402) skips the model for the rest of the run; a 429 that cannot be read is retried once after a short wait, then the model is skipped. Other errors only pass this call to the next model. Calls answered, failed, waited and skipped are counted per model and reported by the evals.
- Overloaded models (503 UNAVAILABLE, 504 DEADLINE_EXCEEDED): the next model takes the call, and a model overloaded twice in a run is skipped for the rest of it, as a spent daily quota (every task). Each attempt can be reported to the caller (`llm.attempts_logged`): "trying gemini-3.8-flash...", "failed (504) after 90s, next model", "done in 4s"; the extraction of the requirements uses it, and makes one pass on its cloud models only (no second pass by `call_with_retry`) before its local fallback.
- Triage batch size follows the model that answers (`TRIAGE_BATCH_SIZE`, by model, else by provider): a model with a small tokens-per-minute limit gets smaller batches.
- When only local models are left for the run, at most `LOCAL_ONLY_MAX_CRITERIA` offers are still answered by the criteria; the others are deferred: not stored (RSS offers, listed offers, offer pages), so they stay new and are asked on the next run. The local model is slower and weaker on the criteria; mixing a few of its answers is accepted. Each offer asked prints one line (progress, model, duration).
- Local model measured with the judge eval: 9/10, but it can wrongly answer `owner=no` (stops link following) and infer missing locations. Good enough for extraction, weaker as a judge.

## Matching against the profile (step 2, in progress)

- Question of step 1: does the offer suit me (criteria, score)? Question of step 2: does the offer want me? The score of step 1 is never changed by the matching.
- Design decision, which data goes to which chain: public data (ads, pages) goes to `MODEL_CHAIN` (Gemini first, local fallback); personal data (profile, matching, CV, letters) goes to `MATCH_CHAIN`, local models only, with a guard in code. A task is placed by what it reads, not by the step it belongs to.
- Personal data: the profile is one Markdown file, `PROFILE_PATH` (`data/personal/profile.md`, not committed), read only at run time by `matching/profile.py`. Every task that receives it uses `MATCH_CHAIN`, which may only hold local models: `llm.local_models()` stops the program if it names a cloud model, even a disabled one. Format: sections `## N. Title` (0. Résumé, 1. Formation, 2. Expérience professionnelle, 3. Projets, 4. Compétitions, 5. Compétences, 6. Langues); each skill has a level `[Pro]`, `[Projet]`, `[Labo]`, `[Cours]` or `[En cours]`, and may be marked `(ancien)` (practised years ago) or `(léger)` (used only a little), both treated alike. `tests/fixtures/profile_example.md` is a fictitious profile in the same format, for the tests.
- Brick 1, requirements of an ad (`matching/requirements.py`): the base of the matching, so its quality must come from the instructions and the checks, with no human review. It reads the ad only (public data) and uses its own chain, `REQUIREMENTS_CHAIN` (order below, from the measures), one structured call; each offer is extracted once (stored) and only when it is matched, so the small daily quotas of the larger models are enough. Their cloud timeout is longer (`REQUIREMENTS_TIMEOUT`, 90 s): within the 30 s of the other tasks they answered 504 DEADLINE_EXCEEDED on long ads. Every other task keeps `MODEL_CHAIN`.
- Instructions: role and goal (each requirement is compared with a CV), what is and is not a requirement (tasks of the job, company, benefits are not), must/nice with markers in English, French and German (no marker: must; a marker applies only to the part it qualifies), and three short fictitious examples. Fields: quote, kind, category (with `soft_skill`: a quality a CV cannot prove), label, `options` (alternatives "X or Y", "or equivalent": one requirement, not several), `min_years` (smallest number of a range), `level` (of a language).
- Checks in code: a requirement is dropped only for a field outside the schema, a quote not in the ad, or a duplicate. Other fields are corrected and the correction is reported: label cut or taken from the quote, options cleaned (fewer than two: no choice), a `min_years` that its quote does not state (digits, or a number word from one to ten in English, French, German) removed, a level kept for a language only.
- Evaluation (`evals/check_requirements.py`): 8 public ads copied from the database into `evals/cases/requirements.json` (ad text only), with an expected output produced once by the best model available (`--freeze`) and frozen in the file. It measures the must requirements found, the kind, the alternatives grouped and `min_years`, and counts extra ones. Run it when the instructions change. Limit: the reference is a model's output, not a human one; it measures a change against that output, and can be corrected by hand to become a true reference.
- Lite models measured (2026-11-28, `evals/check_requirements.py`, must requirements without soft skills against the frozen output, 8 cases, 59 items): 3.5-flash-lite 46/59 (78 %), with focus 49 (83 %), with the missed-items pass 46 (2 calls); 3.1-flash-lite 51 (86 %), with focus 52 (88 %), focus and missed pass 51 (2 calls), focus and union with 3.5-flash-lite 53 (90 %, but 3.5-flash-lite answered 503 on most cases: the union ran on 2 of them). Kind correct 98-100 % everywhere. Target 90 % not reached reliably. Decision: 3.1-flash-lite with the focus first in `REQUIREMENTS_CHAIN` (1 call, 500 requests a day, rarely overloaded), then the larger models as fallback, then 3.5-flash-lite, then the local model; `REQUIREMENTS_FOCUS` on, `REQUIREMENTS_UNION` and `REQUIREMENTS_MISSED_PASS` off (each in the fingerprint). A requirement qualified by a context of experience (production, professional, commercial, shipped, years) keeps that qualifier in its quote and label, with the category experience (a fictitious example in the instructions). The focus also keeps the lines of the ad elsewhere that state a condition (work permit, nationality, driving licence), so they are not lost. A heading is a short line of at most 6 words, not a sentence (final period) nor a form field ("*", "please"): a form question asking for a "profile" started the focus once. A "nice to have" heading never starts it (it stays with the requirements part before it). A part under 600 characters, or one that gives fewer than 5 requirements, is extracted again on the whole ad. Seen: the missed-items pass mostly adds soft skills and extra items; the focus loses a requirement stated outside the requirements part (a work permit); part of the misses come from the pairing of the eval (same quote, labels without a common word), not from the model.
- Stored with the offer (`ad_requirements`: raw items, `ad_requirements_model`, `ad_requirements_prompt`: fingerprint of the instructions and schema): never extracted twice, checked again each time they are read (a change of the checks applies without any call). `match_offers --refresh` extracts again; a failed extraction is not stored.
- Local fallback (every cloud model failed or skipped), `MATCH_THINK`: qwen3 with reasoning and structured output in one call gave unstable lists (empty once, requirements merged). So one call reasons in free text and writes a draft, a second call without reasoning puts the draft in the schema; the draft is treated as untrusted too. About 25 s per offer instead of 3 s, with requirements better split. A reasoning cut by the token limit is replaced by one call without reasoning.
- Limits of each local call (`llm.local_call`): the answer is read as a stream against a deadline (`MATCH_TIMEOUT`) checked at every piece, since the HTTP timeout only counts the time between two pieces and a model that keeps reasoning never reached it; past the deadline the stream is closed and Ollama stops. The generated tokens are capped too (`MATCH_DRAFT_MAX_TOKENS`, `MATCH_FORMAT_MAX_TOKENS`, reasoning included). A timeout fails the offer and the next one goes; no retry, it would take as long.
- A requirement is dropped only when its quote is not in the ad, its kind or category is outside the lists, or it is a duplicate: a label too long is cut between words, an empty one is taken from the quote.
- Brick 2, each requirement against the profile (`matching/compare.py`): personal data, so `MATCH_CHAIN` only, one local call per offer for every requirement, with reasoning (a reasoning cut by the token limit or the deadline is replaced by one call without it; `MATCH_COMPARE_TIMEOUT`, `MATCH_COMPARE_MAX_TOKENS`). Reasoning and the schema in one call are kept here: the schema has fixed required fields (one per requirement, `r1`, or per option, `r3_o1`), not a free list, so the model cannot skip or add one.
- Proofs are line ids, not quotes: the profile is sent with numbered lines (`L12 [section] text`, `profile.profile_lines`), the model answers a verdict (covered / partial / missing / unknown), 1 to 3 line ids and a short reason, and the code reads the lines itself. Quotes of the profile were paraphrased by the local model (many wrong unknowns); a line id cannot be.
- Rules of the code: covered or partial need a line of a section accepted for the category (`MATCH_SECTIONS`: language from Langues, education from Formation, experience with `min_years` from Résumé or Expérience professionnelle, certification from Résumé, others from any section; names from the profile titles), else unknown with the reason shown (French "covered" by "nationalité suisse" was one case); missing needs no line. The level is read on the line, for the part of the line that names the requirement ("Python [Pro], Java [Cours] (ancien)"); for a must requirement [Cours], [En cours], "(ancien)" or "(léger)" cap the verdict at partial. Professional experience is not projects: an experience requirement whose quote or label names a professional context (production, commercial, in a company, Berufserfahrung...) is covered only by a [Pro] line or a line of the professional experience section, else capped at partial (projects shown as production experience was one case; the instructions of the model recall it too). A language is compared by the code from its line: CEFR levels, native above C2, "courant"/"fluent" C1, "notions" A2, "débutant" A1; covered, partial one level below, missing below that. A requirement with options takes its best option; `min_years` above the total experience of the summary caps at partial.
- Brick 3, match score in code: weight must 2, nice 1, soft skill 0.25 whatever its kind (`MATCH_WEIGHTS`); value covered 1, partial 0.5, missing 0, unknown 0.25 (`MATCH_VALUES`), a covered value times the factor of the level of its line (`MATCH_LEVEL_VALUES`: Pro 1.0, Projet 0.8, Labo 0.6, no level 1.0; a nice requirement shown by [Cours], [En cours], "(ancien)" or "(léger)" counts as Labo); match % = sum(weight x value) / sum(weight). Blocking gaps, listed apart: a must language missing, `min_years` above the total experience + `MATCH_BLOCKING_YEARS_MARGIN`. The score is stored with the answers and computed again when they are reused; `match_offers --rescore` judges every stored match again with the current rules and settings, without any call, when the requirements and the profile are still the ones the answers were given on (`match_basis`, a fingerprint of these inputs only). `match_offers` shows a compact summary per offer (match %, step 1 score, counts, strengths, gaps), the detail with `--details`; `show_offers --by-match` sorts by match.
- Storage of the matching: the answers hold quotes of the profile, so they go to `data/personal/matching.db` (`MATCH_DB_PATH`, key company and key of the offer), never to `offers.db`: raw answers, model, and a fingerprint of the instructions, schema, requirements and profile (answers are asked again when one of them changes). Only `job_watch/matching/` opens it, and every connection checks `MATCH_CHAIN` first. Tests check that the profile and the stored answers never reach a cloud prompt (fake clients for every provider on a whole run of the script), and that the modules reading personal data import no cloud access.

## Application documents (step 3, in progress)

- Personal data: everything is read and written under `data/personal/` (templates, `cv_catalog.md`, `applications/`), only by `job_watch/application/`, and only while `MATCH_CHAIN` holds local models only (checked before every read). Fictitious catalog and templates in `tests/fixtures/` for the tests.
- Brick 1, the CV (`application/cv.py`): the local model chooses, it writes nothing. It answers the ids of the projects of the catalog, most relevant first (at most `CV_MAX_PROJECTS`), and per category the ids of the skills, from the stored requirements of the offer and their matching verdicts (`compare.stored_results`, no call). The code checks every id (unknown, wrong kind, repeated: ignored with the reason) and inserts the exact text of the catalog at the tags of the Typst template (`{{PROJECTS}}`, `{{TECH_SKILLS}}`, never inside a comment line; a tag missing or unknown is an error). So nothing of the CV can be invented or paraphrased.
- One page: compiled with the Typst CLI (`TYPST_BIN`; here a snap, which reads and writes only non-hidden folders of the home directory), pages counted from the PDF page tree (`/Count`); while more than `CV_MAX_PAGES`, the item ranked last is taken out (projects down to `CV_MIN_PROJECTS`, then skills) and the CV compiled again; below the minimum the CV fails with its reason instead of an empty CV. Skills: a "toujours" skill of the catalog is on every CV and never taken out; a category shown with fewer than `CV_MIN_SKILLS_PER_CATEGORY` skills is completed by the code with the skills of that category whose keywords match the offer best (the same score as the hints given for the projects), or left out when the catalog has not enough; the loop takes out projects first, then skills, never a "toujours" one nor one that would bring its category under the minimum. Each addition or removal is shown and written in notes.md. Files next to the template (images, fonts) are copied into the output folder so relative paths still work.
- Output: `data/personal/applications/<date>_<company>_<title>/` with `CV.typ`, `CV.pdf` and `notes.md` (choice, ignored ids, items taken out); the folder name is a slug checked to stay inside `APPLICATIONS_DIR`.

## Web access and security

- `robots_status` returns `allowed`, `disallowed` (blocked domain or robots.txt rule) or `error` (robots.txt unreadable). `can_fetch` only accepts `allowed`. An error is never turned into a final `blocked`.
- robots.txt is downloaded once per site and per run (cache); failures are not cached, so they are retried.
- A missing robots.txt (404) means allowed.
- `BLOCKED_DOMAINS` overrides robots.txt for sites whose terms forbid automated access (jobs.ch, jobup.ch, LinkedIn, Indeed...). Their offers come from official e-mail alerts only.
- Honest user agent, low volume, no evasion of protections.
- Playwright preferred over Selenium: modern, waits automatically for page elements. Pages are rendered after `DOMContentLoaded` plus a short wait: the `load` event waits for every resource and timed out on heavy pages that were already usable (Oracle EU cloud).

## Verification agent (planned V1.3)

- Web content is untrusted, the model must answer "unknown" when unsure.
- The official link must come from the search results, `same_offer` / `still_open` are only trusted on a real job posting page.
- Serper budget: only offers above a score threshold, at most a few per run, each offer verified once (settings added with V1.3).
- Separation: the verification agent reads the web but has no personal documents; the matching agent (V2) has the personal documents but no web access and no tools.