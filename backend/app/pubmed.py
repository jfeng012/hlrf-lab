"""Fetch new papers from PubMed (NCBI E-utilities, https://www.ncbi.nlm.nih.gov/books/NBK25501/) for the For you tab.

PubMed has no subject list to pick from, and some 30,000 papers join it a week, so you follow topics instead: each is
a PubMed search ("BACH1", "heme oxygenase"[MeSH], ...), as Biomed News (biomed.news) builds its reports. A paper's
categories are the topics it was found under. It joins For you on the day PubMed added it (its Entrez date).
Set NCBI_API_KEY in backend/.env to be allowed 10 requests a second instead of 3.
"""

import os
import re
import time
import xml.etree.ElementTree as ET
from datetime import date, datetime

import httpx

from .arxiv import clean
from .biorxiv import listing_date
from .schemas import ArxivPaper

API = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
API_KEY = os.environ.get("NCBI_API_KEY", "")
PAUSE = 0.12 if API_KEY else 0.4  # NCBI allows 3 requests a second without a key, 10 with one
BATCH = 200  # records per efetch request
MAX_TOPIC_LENGTH = 300
http = httpx.Client(timeout=60, follow_redirects=True, headers={"User-Agent": "hlrf/0.1 (For you tab)"})


def call(endpoint: str, params: dict) -> httpx.Response:
    """One E-utilities request, paced to NCBI's rate limit. POST, so long id lists fit."""
    time.sleep(PAUSE)
    resp = http.post(f"{API}/{endpoint}", data={**params, "db": "pubmed", "tool": "hlrf", **({"api_key": API_KEY} if API_KEY else {})})
    resp.raise_for_status()
    return resp


def search(topic: str, days: int, max_results: int) -> list[str]:
    """PMIDs of papers with an abstract that PubMed added in the last `days` days matching `topic`, newest first."""
    params = {"term": f"({topic}) AND hasabstract", "datetype": "edat", "reldate": days, "retmax": max_results, "retmode": "json"}
    result = call("esearch.fcgi", params).json().get("esearchresult")
    if result is None or "ERROR" in result:
        raise ValueError(f"PubMed couldn't search for {topic!r}: {(result or {}).get('ERROR', 'no result')}")
    return result.get("idlist", [])


def fetch(pmids: list[str]) -> list[ArxivPaper]:
    papers = []
    for start in range(0, len(pmids), BATCH):
        papers += parse(call("efetch.fcgi", {"id": ",".join(pmids[start : start + BATCH]), "retmode": "xml"}).content)
    return papers


def recent(topics: list[str], days: int, max_results: int = 2000) -> list[ArxivPaper]:
    """Papers PubMed added in the last `days` days under any of `topics`, at most `max_results` of the newest per
    topic. A paper found under several topics has them all as its categories."""
    found: dict[str, list[str]] = {}  # PMID -> topics
    for topic in topics:
        for pmid in search(topic, days, max_results):
            found.setdefault(pmid, []).append(topic)
    return [p.model_copy(update={"categories": found[p.id]}) for p in fetch(list(found)) if p.id in found]


def text(el: ET.Element | None) -> str:
    """An element's text including inline markup (<i>, <sup>, ...)."""
    return clean("".join(el.itertext())) if el is not None else ""


def parse(xml: str | bytes) -> list[ArxivPaper]:
    """An efetch reply's articles; ones without an abstract or an Entrez date are left out."""
    papers = []
    for article in ET.fromstring(xml).iter("PubmedArticle"):
        citation = article.find("MedlineCitation")
        entry = article.find("PubmedData/History/PubMedPubDate[@PubStatus='entrez']")
        sections = [(s.get("Label"), text(s)) for s in citation.findall("Article/Abstract/AbstractText")]
        abstract = " ".join(f"{label.capitalize()}: {body}" if label else body for label, body in sections if body)
        if not abstract or entry is None:
            continue
        added = date(*(int(entry.findtext(part)) for part in ("Year", "Month", "Day")))
        authors = []
        for a in citation.findall("Article/AuthorList/Author"):
            name = text(a.find("CollectiveName")) or " ".join(filter(None, [a.findtext("ForeName") or a.findtext("Initials"), a.findtext("LastName")]))
            if name:
                authors.append(name)
        # The paper's own ids: its reference list has ArticleIdLists too.
        doi = article.findtext("PubmedData/ArticleIdList/ArticleId[@IdType='doi']")
        journal = citation.findtext("Article/Journal/ISOAbbreviation") or citation.findtext("Article/Journal/Title")
        papers.append(
            ArxivPaper(
                id=citation.findtext("PMID").strip(),
                title=re.sub(r"(?<!\.)\.$", "", text(citation.find("Article/ArticleTitle"))),  # PubMed ends titles with "."
                abstract=abstract,
                authors=authors,
                categories=[],  # the topics it was found under, set by recent()
                published=datetime(added.year, added.month, added.day),
                listing_date=listing_date(added),
                journal_ref=clean(journal) or None,
                doi=clean(doi) or None,
                source="pubmed",
            )
        )
    return papers
