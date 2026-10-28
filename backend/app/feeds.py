"""Fetch new papers from any journal's or preprint server's RSS or Atom feed, for the For you tab.

Almost every journal publishes a feed of its new papers, so one reader covers them all: pick from PRESETS in the
Sources panel or paste any other feed's link. Feeds differ in what they carry. Nature's starts its summary with a
citation line, Science's, PNAS's and NEJM's give only "Volume 394, Issue 6822, Page 387" in place of an abstract, and
authors come in five formats. So the title, link, date and DOI come from the feed, and OpenAlex (looked up by DOI, 50
papers a request) fills in the abstract when the feed has none and gives cleaner author names. Papers still without
an abstract (book reviews, front matter, papers OpenAlex hasn't indexed yet) are left out until a later fetch finds
one. A paper's categories are the feeds it was found in.
"""

import logging
import re
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

import httpx
from bs4 import BeautifulSoup

from . import published
from .arxiv import clean
from .biorxiv import listing_date
from .schemas import ArxivPaper

log = logging.getLogger(__name__)

# Feeds the Sources panel offers, by group; any other RSS or Atom link can be pasted.
PRESETS = {
    "General science": {
        "Nature": "https://www.nature.com/nature.rss",
        "Science": "https://www.science.org/action/showFeed?type=etoc&feed=rss&jc=science",
        "PNAS": "https://www.pnas.org/action/showFeed?type=etoc&feed=rss&jc=pnas",
        "Nature Communications": "https://www.nature.com/ncomms.rss",
    },
    "Biology and medicine": {
        "Cell": "https://www.cell.com/cell/current.rss",
        "eLife": "https://elifesciences.org/rss/recent.xml",
        "PLOS Biology": "https://journals.plos.org/plosbiology/feed/atom",
        "Journal of Biological Chemistry": "https://www.jbc.org/current.rss",
        "New England Journal of Medicine": "https://www.nejm.org/action/showFeed?jc=nejm&type=etoc&feed=rss",
        "medRxiv": "https://connect.medrxiv.org/medrxiv_xml.php?subject=all",
    },
}
PRESET_NAMES = {url: name for group in PRESETS.values() for name, url in group.items()}  # url -> name
MAX_FEEDS = 30
# Feeds hold only their latest papers, often a weekly issue dated its publication day: look back at least this far,
# so a paper OpenAlex indexes a few days late still comes in.
WINDOW = timedelta(days=14)
MIN_ABSTRACT = 80  # characters; shorter is a citation line or a teaser, not an abstract
WORKERS = 6  # feeds fetched at once
OPENALEX_BATCH = 50
OPENALEX = "https://api.openalex.org/works"


class FeedError(ValueError):
    """A link that isn't a feed we can read."""


def recent(urls: list[str], days: int, max_results: int = 2000) -> list[ArxivPaper]:
    """Papers from the last `days` days (at least WINDOW) in any of these feeds. A feed that can't be read is skipped
    and logged; if none can be, the first error is raised."""
    since = datetime.now(timezone.utc).date() - max(timedelta(days=days), WINDOW)
    with ThreadPoolExecutor(WORKERS) as pool:
        results = list(pool.map(read_safely, urls))
    if urls and all(isinstance(r, Exception) for r in results):
        raise results[0]
    found: dict[str, ArxivPaper] = {}
    for url, result in zip(urls, results):
        if isinstance(result, Exception):
            log.warning("couldn't read the feed %s: %r", url, result)
            continue
        for p in result[1]:
            if p.listing_date < since:
                continue
            if p.id in found:
                found[p.id].categories.append(url)
            else:
                found[p.id] = p.model_copy(update={"categories": [url]})
    papers = enrich(list(found.values())[:max_results])
    return [p for p in papers if p.abstract]


def check(url: str) -> str:
    """The name of the feed at `url` (its own title, else the site's), or FeedError saying why it can't be followed."""
    try:
        name, papers = read(url)
    except (httpx.HTTPError, published.PageError) as e:
        raise FeedError(f"Couldn't load {url}: {e}") from e
    if not papers:
        raise FeedError(f"{url} has no papers in it. Is it an RSS or Atom feed?")
    return name


def read_safely(url: str) -> tuple[str, list[ArxivPaper]] | Exception:
    try:
        return read(url)
    except (httpx.HTTPError, published.PageError, FeedError) as e:
        return e


def read(url: str) -> tuple[str, list[ArxivPaper]]:
    """(the feed's name, its papers). Only public websites are fetched: anyone using the app can paste a feed link."""
    resp = published.pages.get(url)
    resp.raise_for_status()
    return parse(resp.content, url)


# --- reading a feed ---


def local(tag) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def kids(el: ET.Element, *names: str) -> list[ET.Element]:
    """el's children with any of these local names, in the order of `names`."""
    return [c for name in names for c in el if local(c.tag) == name]


def first(el: ET.Element, *names: str) -> str:
    return next((clean(c.text) for c in kids(el, *names) if c.text and c.text.strip()), "")


def parse(xml: bytes | str, url: str) -> tuple[str, list[ArxivPaper]]:
    """RSS 1.0 (RDF), RSS 2.0 or Atom: (the feed's name, its papers)."""
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as e:
        raise FeedError(f"{url} isn't an RSS or Atom feed") from e
    channel = next((e for e in root.iter() if local(e.tag) == "channel"), root)
    name = PRESET_NAMES.get(url) or html_text(first(channel, "title")) or urlsplit(url).hostname or url
    items = [e for e in root.iter() if local(e.tag) in ("item", "entry")]
    papers = [p for item in items if (p := paper(item, name))]
    return name, papers


def paper(item: ET.Element, feed_name: str) -> ArxivPaper | None:
    title = html_text(first(item, "title"))
    link = next((c.get("href") for c in kids(item, "link") if c.get("href") and c.get("rel", "alternate") == "alternate"), None)
    link = link or first(item, "link", "url")
    if not title or not link:
        return None
    doi = next((published.clean_doi(m.group(0)) for text in ids(item) if (m := published.DOI.search(text))), None)
    day = item_date(item)
    return ArxivPaper(
        id=doi or link,
        title=title,
        abstract=abstract(item),
        authors=authors(item),
        categories=[],  # the feeds it was found in, set by recent()
        published=datetime(day.year, day.month, day.day),
        listing_date=listing_date(day),
        journal_ref=first(item, "publicationName") or feed_name,
        doi=doi,
        url=link,
        source="feeds",
    )


def ids(item: ET.Element) -> list[str]:
    """Where a feed puts an item's DOI: prism:doi, dc:identifier ("doi:10..."), the RSS guid or Atom id, the link."""
    return [c.text or c.get("href") or "" for c in kids(item, "doi", "identifier", "guid", "id", "link")]


def item_date(item: ET.Element) -> date:
    for c in kids(item, "date", "publicationDate", "pubDate", "published", "updated", "coverDate"):
        text = (c.text or "").strip()
        try:
            return (parsedate_to_datetime(text) if local(c.tag) == "pubDate" else datetime.fromisoformat(text[:10])).date()
        except (TypeError, ValueError):
            continue
    return datetime.now(timezone.utc).date()  # undated: new as of now


# Atypon's feeds (Science, PNAS, NEJM): "Science, Volume 394, Issue 6822, Page 387-387, October 2026."
CITATION = re.compile(r"^[^.]{0,150}?Volume \d+, Issue [^,]+,(?: Pages? [^,]+,)? [^.]*\.\s*")


def abstract(item: ET.Element) -> str:
    """The item's summary without the citation line some feeds start it with, or "" if it's no abstract."""
    raw = first(item, "encoded", "description", "summary", "content")
    soup = BeautifulSoup(raw, "html.parser")
    lead = soup.find("p")
    # Nature: "<p>Nature, Published online: 28 October 2026; doi:...</p>"; PLOS: "<p>by A, B and C</p>"
    if lead and (lead.get_text().startswith("by ") or "Published online:" in lead.get_text()):
        lead.decompose()
    text = CITATION.sub("", clean(soup.get_text(" ")))
    return text if len(text) >= MIN_ABSTRACT else ""


def authors(item: ET.Element) -> list[str]:
    names = [n for c in kids(item, "creator", "author") if (n := author_name(c))]
    if len(names) != 1:
        return names
    one = names[0]  # one string with everyone in it
    if ";" in one:
        return [clean(n) for n in one.split(";") if n.strip()]
    if pairs := re.findall(r"([^,]+), ((?:[A-Z]\.-?)+)(?:,|$)", one):  # medRxiv: "Herault, E., Durieux, M.-F."
        return [f"{initials} {last.strip()}" for last, initials in pairs]
    return [clean(n) for n in re.split(r",\s+(?:and\s+)?|\s+and\s+", one) if n.strip()]  # "A, B and C"


def author_name(el: ET.Element) -> str:
    """dc:creator text, RSS "email (Name)", or Atom <author><name>."""
    text = first(el, "name") or clean(el.text)
    m = re.fullmatch(r"\S+@\S+ \((.+)\)", text)
    return m.group(1) if m else text


def html_text(text: str) -> str:
    """Feeds put markup in titles (eLife's "Ca<sup>2+</sup>"): keep the words."""
    return clean(BeautifulSoup(text, "html.parser").get_text()) if "<" in text else text


# --- filling in from OpenAlex ---


def enrich(papers: list[ArxivPaper]) -> list[ArxivPaper]:
    """Abstracts for papers whose feed had none and full author lists, from OpenAlex. If OpenAlex can't be reached,
    papers keep what their feed gave."""
    dois = [p.doi for p in papers if p.doi and not re.search(r"[|,]", p.doi)]
    works: dict[str, dict] = {}
    for start in range(0, len(dois), OPENALEX_BATCH):
        batch = dois[start : start + OPENALEX_BATCH]
        params = {"filter": "doi:" + "|".join(batch), "per-page": OPENALEX_BATCH, "select": "doi,abstract_inverted_index,authorships"}
        try:
            resp = published.http.get(OPENALEX, params=params)
            resp.raise_for_status()
            results = resp.json()["results"]
        except (httpx.HTTPError, ValueError, KeyError) as e:
            log.warning("couldn't look papers up on OpenAlex: %r", e)
            break
        works |= {published.clean_doi((w.get("doi") or "").removeprefix("https://doi.org/")): w for w in results}
    enriched = []
    for p in papers:
        work = works.get(p.doi or "")
        if work:
            names = [a["author"]["display_name"] for a in work.get("authorships") or [] if (a.get("author") or {}).get("display_name")]
            p = p.model_copy(update={
                "abstract": p.abstract or published.from_inverted_index(work.get("abstract_inverted_index")),
                "authors": names or p.authors,
            })  # fmt: skip
        enriched.append(p)
    return enriched
