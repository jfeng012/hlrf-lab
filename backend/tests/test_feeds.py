import os
from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest

from app import feeds, published

# Real feeds from 28 October 2026, trimmed to their first three papers: one per format a reader has to handle.
FIXTURES = Path(__file__).parent / "fixtures" / "feeds"
NATURE = "https://www.nature.com/nature.rss"
SCIENCE = "https://www.science.org/action/showFeed?type=etoc&feed=rss&jc=science"
ELIFE = "https://elifesciences.org/rss/recent.xml"
PLOS = "https://journals.plos.org/plosbiology/feed/atom"
MEDRXIV = "https://connect.medrxiv.org/medrxiv_xml.php?subject=all"
MIRROR = "https://mirror.example/elife.xml"  # a pasted feed with the same papers as eLife's
FILES = {NATURE: "nature.xml", SCIENCE: "science.xml", ELIFE: "elife.xml", PLOS: "plosbio.xml", MEDRXIV: "medrxiv.xml", MIRROR: "elife.xml"}


def parsed(url):
    return feeds.parse((FIXTURES / FILES[url]).read_bytes(), url)


def test_presets_name_their_feeds():
    assert set(FILES) - {MIRROR} <= set(feeds.PRESET_NAMES)
    assert parsed(SCIENCE)[0] == "Science"  # not the feed's own "AAAS: Science: Table of Contents"
    assert parsed(MIRROR)[0] == "eLife: latest articles"  # not a preset: the feed's own title


def test_rss_1_with_a_citation_line_nature():
    _, papers = parsed(NATURE)
    article, _, news = papers
    assert (article.id, article.doi, article.source) == ("10.1038/s41586-026-11348-z", "10.1038/s41586-026-11348-z", "feeds")
    assert article.url == article.abs_url == article.pdf_url == "https://www.nature.com/articles/s41586-026-11348-z"
    assert article.authors[:2] == ["Jun Huang", "Yu Liu"] and article.journal_ref == "Nature"
    assert article.listing_date == date(2026, 10, 28)
    assert article.abstract == ""  # only "Nature, Published online: ...; doi:..." in the feed: OpenAlex fills it in
    assert news.abstract.startswith("A new expedition into the Rub")  # the citation line is gone


def test_rss_1_without_abstracts_science():
    _, papers = parsed(SCIENCE)
    assert all(p.abstract == "" for p in papers)  # "Science, Volume 394, Issue 6822, Page 387-387, ..." isn't one
    assert papers[1].authors == ["Phillip Levin", "David Hassler"]  # "Phillip Levin and David Hassler"
    assert papers[0].listing_date == date(2026, 10, 22)


def test_rss_2_elife():
    _, papers = parsed(ELIFE)
    p = papers[0]
    assert p.title.startswith("Loose coupling between Ca2+ channels")  # "Ca<sup>2+</sup>" in the feed
    assert p.doi == "10.7554/elife.110314"  # from the guid, https://dx.doi.org/10.7554/eLife.110314
    assert p.authors[:2] == ["Akanksha Arshia", "Antonia Brunner"]  # "someone@example.org (Akanksha Arshia)"
    assert p.abstract.startswith("In the mature neocortex")


def test_atom_plos():
    _, papers = parsed(PLOS)
    p = papers[0]
    assert p.url == "https://journals.plos.org/plosbiology/article?id=10.1371/journal.pbio.3004051"
    assert p.authors == ["Thomas S. Lewis", "Jessica Wagner", "Jonas J. Neher"]
    assert p.abstract.startswith("Molecular profiling studies")  # without the leading "by ..." paragraph
    assert papers[1].abstract == ""  # a correction notice


def test_one_string_of_last_name_initials_medrxiv():
    _, papers = parsed(MEDRXIV)
    assert papers[0].authors[:3] == ["E. Herault", "M. Vergonjeanne", "K. Passebosc-Faure"]


def test_not_a_feed():
    with pytest.raises(feeds.FeedError, match="isn't an RSS or Atom feed"):
        feeds.parse(b"<html><body>Hello", "https://example.org/")


# --- fetching ---


@pytest.fixture
def web(monkeypatch):
    """Feeds served from FIXTURES (anything else is a 404), OpenAlex from `openalex`; returns what was asked for."""
    asked = {"feeds": [], "openalex": []}
    openalex: dict[str, dict] = {}

    def get_feed(url):
        asked["feeds"].append(url)
        if url not in FILES:
            return httpx.Response(404, request=httpx.Request("GET", url))
        return httpx.Response(200, content=(FIXTURES / FILES[url]).read_bytes(), request=httpx.Request("GET", url))

    def get_openalex(url, params=None):
        dois = params["filter"].removeprefix("doi:").split("|")
        asked["openalex"].append(dois)
        results = [{"doi": f"https://doi.org/{d}", **openalex[d]} for d in dois if d in openalex]
        return httpx.Response(200, json={"results": results}, request=httpx.Request("GET", url))

    monkeypatch.setattr(published.pages, "get", get_feed)
    monkeypatch.setattr(published.http, "get", get_openalex)
    # The fixtures are from 28 October 2026: read them as if it were that day.
    monkeypatch.setattr(feeds, "WINDOW", timedelta(days=(date.today() - date(2026, 10, 15)).days))
    asked["works"] = openalex
    return asked


def work(abstract: str, *authors: str) -> dict:
    return {
        "abstract_inverted_index": {w: [i] for i, w in enumerate(abstract.split())},
        "authorships": [{"author": {"display_name": a}} for a in authors],
    }


def test_recent_fills_abstracts_from_openalex_and_drops_papers_without_one(web):
    web["works"]["10.1126/science.adt1992"] = work("Phonons carry heat sideways in a magnet.", "Q. Meng", "X. Li")
    web["works"]["10.7554/elife.110314"] = work("A shorter abstract than the feed's.", "A. Arshia")
    papers = {p.id: p for p in feeds.recent([SCIENCE, ELIFE], days=3)}
    assert set(papers) == {"10.1126/science.adt1992", "10.7554/elife.110314", "10.7554/elife.100827", "10.7554/elife.109871"}
    phonons = papers["10.1126/science.adt1992"]
    assert phonons.abstract == "Phonons carry heat sideways in a magnet." and phonons.authors == ["Q. Meng", "X. Li"]
    assert phonons.categories == [SCIENCE]
    elife = papers["10.7554/elife.110314"]
    assert elife.abstract.startswith("In the mature neocortex") and elife.authors == ["A. Arshia"]  # the feed's own abstract wins
    assert len(web["openalex"]) == 1  # one request for all six DOIs


def test_a_paper_in_two_feeds_has_both(web):
    papers = feeds.recent([ELIFE, MIRROR], days=3)
    assert len(papers) == 3 and all(p.categories == [ELIFE, MIRROR] for p in papers)


def test_a_broken_feed_is_skipped_unless_all_are(web):
    assert len(feeds.recent([ELIFE, "https://example.org/gone.rss"], days=3)) == 3
    with pytest.raises(httpx.HTTPStatusError):
        feeds.recent(["https://example.org/gone.rss"], days=3)


def test_openalex_down_keeps_what_the_feeds_gave(web, monkeypatch):
    def down(url, params=None):
        raise httpx.ConnectError("no network")

    monkeypatch.setattr(published.http, "get", down)
    assert {p.id for p in feeds.recent([ELIFE, SCIENCE], days=3)} == {"10.7554/elife.110314", "10.7554/elife.100827", "10.7554/elife.109871"}


def test_check_names_a_feed_or_says_why_not(web):
    assert feeds.check(ELIFE) == "eLife"
    with pytest.raises(feeds.FeedError, match="Couldn't load"):
        feeds.check("https://example.org/gone.rss")


def test_private_addresses_are_refused():
    with pytest.raises(feeds.FeedError, match="isn't a public website"):
        feeds.check("http://127.0.0.1:8000/feed.rss")


@pytest.mark.skipif(not os.environ.get("RUN_LIVE"), reason="reads real feeds and OpenAlex; set RUN_LIVE=1")
def test_live_presets():
    """Every preset still answers with papers, and most of what comes back has an abstract."""
    for url in feeds.PRESET_NAMES:
        assert feeds.check(url), url
    papers = feeds.recent([NATURE, SCIENCE], days=14)
    assert papers and all(p.abstract for p in papers)
