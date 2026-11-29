# ruff: noqa: E501  (the sample documents keep the services' own long lines)
"""M196 (docs/AI.md §15.4-§15.6): the paper digest's pure parts: the sources' answers read into
candidates, merging and trimming them, the model's answer checked, the post. No network."""

import json
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
import pytest

from app.modules.ai import digest, papers
from app.modules.ai.papers import Candidate, SearchSpec, SourceError, Venue
from app.modules.feeds.parser import UnsafeXml, parse_xml
from app.modules.link_previews.fetcher import FeedResponse, UrlNotAllowed, build_feed_fetcher

NOW = datetime(2026, 11, 29, 9, 0, tzinfo=UTC)

ARXIV_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
  <title>arXiv Query</title>
  <entry>
    <id>http://arxiv.org/abs/2611.01234v2</id>
    <published>2026-11-25T18:00:00Z</published>
    <title>Tracking Teeth in
      Intraoral Video</title>
    <summary>  We track teeth
      in video.  </summary>
    <author><name>Alice Smith</name></author>
    <author><name>Bob Tanaka</name></author>
    <arxiv:doi>10.1000/XYZ123</arxiv:doi>
    <link href="http://arxiv.org/abs/2611.01234v2" rel="alternate" type="text/html"/>
    <arxiv:primary_category term="cs.CV"/>
  </entry>
  <entry>
    <id>http://arxiv.org/abs/2611.05678v1</id>
    <published>2026-11-26T10:00:00Z</published>
    <title>Point Cloud Registration for Dental Models</title>
    <summary>Registration.</summary>
    <author><name>Carol Lee</name></author>
    <arxiv:primary_category term="eess.IV"/>
  </entry>
</feed>"""

ARXIV_ERROR = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry><id>http://arxiv.org/api/errors#incorrect_id_format_for_1234</id>
  <title>Error</title><summary>incorrect id format for 1234</summary></entry>
</feed>"""

OPENALEX_JSON: dict[str, Any] = {
    "results": [
        {
            "id": "https://openalex.org/W1",
            "doi": "https://doi.org/10.1016/J.JDENT.2026.105000",
            "display_name": "3D intraoral scans for orthodontic tracking",
            "publication_date": "2026-11-24",
            "authorships": [{"author": {"display_name": "Hanako Sato"}}],
            "primary_location": {
                "landing_page_url": "https://example.org/a",
                "source": {"display_name": "Journal of Dentistry", "issn": ["0300-5712"]},
            },
            "abstract_inverted_index": {"We": [0], "scanned": [1], "teeth.": [2]},
            "ids": {"pmid": "https://pubmed.ncbi.nlm.nih.gov/41234567"},
            "type": "article",
        },
        {
            "id": "https://openalex.org/W2",
            "doi": "https://doi.org/10.48550/arxiv.2611.05678",
            "display_name": "Point Cloud Registration for Dental Models",
            "publication_date": "2026-11-26",
            "authorships": [],
            "primary_location": {"source": {"display_name": "arXiv (Cornell University)"}},
            "abstract_inverted_index": None,
            "ids": {},
            "type": "preprint",
        },
        {"id": "https://openalex.org/W3", "display_name": ""},
    ]
}

CROSSREF_JSON: dict[str, Any] = {
    "message": {
        "items": [
            {
                "DOI": "10.1109/TMI.2026.0001",
                "title": ["Tooth <i>segmentation</i> with transformers"],
                "author": [
                    {"given": "Ken", "family": "Ito"},
                    {"given": "Mia", "family": "Ono"},
                    {"name": "Dental AI Consortium"},
                ],
                "container-title": ["IEEE Transactions on Medical Imaging"],
                "published": {"date-parts": [[2026, 11, 20]]},
                "abstract": "<jats:p>We <jats:italic>segment</jats:italic> teeth.</jats:p>",
                "ISSN": ["0278-0062", "1558-254X"],
                "URL": "https://doi.org/10.1109/tmi.2026.0001",
            },
            {
                "DOI": "10.5555/no-abstract",
                "title": ["A study without an abstract"],
                "container-title": ["Some Journal"],
                "published": {"date-parts": [[2026, 11]]},
            },
            {"DOI": "10.5555/untitled", "title": []},
        ]
    }
}

PUBMED_XML = b"""<?xml version="1.0" ?>
<!DOCTYPE PubmedArticleSet PUBLIC "-//NLM//DTD PubMedArticle, 1st January 2025//EN" "https://dtd.nlm.nih.gov/ncbi/pubmed/out/pubmed_250101.dtd">
<PubmedArticleSet>
<PubmedArticle><MedlineCitation Status="PubMed-not-MEDLINE" Owner="NLM">
<PMID Version="1">41234567</PMID>
<Article PubModel="Print-Electronic">
<Journal><ISSN IssnType="Electronic">0300-5712</ISSN>
<JournalIssue CitedMedium="Internet"><PubDate><Year>2026</Year><Month>Dec</Month></PubDate></JournalIssue>
<Title>Journal of dentistry</Title></Journal>
<ArticleTitle>3D intraoral scans for <i>orthodontic</i> tracking.</ArticleTitle>
<ELocationID EIdType="doi" ValidYN="Y">10.1016/j.jdent.2026.105000</ELocationID>
<Abstract><AbstractText Label="OBJECTIVES">To track teeth.</AbstractText>
<AbstractText Label="METHODS">We scanned &amp; measured.</AbstractText></Abstract>
<AuthorList CompleteYN="Y"><Author ValidYN="Y"><LastName>Sato</LastName><ForeName>Hanako</ForeName>
<Initials>H</Initials></Author><Author><CollectiveName>Dental Group</CollectiveName></Author>
</AuthorList>
<ArticleDate DateType="Electronic"><Year>2026</Year><Month>11</Month><Day>24</Day></ArticleDate>
</Article></MedlineCitation>
<PubmedData><ArticleIdList><ArticleId IdType="pubmed">41234567</ArticleId>
<ArticleId IdType="doi">10.1016/j.jdent.2026.105000</ArticleId></ArticleIdList></PubmedData>
</PubmedArticle>
<PubmedArticle><MedlineCitation><PMID Version="1">41230000</PMID>
<Article><Journal><Title>Other Journal</Title><JournalIssue><PubDate><MedlineDate>2026 Nov-Dec</MedlineDate></PubDate></JournalIssue></Journal>
<ArticleTitle>No abstract here</ArticleTitle></Article></MedlineCitation></PubmedArticle>
</PubmedArticleSet>"""

JSTAGE_XML = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:prism="http://prismstandard.org/namespaces/basic/2.0/"
  xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/" xml:lang="ja">
  <result><status>0</status><message/></result>
  <title>Articles</title>
  <entry>
    <article_title><en><![CDATA[Digital Impressions in Dentistry]]></en><ja><![CDATA[歯科におけるデジタル印象]]></ja></article_title>
    <article_link><en>https://www.jstage.jst.go.jp/article/x/1/1/1_1/_article</en>
      <ja>https://www.jstage.jst.go.jp/article/x/1/1/1_1/_article/-char/ja/</ja></article_link>
    <author><en><name><![CDATA[SATO Hanako]]></name></en><ja><name><![CDATA[佐藤 花子]]></name></ja></author>
    <material_title><en><![CDATA[Journal of Dental Science]]></en><ja><![CDATA[歯科学雑誌]]></ja></material_title>
    <prism:issn>0387-2343</prism:issn>
    <prism:doi>10.11471/x.1.1</prism:doi>
    <pubyear>2026</pubyear>
    <updated>2026-11-25T09:00+09:00</updated>
  </entry>
  <entry>
    <article_title><en><![CDATA[An Old One]]></en><ja><![CDATA[古いもの]]></ja></article_title>
    <pubyear>2026</pubyear>
    <updated>2026-03-19T09:00+09:00</updated>
  </entry>
</feed>""".encode()

JSTAGE_NONE = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"><result><status>ERR_001</status></result>
<entry><title/><link/></entry></feed>"""

JSTAGE_BAD = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"><result><status>ERR_014</status></result></feed>"""

RSS_FEED = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/"
  xmlns:prism="http://prismstandard.org/namespaces/basic/2.0/">
<channel><title>Medical Image Analysis</title><link>https://example.org/mia</link>
<item><title>Teeth &lt;b&gt;in 3D&lt;/b&gt;</title><link>https://example.org/mia/1</link>
<description>&lt;p&gt;Abstract one.&lt;/p&gt;</description>
<dc:creator>Ito K</dc:creator><dc:creator>Ono M</dc:creator>
<prism:doi>10.1016/j.media.2026.103000</prism:doi>
<prism:publicationName>Medical Image Analysis</prism:publicationName>
<pubDate>Wed, 25 Nov 2026 10:00:00 GMT</pubDate></item>
<item><title>Old paper</title><link>https://example.org/mia/0</link>
<pubDate>Mon, 02 Nov 2026 10:00:00 GMT</pubDate></item>
<item><title>Undated paper</title><link>https://doi.org/10.1016/j.media.2026.103001</link></item>
</channel></rss>"""

ATOM_FEED = b"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"><title>Dental Journal (Atom)</title>
<entry><title>Atom paper</title><link rel="alternate" href="https://example.org/atom/1"/>
<author><name>Kim J</name></author><updated>2026-11-27T00:00:00Z</updated>
<summary>Atom abstract.</summary></entry></feed>"""

RDF_FEED = b"""<?xml version="1.0" encoding="UTF-8"?>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" xmlns="http://purl.org/rss/1.0/"
  xmlns:dc="http://purl.org/dc/elements/1.1/">
<channel rdf:about="https://example.org/rdf"><title>RDF Journal</title></channel>
<item rdf:about="https://example.org/rdf/1"><title>RDF paper</title><link>https://example.org/rdf/1</link>
<dc:date>2026-11-28</dc:date><dc:identifier>doi:10.9999/rdf.1</dc:identifier></item>
</rdf:RDF>"""

BOMB = b"""<?xml version="1.0"?>
<!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;">]>
<rss version="2.0"><channel><title>&lol2;</title></channel></rss>"""


def _spec(**fields: Any) -> SearchSpec:
    values: dict[str, Any] = {
        "keywords": ("intraoral scan", "tooth tracking"),
        "since": NOW - timedelta(days=7),
        "until": NOW,
    }
    values.update(fields)
    return SearchSpec(**values)


# --- parsers -------------------------------------------------------------------------------------


def test_arxiv_atom_is_read() -> None:
    found = papers.parse_arxiv(parse_xml(ARXIV_XML))
    assert [c.arxiv_id for c in found] == ["2611.01234", "2611.05678"]
    first = found[0]
    assert first.title == "Tracking Teeth in Intraoral Video"
    assert first.abstract == "We track teeth in video."
    assert first.authors == ["Alice Smith", "Bob Tanaka"]
    assert first.url == "https://arxiv.org/abs/2611.01234"
    assert first.venue == "arXiv (cs.CV)"
    assert first.published == "2026-11-25"
    assert first.doi == "10.1000/xyz123"
    assert "arxiv:2611.01234" in first.keys()
    with pytest.raises(SourceError):
        papers.parse_arxiv(parse_xml(ARXIV_ERROR))


def test_arxiv_query_has_phrases_categories_and_dates() -> None:
    query = papers.arxiv_query(_spec(arxiv_categories=("cs.CV", "eess.IV")))
    assert query == (
        '(all:"intraoral scan" OR all:"tooth tracking") AND (cat:cs.CV OR cat:eess.IV) '
        "AND submittedDate:[202611220900 TO 202611290900]"
    )
    assert papers.arxiv_query(_spec(keywords=())) is None
    # Quotes and brackets in a phrase are dropped: it stays one quoted phrase.
    assert papers.arxiv_query(_spec(keywords=('a" OR (b',))) == (
        '(all:"a OR b") AND submittedDate:[202611220900 TO 202611290900]'
    )


def test_openalex_json_is_read() -> None:
    found = papers.parse_openalex(OPENALEX_JSON)
    assert len(found) == 2
    first, second = found
    assert first.doi == "10.1016/j.jdent.2026.105000"
    assert first.url == "https://doi.org/10.1016/j.jdent.2026.105000"
    assert first.abstract == "We scanned teeth."
    assert first.pmid == "41234567"
    assert first.venue == "Journal of Dentistry"
    assert first.issn == ["0300-5712"]
    assert second.arxiv_id == "2611.05678"  # from the arXiv DOI
    assert second.abstract == ""


def test_crossref_json_is_read() -> None:
    found = papers.parse_crossref(CROSSREF_JSON, watched=True)
    assert [c.doi for c in found] == ["10.1109/tmi.2026.0001", "10.5555/no-abstract"]
    first = found[0]
    assert first.title == "Tooth segmentation with transformers"
    assert first.abstract == "We segment teeth."
    assert first.authors == ["Ken Ito", "Mia Ono", "Dental AI Consortium"]
    assert first.published == "2026-11-20"
    assert first.watched
    assert found[1].abstract == "" and found[1].published == "2026-11"


def test_pubmed_xml_is_read() -> None:
    found = papers.parse_pubmed(parse_xml(PUBMED_XML), watched_issns=["0300-5712"])
    assert [c.pmid for c in found] == ["41234567", "41230000"]
    first = found[0]
    assert first.title == "3D intraoral scans for orthodontic tracking."
    assert first.abstract == "OBJECTIVES: To track teeth. METHODS: We scanned & measured."
    assert first.authors == ["Sato H", "Dental Group"]
    assert first.venue == "Journal of dentistry"
    assert first.published == "2026-11-24"
    assert first.doi == "10.1016/j.jdent.2026.105000"
    assert first.url == "https://pubmed.ncbi.nlm.nih.gov/41234567/"
    assert first.watched and not found[1].watched
    assert found[1].published == "2026"
    assert papers.parse_pubmed_ids({"esearchresult": {"idlist": ["1", "x", 2]}}) == ["1", "2"]


def test_jstage_xml_is_read() -> None:
    found = papers.parse_jstage(parse_xml(JSTAGE_XML), since=date(2026, 11, 22))
    assert len(found) == 1  # the March one is older than the period
    paper = found[0]
    assert paper.title == "歯科におけるデジタル印象"
    assert paper.alt_title == "Digital Impressions in Dentistry"
    assert paper.authors == ["佐藤 花子"]
    assert paper.venue == "歯科学雑誌"
    assert paper.doi == "10.11471/x.1.1"
    assert paper.url == "https://www.jstage.jst.go.jp/article/x/1/1/1_1/_article/-char/ja/"
    assert paper.abstract == ""
    english = papers.parse_jstage(parse_xml(JSTAGE_XML), since=date(2026, 11, 22), language="en")
    assert english[0].title == "Digital Impressions in Dentistry"
    assert english[0].venue == "Journal of Dental Science"
    assert papers.parse_jstage(parse_xml(JSTAGE_NONE)) == []
    with pytest.raises(SourceError):
        papers.parse_jstage(parse_xml(JSTAGE_BAD))


def test_journal_feeds_are_read() -> None:
    rss = papers.parse_journal_feed(RSS_FEED)
    assert [c.title for c in rss] == ["Teeth in 3D", "Old paper", "Undated paper"]
    first = rss[0]
    assert first.doi == "10.1016/j.media.2026.103000"
    assert first.authors == ["Ito K", "Ono M"]
    assert first.venue == "Medical Image Analysis"
    assert first.abstract == "Abstract one."
    assert first.published == "2026-11-25"
    assert first.watched and first.source == papers.FEED
    assert rss[2].doi == "10.1016/j.media.2026.103001"  # from a doi.org link
    atom = papers.parse_journal_feed(ATOM_FEED, name="Dental J")
    assert atom[0].venue == "Dental J" and atom[0].authors == ["Kim J"]
    assert atom[0].url == "https://example.org/atom/1"
    rdf = papers.parse_journal_feed(RDF_FEED)
    assert rdf[0].doi == "10.9999/rdf.1" and rdf[0].venue == "RDF Journal"
    with pytest.raises(UnsafeXml):
        papers.parse_journal_feed(BOMB)


def test_sciencedirect_listing_is_authors_and_date_not_an_abstract() -> None:
    feed = b"""<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>
<title>ScienceDirect Publication: Journal of Dentistry</title>
<item><title><![CDATA[Marginal adaptation of ceramic veneers]]></title>
<link>https://www.sciencedirect.com/science/article/pii/S0300571226007270?dgcid=rss_sd_all</link>
<description><![CDATA[<p>Publication date: February 2027</p><p><b>Source:</b> Journal of Dentistry, Volume 177</p><p>Author(s): Keunbada Son, Yuseong Sim</p>]]></description>
</item></channel></rss>"""
    (entry,) = papers.parse_journal_feed(feed, name="Journal of Dentistry")
    assert entry.abstract == ""
    assert entry.authors == ["Keunbada Son", "Yuseong Sim"]
    assert entry.published == "2027-02"
    assert entry.venue == "Journal of Dentistry"


# --- merging, trimming ---------------------------------------------------------------------------


def _c(source: str, title: str, **fields: Any) -> Candidate:
    return Candidate(source=source, title=title, **fields)


def test_dedupe_across_sources() -> None:
    merged = papers.dedupe(
        [
            _c("arxiv", "Point Cloud Registration for Dental Models", arxiv_id="2611.05678"),
            _c("openalex", "Point cloud registration for dental models!", abstract="Long one."),
            _c("crossref", "Teeth", doi="10.1/A"),
            _c("pubmed", "Teeth (journal version)", doi="10.1/a", pmid="77", abstract="PM"),
            _c("openalex", "Something else entirely here", pmid="77"),
            _c("jstage", "Editorial"),
            _c("crossref", "Editorial"),  # too short a title to be an identity
        ]
    )
    assert len(merged) == 4
    registration = merged[0]
    assert registration.abstract == "Long one."
    assert registration.found_in == ["arxiv", "openalex"]
    teeth = merged[1]
    assert teeth.pmid == "77" and teeth.found_in == ["crossref", "pubmed", "openalex"]
    assert [m.title for m in merged[2:]] == ["Editorial", "Editorial"]


def test_select_drops_posted_caps_sources_and_puts_watched_first() -> None:
    many = [_c("arxiv", f"arXiv paper number {i:03d} about teeth") for i in range(30)]
    crossref = [_c("crossref", f"Crossref paper number {i:03d} about teeth") for i in range(5)]
    watched = [_c("crossref", "A watched journal's new paper on teeth", watched=True)]
    posted = set(many[0].keys())
    chosen = papers.select(many + crossref + watched, posted=posted, total=12, per_source=8)
    assert chosen[0].watched
    assert many[0] not in chosen  # posted already
    assert sum(1 for c in chosen if c.source == "arxiv") == 6
    assert sum(1 for c in chosen if c.source == "crossref") == 6
    assert len(chosen) == 12
    # A per-source cap: one source alone gives at most per_source.
    assert len(papers.select(many, posted=set(), per_source=20, total=60)) == 20


def test_watched_by_issn_or_name() -> None:
    marked = papers.mark_watched(
        [
            _c("openalex", "One", issn=["0300-5712"]),
            _c("crossref", "Two", venue="Medical Image Analysis"),
            _c("crossref", "Three", venue="Other"),
        ],
        [Venue("Journal of Dentistry", issn="0300-5712"), Venue("Medical image analysis")],
    )
    assert [c.watched for c in marked] == [True, True, False]


def test_trim_and_window() -> None:
    trimmed = papers.trim(_c("arxiv", "T", abstract="x" * 1000, authors=[str(i) for i in range(9)]))
    assert len(trimmed.abstract) == papers.ABSTRACT_CHARS and trimmed.abstract.endswith("…")
    assert len(trimmed.authors) == 6
    since, until = papers.window(last_covered=None, now=NOW)
    assert until - since == timedelta(days=7)
    since, _ = papers.window(last_covered=NOW - timedelta(days=1), now=NOW)
    assert NOW - since == timedelta(days=3)  # two days of overlap
    since, _ = papers.window(last_covered=NOW - timedelta(days=90), now=NOW)
    assert NOW - since == timedelta(days=31)


# --- the HTTP side -------------------------------------------------------------------------------


def _transport(seen: list[httpx.Request], routes: dict[str, Any]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        body = routes.get(request.url.host)
        if body is None:
            return httpx.Response(503)
        if isinstance(body, bytes):
            return httpx.Response(200, content=body)
        return httpx.Response(200, json=body)

    return httpx.MockTransport(handler)


async def _no_sleep(_: float) -> None:
    return None


async def test_sources_are_asked_politely_and_one_failure_does_not_stop_the_rest() -> None:
    seen: list[httpx.Request] = []
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    http = papers.PaperHttp(
        user_agent="Taylis-Papers/test",
        contact_email="lab@example.org",
        transport=_transport(
            seen, {"export.arxiv.org": ARXIV_XML, "api.openalex.org": OPENALEX_JSON}
        ),
        sleep=sleep,
    )
    spec = _spec(venues=(Venue("J Dent", issn="0300-5712"),))
    results = {
        r.source: r for r in await papers.gather(http, spec, ["arxiv", "openalex", "crossref"])
    }
    assert len(results["arxiv"].candidates) == 2
    assert len(results["openalex"].candidates) == 4  # the phrases, then the watched ISSN
    assert all(c.watched for c in results["openalex"].candidates[2:])
    assert results["crossref"].error == "HTTP 503"
    assert all(r.headers["user-agent"] == "Taylis-Papers/test" for r in seen)
    crossref = [r for r in seen if r.url.host == "api.crossref.org"]
    assert crossref[0].url.params["mailto"] == "lab@example.org"
    openalex = [r for r in seen if r.url.host == "api.openalex.org"]
    assert "mailto" not in openalex[0].url.params  # OpenAlex no longer asks for it
    assert openalex[1].url.params["filter"].startswith("primary_location.source.issn:0300-5712")
    # The second OpenAlex request waited for its host's spacing.
    assert waits and max(waits) <= papers.HOST_GAPS["api.openalex.org"]


async def test_arxiv_requests_are_three_seconds_apart() -> None:
    clock = [0.0]
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)
        clock[0] += seconds

    http = papers.PaperHttp(
        user_agent="t",
        transport=_transport([], {"export.arxiv.org": ARXIV_XML}),
        sleep=sleep,
        clock=lambda: clock[0],
    )
    await papers.fetch_arxiv(http, _spec())
    await papers.fetch_arxiv(http, _spec())
    assert waits == [pytest.approx(3.0)]


async def test_pubmed_uses_esearch_then_efetch() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("esearch.fcgi"):
            ids = ["41234567"] if "[is]" not in request.url.params["term"] else ["41230000"]
            return httpx.Response(200, json={"esearchresult": {"idlist": ids}})
        return httpx.Response(200, content=PUBMED_XML)

    http = papers.PaperHttp(user_agent="t", transport=httpx.MockTransport(handler), sleep=_no_sleep)
    result = await papers.fetch_pubmed(http, _spec(venues=(Venue("J", issn="0300-5712"),)))
    assert [c.pmid for c in result.candidates] == ["41234567", "41230000"]
    assert seen[0].url.params["tool"] == "taylis" and "email" not in seen[0].url.params
    assert seen[0].url.params["term"] == "(intraoral scan) OR (tooth tracking)"
    assert seen[1].url.params["term"] == "0300-5712[is]"
    assert seen[2].url.params["id"] == "41234567,41230000"


async def test_feed_urls_go_through_the_ssrf_guard() -> None:
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        return httpx.Response(200, content=RSS_FEED)

    guarded = build_feed_fetcher(
        timeout_seconds=2, max_bytes=100_000, user_agent="t", transport=httpx.MockTransport(handler)
    )
    with pytest.raises(UrlNotAllowed):
        await guarded("http://127.0.0.1/feed.xml", None, None)
    http = papers.PaperHttp(user_agent="t", feed_fetch=guarded, sleep=_no_sleep)
    spec = _spec(
        feeds=(("http://127.0.0.1/feed.xml", "Local"), ("http://localhost/x", None)),
    )
    result = await papers.fetch_feeds(http, spec)
    assert result.candidates == []
    assert result.error and "Local: 公開のアドレスではありません" in result.error
    assert requested == []  # nothing left the server


async def test_feeds_keep_the_period_and_undated_entries() -> None:
    async def fetch(url: str, etag: str | None, modified: str | None) -> FeedResponse:
        return FeedResponse(status=200, url=url, body=RSS_FEED)

    http = papers.PaperHttp(user_agent="t", feed_fetch=fetch, sleep=_no_sleep)
    result = await papers.fetch_feeds(http, _spec(feeds=(("https://example.org/rss", None),)))
    assert [c.title for c in result.candidates] == ["Teeth in 3D", "Undated paper"]


# --- the model's answer --------------------------------------------------------------------------


def test_only_listed_numbers_are_taken() -> None:
    answer = digest.parse_answer(
        "```json\n"
        + json.dumps(
            {
                "picks": [
                    {"n": 2, "summary": "A\nB\nC\nD", "relation": "関係\nあり"},
                    {"n": 99, "summary": "invented", "relation": "x"},
                    {"n": 0, "summary": "zero"},
                    {"n": "1", "summary": "one"},
                    {"n": 2, "summary": "again"},
                    {"n": True, "summary": "bool"},
                    "junk",
                ]
            },
            ensure_ascii=False,
        )
        + "\n```",
        count=3,
        max_items=5,
    )
    assert [p.index for p in answer.picks] == [1, 0]
    assert answer.picks[0].summary == "A\nB\nC"
    assert answer.picks[0].relation == "関係 あり"
    assert answer.rejected == 5


def test_max_items_and_bad_answers() -> None:
    text = json.dumps({"picks": [{"n": i} for i in range(1, 8)]})
    assert len(digest.parse_answer(text, count=10, max_items=3).picks) == 3
    for bad in ("no json at all", '{"picks": "nope"}', "{not json}", "[1, 2]"):
        with pytest.raises(digest.AnswerError):
            digest.parse_answer(bad, count=3, max_items=3)
    assert digest.parse_answer('{"picks": []}', count=3, max_items=3).picks == []


def test_web_search_extras_need_a_cited_url() -> None:
    text = json.dumps(
        {
            "picks": [{"n": 1, "summary": "s", "relation": "r"}],
            "extra": [
                {"title": "Cited", "url": "https://example.org/paper/", "summary": "s"},
                {"title": "Made up", "url": "https://made.up/paper", "summary": "s"},
            ],
        }
    )
    answer = digest.parse_answer(
        text, count=1, max_items=5, cited_urls=["https://example.org/paper"]
    )
    assert [e.title for e in answer.extras] == ["Cited"]
    assert answer.rejected == 1
    # Without web search, no extra at all.
    assert digest.parse_answer(text, count=1, max_items=5).extras == []


# --- the post ------------------------------------------------------------------------------------


def _entries(
    n: int, *, source: str = "arxiv", summary: str = "要約の文。"
) -> list[digest.PostEntry]:
    return [
        digest.PostEntry(
            title=f"Paper [{i}] *bold*",
            url=f"https://doi.org/10.1/{i}(x)",
            authors="A, B, C ほか",
            venue="Journal",
            published="2026-11-25",
            summary=summary,
            relation="歯の追跡に使える",
            source=source,
        )
        for i in range(n)
    ]


def test_post_text() -> None:
    weekly = digest.render_post(_entries(2), language="ja", period="weekly", limit=20_000)
    assert weekly.startswith("**今週の論文ピックアップ（2 件）**")
    assert (
        "**1.** [Paper (0) *bold*](https://doi.org/10.1/0%28x%29) — A, B, C ほか, Journal, 2026-11-25"
        in weekly
    )
    assert "研究室との関係：歯の追跡に使える" in weekly
    assert "J-STAGE" not in weekly
    daily = digest.render_post(
        _entries(1, source="jstage"), language="en", period="daily", limit=20_000
    )
    assert daily.startswith("**Today's paper picks (1)**")
    assert "Relevance to the lab: " in daily
    assert daily.endswith(digest.JSTAGE_CREDIT)
    assert (
        digest.empty_post("ja", "weekly")
        == "今週の論文ピックアップ：新しく紹介する論文はありませんでした。"
    )


def test_a_long_post_shortens_summaries_but_keeps_every_link() -> None:
    entries = _entries(10, summary="長い要約。" * 80)
    full = digest.render_post(entries, language="ja", period="weekly", limit=20_000)
    short = digest.render_post(entries, language="ja", period="weekly", limit=2500)
    assert len(full) > 2500 >= len(short)
    for i in range(10):
        assert f"https://doi.org/10.1/{i}%28x%29" in short


def test_candidate_text_for_the_model() -> None:
    block = digest.candidate_block(
        3,
        _c(
            "crossref",
            "Title",
            venue="IEEE TMI",
            published="2026-11-20",
            watched=True,
            found_in=["crossref", "openalex"],
            authors=["A", "B"],
        ),
        "ja",
    )
    assert block.startswith("[3] 題名: Title")
    assert "掲載: IEEE TMI (2026-11-20)" in block
    assert "見つけた所: Crossref, OpenAlex" in block
    assert "注目: はい" in block
    assert "要旨: なし (題名と掲載先だけで判断してください)" in block
    prompt = digest.user_prompt(
        instructions="歯の 3D",
        keywords=["intraoral scan"],
        venues=["J Dent"],
        candidates=[_c("arxiv", "T")],
        max_items=4,
        language="en",
        web_search=False,
    )
    assert "<lab_interests>\n歯の 3D\n</lab_interests>" in prompt
    assert "最大 4 件" in prompt and "英語 (English)" in prompt
    assert '"extra"' not in prompt
    assert '"extra"' in digest.user_prompt(
        instructions="",
        keywords=[],
        venues=[],
        candidates=[],
        max_items=1,
        language="ja",
        web_search=True,
    )
