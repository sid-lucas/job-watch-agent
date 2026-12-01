"""Offer extraction from agent observations: pure functions, no LLM, no browser."""
import pytest

from job_watch.list_agent.extraction import ChunkOffer, ChunkOffers, check_offers, chunks


def offer_lines(count: int) -> str:
    return "\n".join(f"Offer {n}\nGeneva\nPosted {n} days ago" for n in range(1, count + 1))


def test_short_text_is_one_chunk():
    assert chunks("Offer 1\nGeneva", max_chars=100) == ["Offer 1\nGeneva"]
    assert chunks("") == []


def test_chunks_respect_the_size_and_overlap():
    text = offer_lines(50)
    parts = chunks(text, max_chars=200, overlap_lines=3)
    assert len(parts) > 1
    assert all(len(part) <= 200 for part in parts)
    for previous, current in zip(parts, parts[1:]):
        assert current.splitlines()[:3] == previous.splitlines()[-3:]


def test_every_line_is_kept_in_order():
    text = offer_lines(50)
    parts = chunks(text, max_chars=200, overlap_lines=3)
    seen = [line for part in parts for line in part.splitlines()]
    assert set(seen) == set(text.splitlines())
    assert "Offer 50" in parts[-1]


def test_a_line_longer_than_a_chunk_is_cut():
    parts = chunks("x" * 250, max_chars=100, overlap_lines=0)
    assert [len(part) for part in parts] == [100, 100, 50]


def test_overlap_larger_than_a_chunk_still_moves_forward():
    parts = chunks(offer_lines(10), max_chars=30, overlap_lines=20)
    assert "Posted 10 days ago" in parts[-1]


def test_chunk_links_are_the_page_links_named_in_the_chunk():
    from job_watch.list_agent.extraction import chunk_links
    from job_watch.web.session import Element

    def link(i, name, href):
        return Element(id=i, tag="a", role="link", text=name, name=name, href=href)

    elements = [link(1, "Security Engineer", "https://jobs.example.com/offer/1"),
                link(2, "Data Analyst", "https://jobs.example.com/offer/2"),
                link(3, "Contact", "mailto:hr@example.com"),
                link(4, "", "https://jobs.example.com/empty")]
    found = chunk_links("Security  ENGINEER\nGeneva\nContact", elements)
    assert [e.id for e in found] == [1]


def test_a_link_that_joins_or_extends_the_lines_of_an_offer_belongs_to_the_chunk():
    from job_watch.list_agent.extraction import chunk_links
    from job_watch.web.session import Element
    offer = Element(id=1, tag="a", role="link", text="Security Engineer (m/w) Full-time",
                    name="Security Engineer (m/w) - REF3W", href="https://jobs.example.com/SCRT/7439")
    other = Element(id=2, tag="a", role="link", text="All jobs in Bern", name="All jobs in Bern",
                    href="https://jobs.example.com/all")
    found = chunk_links("Security Engineer (m/w)\nFull-time\nBern", [offer, other])
    assert [e.id for e in found] == [1]      # "Bern" is too short to tie a link to the chunk


def test_find_in_ignores_case_accents_and_spaces_and_returns_the_page_text():
    from job_watch.list_agent.extraction import find_in
    assert find_in("Poste : Ingénieur  Sécurité (h/f)\nGenève", "ingenieur securite (H/F)") == "Ingénieur  Sécurité (h/f)"
    assert find_in("Responsable d’équipe", "responsable d'equipe") == "Responsable d’équipe"
    assert find_in("Data Analyst", "Data Scientist") is None
    assert find_in("Data Analyst", "  ") is None


def checked(title, location="unknown", link="", reference="", verified=False):
    from job_watch.list_agent.extraction import CheckedOffer
    return CheckedOffer(title=title, location=location, link=link, reference=reference, verified=verified)


def test_reference_key_keeps_the_part_with_a_digit():
    from job_watch.list_agent.extraction import reference_key
    assert reference_key("Ref. SEC-101") == reference_key("SEC-101") == "sec101"
    assert reference_key("Req 12345") == "12345"
    assert reference_key("Full-time") == ""


def test_key_order_reference_then_verified_link_then_text():
    from job_watch.list_agent.extraction import offer_key
    link = "https://jobs.example.com/offer/1#apply"
    assert offer_key(checked("Analyst", reference="Ref. 77", link=link, verified=True)) == "ref:77"
    assert offer_key(checked("Analyst", link=link, verified=True)) == "url:https://jobs.example.com/offer/1"
    assert offer_key(checked("Analyst", link=link)).startswith("text:")       # unverified link: not a key
    assert offer_key(checked("Ingénieur", "Genève")) == offer_key(checked("INGENIEUR", "geneve"))


def test_copies_of_one_offer_are_merged():
    from job_watch.list_agent.extraction import deduplicate
    offers = [checked("Cloud Engineer", "Zurich"),
              checked("Cloud Engineer", "Zurich", "https://jobs.example.com/2", verified=True),   # next observation
              checked("Data Analyst"),                                                          # cut by a chunk
              checked("Data Analyst", "Lausanne", reference="Req 3")]
    result = deduplicate(offers)
    assert [(o.title, o.location, o.key) for o in result] == [
        ("Cloud Engineer", "Zurich", "url:https://jobs.example.com/2"), ("Data Analyst", "Lausanne", "ref:3")]


def test_different_offers_are_never_merged():
    from job_watch.list_agent.extraction import deduplicate
    offers = [checked("Client Advisor", "Geneva"), checked("Client Advisor", "Zurich"),
              checked("Client Advisor"),                                   # two known locations: not merged
              checked("Analyst", reference="2024"), checked("Engineer", reference="2024")]   # shared reference
    result = deduplicate(offers)
    assert len(result) == 5 and len({o.key for o in result}) == 5
    assert all(o.key.startswith("text:") for o in result)


def test_extract_observations_skips_empty_observations_and_counts_failures(monkeypatch):
    from job_watch.list_agent import extraction
    from job_watch.list_agent.extraction import ChunkOffer, ChunkOffers, extract_observations
    from job_watch.web.session import Observation

    def obs(new_text):
        return Observation(url="https://jobs.example.com/list", title="Jobs", text=new_text, truncated=False,
                           new_text=new_text, new_text_truncated=False, new_text_full=new_text,
                           new_line_count=len(new_text.splitlines()), elements_truncated=False, elements=[])

    def fake_extract(company, chunk, elements):
        if "Broken" in chunk:
            return None                                     # every model failed
        return ChunkOffers(offers=[ChunkOffer(title=line, location="unknown", link="", reference="")
                                   for line in chunk.splitlines()] + [
                                   ChunkOffer(title="Invented", location="unknown", link="", reference="")])

    monkeypatch.setattr(extraction, "extract_chunk", fake_extract)
    result = extract_observations("Example", [obs("Analyst\nEngineer"), obs(""), obs("Engineer\nTester"),
                                              obs("Broken")])
    assert [o.title for o in result.offers] == ["Analyst", "Engineer", "Tester"]   # "Engineer" seen twice
    assert (result.chunks, result.failed_chunks, result.dropped) == (3, 1, 2)


def test_quick_eval_cases_exist_and_cover_both_lists():
    from evals.check_list_agent import QUICK_CASES, select_cases
    quick = select_cases(quick=True)
    assert [c.company for c in quick] == list(QUICK_CASES)
    assert {c.company_list for c in quick} == {"banks_security", "watchmakers"}
    assert len(select_cases()) == 12


def test_offer_links_on_another_subdomain_of_the_list_domain_are_kept():
    from job_watch.list_agent.extraction import ChunkOffer, ChunkOffers, check_offers
    from job_watch.web.session import Element
    elements = [Element(id=1, tag="a", role="link", text="Security Engineer", name="Security Engineer",
                        href="https://jobs.smartrecruiters.com/SCRT/7439"),
                Element(id=2, tag="a", role="link", text="Apply for Data Analyst", name="Apply for Data Analyst",
                        href="https://evil.example/apply")]
    answer = ChunkOffers(offers=[
        ChunkOffer(title="Security Engineer", location="Bern", link="https://jobs.smartrecruiters.com/SCRT/7439",
                   reference=""),
        ChunkOffer(title="Data Analyst", location="Bern", link="https://evil.example/apply", reference="")])
    checked = check_offers("Security Engineer\nBern\nData Analyst\nBern", answer, elements,
                           "https://careers.smartrecruiters.com/SCRT")
    assert [(o.title, bool(o.link), o.verified) for o in checked] == [
        ("Security Engineer", True, True), ("Data Analyst", False, False)]


@pytest.mark.parametrize("title, expected", [
    ("Product Engineer (Linux)New", "Product Engineer (Linux)"),
    ("Mobile Product EngineerNew", "Mobile Product Engineer"),
    ("Site Reliability Engineer - VPN New", "Site Reliability Engineer - VPN"),
    ("Data Analyst HOT", "Data Analyst"),
    ("Cloud Engineer | Urgent!", "Cloud Engineer"),
    ("Développeur Java Nouveau", "Développeur Java"),
    ("Security Analyst New Hot", "Security Analyst"),
    ("Renew Energy Analyst", "Renew Energy Analyst"),          # a word that ends with "new"
    ("Junior Developer", "Junior Developer"),
    ("New", "New"),                                             # nothing left: kept as is
])
def test_labels_at_the_end_of_a_title_are_left_out(title, expected):
    from job_watch.list_agent.extraction import without_badge
    assert without_badge(title) == expected


def test_a_title_copied_with_its_label_is_checked_and_kept_without_it():
    answer = ChunkOffers(offers=[ChunkOffer(title="Product Engineer (Linux)New", location="Geneva", link="",
                                            reference="")])
    checked = check_offers("Product Engineer (Linux)New\nGeneva", answer, [], "https://jobs.example.com/list")
    assert [o.title for o in checked] == ["Product Engineer (Linux)"]



def test_every_offer_set_aside_by_the_checks_is_written_to_the_log_with_why(monkeypatch):
    """An offer lost at the extraction is always visible: how many the LLM answered, and each offer
    dropped (title not in the page) or merged (a copy), with its title."""
    from job_watch.list_agent import extraction
    from job_watch.list_agent.extraction import ChunkOffer, ChunkOffers, extract_observations
    from job_watch.web.session import Observation
    text = ("01\nBUSINESS OPERATIONS\nAdministrateur de base de données (PostgreSQL)\nGeneva\n"     # no stated total
            "02\nAI Engineer\nBerne\n03\nAI Engineer\nBerne")
    observation = Observation(url="https://jobs.example.com/list", title="Jobs", text=text, truncated=False,
                              new_text=text, new_text_truncated=False, new_text_full=text,
                              new_line_count=len(text.splitlines()), elements_truncated=False, elements=[])

    def fake_extract(company, chunk, elements):
        return ChunkOffers(offers=[
            ChunkOffer(title="Database Administrator (PostgreSQL)", location="Geneva", link="", reference=""),
            ChunkOffer(title="AI Engineer", location="Berne", link="", reference=""),
            ChunkOffer(title="AI Engineer", location="Berne", link="", reference="")])
    monkeypatch.setattr(extraction, "extract_chunk", fake_extract)
    lines = []
    result = extract_observations("Example", [observation], log=lines.append)
    assert lines == ["extract 1/1: 1 chunks, 3 answered, 2 offers, 1 dropped",
                     "  dropped 'Database Administrator (PostgreSQL)': title not found in the page text",
                     "  merged 'AI Engineer' (Berne): merged with the same title and location"]
    assert result.answered == 3 and len(result.offers) == 1 and len(result.set_aside) == 2


def _single_page(text):
    from job_watch.web.session import Observation
    return Observation(url="https://jobs.example.com/list", title="Jobs", text=text, truncated=False, new_text=text,
                       new_text_truncated=False, new_text_full=text, new_line_count=len(text.splitlines()),
                       elements_truncated=False, elements=[])


IVY_LIKE = ("3 open roles\n01\nBUSINESS OPERATIONS\nAdministrateur de base de données (PostgreSQL)\nGeneva\n"
            "02\nAI Engineer\nBerne\n03\nDevOps Junior\nGeneva")
ALL_THREE = [("Administrateur de base de données (PostgreSQL)", "Geneva"), ("AI Engineer", "Berne"),
             ("DevOps Junior", "Geneva")]


def _answers(*readings):
    """A fake extractor: one list of (title, location) per call, in order; the expected totals asked."""
    from job_watch.list_agent.extraction import ChunkOffer, ChunkOffers
    asked = []

    def extract(company, chunk, elements, expected=None):
        asked.append(expected)
        offers = readings[min(len(asked), len(readings)) - 1]
        return ChunkOffers(offers=[ChunkOffer(title=t, location=l, link="", reference="") for t, l in offers])
    return extract, asked


def test_the_total_a_page_states():
    from job_watch.list_agent.extraction import stated_total
    assert stated_total("Join us\n27 open roles\n01") == 27
    assert stated_total("Nous avons 12 offres d'emploi") == 12 and stated_total("8 offene Stellen") == 8
    assert stated_total("Showing 1-20 of 54 jobs") == 54
    assert stated_total("3 roles here, 4 positions there") is None                 # two totals: none
    assert stated_total("Since 2026 jobs are...") is None and stated_total("0 jobs") is None
    assert stated_total("AI Engineer\nBerne") is None


def test_fewer_offers_than_the_page_states_reads_it_again_and_logs_what_it_added(monkeypatch):
    """The real case: the LLM left out the first offer of a list on a single page."""
    from job_watch.list_agent import extraction
    fake, asked = _answers(ALL_THREE[1:], ALL_THREE)
    monkeypatch.setattr(extraction, "extract_chunk", fake)
    lines = []
    result = extraction.extract_observations("Ivy", [_single_page(IVY_LIKE)], log=lines.append)
    assert asked == [None, 3]                                                   # the total in the second request
    assert [(o.title, o.location) for o in result.offers] == ALL_THREE[1:] + ALL_THREE[:1]
    assert lines == ["extract 1/1: 1 chunks, 2 answered, 2 offers",
                     "  2 offers for 3 stated on the page: reading it again",
                     "  second reading: 1 offers added: 'Administrateur de base de données (PostgreSQL)' (3 offers)"]
    assert result.read_again and result.stated == 3 and result.chunks == 2


def test_no_second_reading_when_the_total_is_reached_or_unknown_or_on_several_pages(monkeypatch):
    from job_watch.list_agent import extraction
    fake, asked = _answers(ALL_THREE)
    monkeypatch.setattr(extraction, "extract_chunk", fake)
    assert not extraction.extract_observations("Ivy", [_single_page(IVY_LIKE)]).read_again        # 3 of 3
    fake, asked = _answers(ALL_THREE[1:])
    monkeypatch.setattr(extraction, "extract_chunk", fake)
    without = IVY_LIKE.replace("3 open roles\n", "")
    assert not extraction.extract_observations("Ivy", [_single_page(without)]).read_again and asked == [None]
    two_pages = [_single_page(IVY_LIKE), _single_page("04\nSRE\nLisbon")]
    assert not extraction.extract_observations("Ivy", two_pages).read_again                       # paginated


def test_a_second_reading_that_adds_nothing_and_a_list_too_long_to_read_again(monkeypatch):
    from job_watch.list_agent import extraction
    fake, asked = _answers(ALL_THREE[1:])
    monkeypatch.setattr(extraction, "extract_chunk", fake)
    lines = []
    result = extraction.extract_observations("Ivy", [_single_page(IVY_LIKE)], log=lines.append)
    assert lines[-1] == "  second reading: 0 offers added (2 offers)" and len(result.offers) == 2
    monkeypatch.setattr(extraction, "MAX_REREAD_CHUNKS", 0)
    lines = []
    extraction.extract_observations("Ivy", [_single_page(IVY_LIKE)], log=lines.append)
    assert lines[-1] == "  2 offers for 3 stated on the page: not read again (1 chunks)"
