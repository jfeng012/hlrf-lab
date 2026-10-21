import os
from datetime import date, datetime
from pathlib import Path

import httpx
import pytest

from app import pubmed

# A real efetch reply for three BACH1 papers (October 2026), trimmed of reference lists and affiliations.
SAMPLE = (Path(__file__).parent / "fixtures" / "pubmed_sample.xml").read_bytes()

# The cases the sample doesn't have: a structured abstract, markup in the title, a consortium, no abstract.
EDGE_CASES = b"""<PubmedArticleSet>
<PubmedArticle><MedlineCitation><PMID Version="1">40000001</PMID><Article>
  <Journal><Title>Nature Genetics</Title></Journal>
  <ArticleTitle>Loss of <i>Bach1</i> in mice.</ArticleTitle>
  <Abstract><AbstractText Label="BACKGROUND">Why.</AbstractText><AbstractText Label="RESULTS">What.</AbstractText></Abstract>
  <AuthorList><Author><LastName>Lee</LastName><Initials>K</Initials></Author><Author><CollectiveName>The Heme Consortium</CollectiveName></Author></AuthorList>
</Article></MedlineCitation>
<PubmedData><History><PubMedPubDate PubStatus="entrez"><Year>2026</Year><Month>10</Month><Day>17</Day></PubMedPubDate></History>
  <ArticleIdList><ArticleId IdType="pubmed">40000001</ArticleId></ArticleIdList></PubmedData></PubmedArticle>
<PubmedArticle><MedlineCitation><PMID Version="1">40000002</PMID><Article>
  <Journal><Title>Some Journal</Title></Journal><ArticleTitle>An erratum.</ArticleTitle>
</Article></MedlineCitation>
<PubmedData><History><PubMedPubDate PubStatus="entrez"><Year>2026</Year><Month>10</Month><Day>16</Day></PubMedPubDate></History></PubmedData></PubmedArticle>
</PubmedArticleSet>"""


def test_parse_reads_every_field():
    first, review, _ = pubmed.parse(SAMPLE)
    assert (first.id, first.source, first.doi) == ("42883446", "pubmed", "10.3390/biology15191773")
    assert first.title == "The Red Blood Cell-Liver Axis: A New Framework for Iron Homeostasis and Liver Biology"  # no "."
    assert first.abstract.startswith("The liver is traditionally viewed")
    assert first.authors == ["Sebastian Mueller"]
    assert first.journal_ref == "Biology (Basel)"
    assert first.published == datetime(2026, 10, 16) and first.listing_date == date(2026, 10, 16)  # added on a Friday
    assert review.authors == ["Jialin Feng", "Albena T Dinkova-Kostova"]
    # Its own DOI, not one from its reference list; the library reads the publisher's page, which has the full text.
    assert review.doi == "10.1007/s00204-026-04562-1"
    assert review.abs_url == "https://pubmed.ncbi.nlm.nih.gov/42844347/"
    assert review.pdf_url == review.read_url == "https://doi.org/10.1007/s00204-026-04562-1"


def test_parse_edge_cases():
    [paper] = pubmed.parse(EDGE_CASES)  # the erratum has no abstract: nothing to rank it by
    assert paper.title == "Loss of Bach1 in mice"
    assert paper.abstract == "Background: Why. Results: What."
    assert paper.authors == ["K Lee", "The Heme Consortium"]
    assert paper.journal_ref == "Nature Genetics"
    assert paper.listing_date == date(2026, 10, 19)  # a Saturday's papers join Monday's
    assert paper.doi is None and paper.read_url == paper.abs_url  # no DOI: PubMed's page is all there is


def fake_api(monkeypatch, hits: dict[str, list[str]], error: str | None = None):
    """pubmed.http.post answering searches from `hits` (topic -> PMIDs) and fetches from SAMPLE; returns the calls."""
    calls = []
    monkeypatch.setattr(pubmed, "PAUSE", 0)

    def post(url, data=None):
        calls.append((url.rsplit("/", 1)[1], data))
        if url.endswith("esearch.fcgi"):
            topic = data["term"].removeprefix("(").removesuffix(") AND hasabstract")
            body = {"esearchresult": {"ERROR": error} if error else {"idlist": hits.get(topic, [])}}
            return httpx.Response(200, json=body, request=httpx.Request("POST", url))
        return httpx.Response(200, content=SAMPLE, request=httpx.Request("POST", url))

    monkeypatch.setattr(pubmed.http, "post", post)
    return calls


def test_recent_tags_each_paper_with_the_topics_that_found_it(monkeypatch):
    calls = fake_api(monkeypatch, {"BACH1": ["42844347", "42805912"], "iron liver": ["42883446", "42844347"]})
    papers = {p.id: p.categories for p in pubmed.recent(["BACH1", "iron liver"], days=30)}
    assert papers == {"42844347": ["BACH1", "iron liver"], "42805912": ["BACH1"], "42883446": ["iron liver"]}
    search = calls[0][1]
    assert (search["datetype"], search["reldate"], search["db"]) == ("edat", 30, "pubmed")  # added to PubMed lately
    assert [c[0] for c in calls] == ["esearch.fcgi", "esearch.fcgi", "efetch.fcgi"]  # each paper fetched once
    assert sorted(calls[2][1]["id"].split(",")) == ["42805912", "42844347", "42883446"]


def test_recent_with_no_hits_fetches_nothing(monkeypatch):
    calls = fake_api(monkeypatch, {})
    assert pubmed.recent(["no such thing"], days=3) == []
    assert [c[0] for c in calls] == ["esearch.fcgi"]


def test_a_search_pubmed_rejects_is_an_error(monkeypatch):
    fake_api(monkeypatch, {}, error="Invalid query")
    with pytest.raises(ValueError, match="Invalid query"):
        pubmed.recent(["((("], days=3)


def test_fetches_go_in_batches(monkeypatch):
    calls = fake_api(monkeypatch, {"BACH1": [str(i) for i in range(450)]})
    monkeypatch.setattr(pubmed, "parse", lambda xml: [])
    pubmed.recent(["BACH1"], days=30)
    assert [len(c[1]["id"].split(",")) for c in calls if c[0] == "efetch.fcgi"] == [200, 200, 50]


@pytest.mark.skipif(not os.environ.get("RUN_LIVE"), reason="calls PubMed; set RUN_LIVE=1")
def test_live_pubmed():
    papers = pubmed.recent(["BACH1"], days=60, max_results=5)
    assert papers and all(p.abstract and p.categories == ["BACH1"] for p in papers)


def test_requests_are_posted_with_the_tool_name(monkeypatch):
    calls = fake_api(monkeypatch, {"BACH1": ["42844347"]})
    pubmed.recent(["BACH1"], days=3)
    assert all(data["tool"] == "hlrf" and data["db"] == "pubmed" for _, data in calls)
