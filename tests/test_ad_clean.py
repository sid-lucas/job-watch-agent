"""The text of an ad cleaned for display only (tui/ad_clean.py); fictitious extracts equivalent to two
real ads: a career site page (cookies, menus, footer) and an RSS ad (Markdown)."""
from job_watch.tui.ad_clean import clean_ad, without_page_noise

PARAGRAPH = ("You join our global security department and help the whole company protect its data, with a "
             "service-minded way of working and many contacts across the business.")


def lines(text):
    return [("# " if line.heading else "") + line.text for line in clean_ad(text)]


CAREER_SITE = f"""Skip to main content
This website uses cookies to ensure you get the best experience.
Example Corp and our selected partners use cookies and similar technologies that are necessary.
Accept all cookies
Decline all non-necessary cookies
Cookie preferences
CAREER MENU
Share page
MULTIPLE LOCATIONS · HYBRID
Business Security Officer
Apply for this job
{PARAGRAPH}
Your tasks:
• Run the privacy programme
• Advise the business
Other
{PARAGRAPH}
Home
Jobs
Locations
Departments
Data & privacy
Manage cookies
Germany
Norway
Sweden
All locations
LinkedIn
Employee login
·
SSO
Change language
English (United Kingdom)
Already working at Example Corp?
Log in
Applicant tracking system by Teamtailor"""


def test_a_career_site_page_without_its_cookies_menus_and_footer():
    assert lines(CAREER_SITE) == [
        "MULTIPLE LOCATIONS · HYBRID", "Business Security Officer", PARAGRAPH, "# Your tasks:",
        "• Run the privacy programme", "• Advise the business", "Other", PARAGRAPH]


RSS = f"""Requirements:   \n**Strong** Python &amp; SQL skills&nbsp;in production.<br>
\\* Docker and __Kubernetes__



## Our stack
Python (FastAPI), PostgreSQL, TypeScript.
* Linux
+ AWS
### Practical details
- Workload: 60–100%, as an employee.
- Start: <b>01.12.2026</b>"""


def test_an_rss_ad_without_its_markdown_and_html_marks():
    assert lines(RSS) == [
        "# Requirements:", "Strong Python & SQL skills in production.", "• Docker and Kubernetes", "",
        "# Our stack", "Python (FastAPI), PostgreSQL, TypeScript.", "• Linux", "• AWS", "# Practical details",
        "- Workload: 60–100%, as an employee.", "- Start: 01.12.2026"]


def test_a_list_of_benefits_at_the_end_of_the_ad_is_kept():
    ad = f"{PARAGRAPH}\nWhat we offer:\n- Free coffee\n- Gym\n- Five weeks of holidays\n- Home office\nContact: HR"
    assert lines(ad) == [PARAGRAPH, "# What we offer:", "- Free coffee", "- Gym", "- Five weeks of holidays",
                         "- Home office", "Contact: HR"]


def test_spaces_empty_lines_and_an_empty_ad():
    assert lines("\n\n  A   line  \n\n\n\nAnother line\n\n") == ["A line", "", "Another line"]
    assert clean_ad("") == [] and clean_ad("Apply now\nShare\nLinkedIn") == []
    assert lines("A long explanation that ends with a colon and is far too long to be a heading:") == \
        ["A long explanation that ends with a colon and is far too long to be a heading:"]


def test_a_short_ad_without_any_long_line_is_never_taken_for_a_footer():
    short = "Skip to main content\nAccept all cookies\n## About you\nStrong Python skills.\nShare this job\nLinkedIn"
    assert lines(short) == ["# About you", "Strong Python skills."]


def test_one_line_of_the_profile_without_its_markdown():
    from job_watch.tui.ad_clean import plain_line
    assert plain_line("L24 **Apprenti informaticien** — CFC, __Lausanne__ &amp; Genève") == \
        "L24 Apprenti informaticien — CFC, Lausanne & Genève"
    assert plain_line("## L3 Python  \\*expert\\* <b>[Pro]</b>") == "L3 Python *expert* [Pro]"
    assert plain_line("") == ""


ORACLE_LIKE = f"""Skip to main content.
MY PROFIL
View More Jobs
Security Engineer
Job Info
Job Identification
1481
Job Category
Information Technology
Posting Date
11/28/2026
Locations
Geneva
{PARAGRAPH}
Your profile:
- Five years in security operations
Back to search results
Job alerts"""


def test_a_page_header_of_labels_and_navigation_words_with_punctuation_are_removed():
    assert lines(ORACLE_LIKE) == [PARAGRAPH, "# Your profile:", "- Five years in security operations"]


def test_navigation_words_without_case_or_end_punctuation():
    from job_watch.tui.ad_clean import is_navigation
    assert all(is_navigation(line) for line in ("Skip to main content.", "MY PROFIL", "My profile", "View More Jobs!",
                                                "Sign in", "Job Alerts", "Search jobs", "Back to search results"))
    assert not is_navigation("Your profile:") and not is_navigation("Security Engineer")


def test_few_short_lines_before_the_first_sentence_are_kept():
    ad = f"Security Engineer\nGeneva\n{PARAGRAPH}"
    assert lines(ad) == ["Security Engineer", "Geneva", PARAGRAPH]


def test_other_offers_after_the_ad_are_cut_and_never_a_short_ad():
    page = f"Security Analyst\n{PARAGRAPH}\nYour profile:\n- Python\nOffres similaires\nSenior Architect\nHead of IT"
    assert lines(page) == ["Security Analyst", PARAGRAPH, "# Your profile:", "- Python"]
    short = "Similar jobs\nSecurity Analyst\nPython and SIEM"         # no long line before it: kept (menus apart)
    assert lines(short) == ["Security Analyst", "Python and SIEM"]


def test_the_noise_of_a_page_is_removed_before_its_text_is_stored_and_the_rest_kept_as_it_is():
    page = (f"Skip to main content\nWe use cookies on this site.\nJob Info\n1481\nGeneva\nFull time\n"
            f"**Security Analyst**\n{PARAGRAPH}\nApply now\n\nÄhnliche Jobs\nSenior Architect\nPrivacy\nImprint")
    assert without_page_noise(page) == f"Job Info\n1481\nGeneva\nFull time\n**Security Analyst**\n{PARAGRAPH}"
    assert without_page_noise("Menu\nShare") == ""                  # nothing left: the caller keeps the page
