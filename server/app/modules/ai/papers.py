"""Paper candidates for the paper digest (docs/AI.md §15.4): fetched from public, keyless
metadata services, read into one shape, merged and trimmed.

Sources (each a task's on / off switch): arXiv (export.arxiv.org API, Atom), OpenAlex (works API,
JSON), Crossref (REST API, JSON), PubMed (NCBI E-utilities: esearch JSON + efetch XML), J-STAGE
(WebAPI, Atom-like XML) and the journals' own RSS / Atom feeds that an administrator lists. The
known services are fixed public hosts; the feed URLs come from an administrator and go through the
link previews' SSRF guard (public addresses only, every redirect checked, time and size bounded).

Every XML document goes through the feeds' parser (`parse_xml`: entity declarations refused, no
DTD loaded). Requests to one host are spaced as each service asks (arXiv: one every 3 seconds;
Crossref's public pool: one query a second; PubMed: three a second without a key; J-STAGE: kept
slow), with a polite User-Agent that carries no personal data. A failing source is reported and
the others go on.
"""

import asyncio
import hashlib
import json
import logging
import re
import time
import unicodedata
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlsplit
from xml.etree.ElementTree import Element

import httpx

from app.modules.feeds.parser import FeedParseError, clip, parse_xml, strip_html
from app.modules.link_previews.fetcher import FeedFetcher, PreviewError, UrlNotAllowed
from app.modules.provider_keys.service import ProviderKeys

log = logging.getLogger("app.ai.papers")

ARXIV = "arxiv"
OPENALEX = "openalex"
CROSSREF = "crossref"
PUBMED = "pubmed"
JSTAGE = "jstage"
FEED = "feed"
WEB = "web"  # a page the model found with the provider's web search (docs/AI.md §15.5)
SOURCES = (ARXIV, OPENALEX, CROSSREF, PUBMED, JSTAGE)
SOURCE_LABELS = {
    ARXIV: "arXiv",
    OPENALEX: "OpenAlex",
    CROSSREF: "Crossref",
    PUBMED: "PubMed",
    JSTAGE: "J-STAGE",
    FEED: "雑誌のフィード",
    WEB: "ウェブ検索",
}

ARXIV_URL = "https://export.arxiv.org/api/query"
OPENALEX_WORKS_URL = "https://api.openalex.org/works"
OPENALEX_SOURCES_URL = "https://api.openalex.org/sources"
CROSSREF_URL = "https://api.crossref.org/works"
PUBMED_SEARCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
PUBMED_FETCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
JSTAGE_URL = "https://api.jstage.jst.go.jp/searchapi/do"
PUBMED_TOOL = "taylis"

# Seconds between two requests to one host (each service's own rule; docs/AI.md §15.4).
HOST_GAPS = {
    "export.arxiv.org": 3.0,  # arXiv API terms: one request every three seconds
    "api.crossref.org": 1.1,  # public pool: 1 query a second, 1 at a time
    "eutils.ncbi.nlm.nih.gov": 0.4,  # 3 a second without a key
    "api.jstage.jst.go.jp": 1.0,  # no number published; kept slow (terms: no heavy load)
    "api.openalex.org": 0.2,  # 10 a second without a key (1 for heavy searches)
}
NCBI_GAP_WITH_KEY = 0.12  # 10 a second with a key

# How many results one request asks for, the candidates one source may bring, the candidates
# watched venues may take, and the most sent to the model (docs/AI.md §15.4).
FETCH_PER_REQUEST = 30
PER_SOURCE_CAP = 20
WATCHED_CAP = 30
TOTAL_CAP = 60
ABSTRACT_CHARS = 400
MAX_RESPONSE_BYTES = 5 * 1024 * 1024
REQUEST_TIMEOUT = 20.0
REQUEST_DEADLINE = 45.0
# J-STAGE: the phrases and the watched journals asked for at most per run.
JSTAGE_MAX_PHRASES = 3
JSTAGE_MAX_VENUES = 5

ATOM = "http://www.w3.org/2005/Atom"
ARXIV_NS = "http://arxiv.org/schemas/atom"
PRISM = "http://prismstandard.org/namespaces/basic/2.0/"
PRISM_OLD = "http://prismstandard.org/namespaces/1.2/basic/"
DC = "http://purl.org/dc/elements/1.1/"
RSS1 = "http://purl.org/rss/1.0/"
RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
CONTENT = "http://purl.org/rss/1.0/modules/content/"

_SPACE = re.compile(r"\s+")
_DOI = re.compile(r"(10\.\d{4,9}/[^\s\"<>]+)", re.IGNORECASE)
_ARXIV_ID = re.compile(r"(\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})(v\d+)?$", re.IGNORECASE)
_ARXIV_DOI = re.compile(r"^10\.48550/arxiv\.(.+)$", re.IGNORECASE)
_QUERY_UNSAFE = re.compile(r"[\"()\[\]{}:\\]")
# A title shorter than this (normalised) is no identity of its own ("Editorial", "Correction").
TITLE_KEY_MIN = 20


# --- the shape -----------------------------------------------------------------------------------


@dataclass
class Candidate:
    """A paper as the model and the post see it. `published` is YYYY-MM-DD (or YYYY-MM, YYYY)."""

    source: str
    title: str
    url: str | None = None
    authors: list[str] = field(default_factory=list)
    venue: str | None = None
    published: str | None = None
    abstract: str = ""
    doi: str | None = None
    arxiv_id: str | None = None
    pmid: str | None = None
    issn: list[str] = field(default_factory=list)
    # From a watched journal / conference or a journal feed the administrator listed.
    watched: bool = False
    # The other-language title (J-STAGE has both).
    alt_title: str | None = None
    # Every source that found it (the first is `source`).
    found_in: list[str] = field(default_factory=list)

    def keys(self) -> list[str]:
        """Its identities, the strongest first: doi:…, arxiv:…, pmid:…, title:<hash>."""
        found: list[str] = []
        if self.doi:
            found.append("doi:" + self.doi.lower())
        if self.arxiv_id:
            found.append("arxiv:" + self.arxiv_id.lower())
        if self.pmid:
            found.append("pmid:" + self.pmid)
        title = normalise_title(self.title)
        if len(title) >= TITLE_KEY_MIN:
            found.append("title:" + hashlib.sha256(title.encode("utf-8")).hexdigest()[:24])
        return found

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "Candidate":
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in data.items() if k in known})


@dataclass
class SourceResult:
    source: str
    candidates: list[Candidate] = field(default_factory=list)
    error: str | None = None
    requests: int = 0


@dataclass(frozen=True)
class Venue:
    name: str
    issn: str | None = None
    openalex_id: str | None = None


@dataclass(frozen=True)
class SearchSpec:
    """What one run looks for."""

    keywords: tuple[str, ...]
    since: datetime
    until: datetime
    arxiv_categories: tuple[str, ...] = ()
    venues: tuple[Venue, ...] = ()
    feeds: tuple[tuple[str, str | None], ...] = ()  # (url, name)
    language: str = "ja"


def normalise_title(title: str) -> str:
    """NFKC, lower case, letters and digits only (any script): the title's identity."""
    text = unicodedata.normalize("NFKC", title).lower()
    return "".join(ch for ch in text if ch.isalnum())


def normalise_doi(value: str | None) -> str | None:
    if not value:
        return None
    match = _DOI.search(value.strip())
    if match is None:
        return None
    return match.group(1).rstrip(".,;").lower()


def arxiv_id_of(value: str | None) -> str | None:
    """2411.01234 from an abs URL, an id with a version, or an arXiv DOI (10.48550/arXiv.…)."""
    if not value:
        return None
    value = value.strip()
    doi = _ARXIV_DOI.match(value)
    if doi is not None:
        value = doi.group(1)
    value = value.rstrip("/")
    if "/abs/" in value:
        value = value.split("/abs/", 1)[1]
    match = _ARXIV_ID.search(value)
    return match.group(1) if match else None


def _clean(value: str | None) -> str:
    return _SPACE.sub(" ", value or "").strip()


def _iso_date(value: str | None) -> str | None:
    """YYYY-MM-DD of an ISO / RFC 3339 timestamp (or the date part of one)."""
    if not value:
        return None
    match = re.match(r"(\d{4})-(\d{2})-(\d{2})", value.strip())
    if match is None:
        return None
    return f"{match.group(1)}-{match.group(2)}-{match.group(3)}"


def _date_parts(parts: Sequence[Any] | None) -> str | None:
    """Crossref's [[2026, 11, 25]] (or [[2026, 11]], [[2026]]) as text."""
    if not parts:
        return None
    try:
        numbers = [int(p) for p in parts if p is not None][:3]
    except (TypeError, ValueError):
        return None
    if not numbers:
        return None
    if len(numbers) == 1:
        return f"{numbers[0]:04d}"
    if len(numbers) == 2:
        return f"{numbers[0]:04d}-{numbers[1]:02d}"
    return f"{numbers[0]:04d}-{numbers[1]:02d}-{numbers[2]:02d}"


def _text(element: Element | None) -> str:
    if element is None:
        return ""
    return _clean("".join(element.itertext()))


def _http(url: str | None) -> str | None:
    if not url:
        return None
    url = url.strip()
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc or len(url) > 2048:
        return None
    return url


def doi_url(doi: str | None) -> str | None:
    return f"https://doi.org/{doi}" if doi else None


def _query_phrase(phrase: str) -> str:
    """A search phrase without query syntax (quotes, brackets, field markers)."""
    return _clean(_QUERY_UNSAFE.sub(" ", phrase))


# --- HTTP ---------------------------------------------------------------------------------------

# (url, params, headers) -> response; tests swap the transport.
Sleep = Callable[[float], Awaitable[None]]


class SourceError(Exception):
    """One request failed (HTTP status, timeout, unreadable answer)."""


class PaperHttp:
    """The requests to the paper services: one client, timeouts, a size cap and the spacing per
    host each service asks for (kept across runs of the process)."""

    def __init__(
        self,
        *,
        user_agent: str,
        contact_email: str = "",
        openalex_key_file: str = "",
        ncbi_key_file: str = "",
        keys: ProviderKeys | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Sleep = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
        feed_fetch: FeedFetcher | None = None,
    ) -> None:
        self.user_agent = user_agent
        self.contact_email = contact_email.strip()
        # Optional keys, resolved when used (docs/AI.md §15.4, §16): the server's file, else the
        # one an administrator entered; a key added later counts without a restart. Without a
        # resolver (tests, tools): the two files only.
        self.keys = keys or ProviderKeys.files_only(
            {"openalex": openalex_key_file, "ncbi": ncbi_key_file}
        )
        self._transport = transport
        self._sleep = sleep
        self._clock = clock
        self._last: dict[str, float] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self.feed_fetch = feed_fetch

    async def openalex_key(self) -> str | None:
        return await self.keys.resolve("openalex")

    async def ncbi_key(self) -> str | None:
        return await self.keys.resolve("ncbi")

    async def _gap(self, host: str) -> float:
        if host == "eutils.ncbi.nlm.nih.gov" and await self.ncbi_key():
            return NCBI_GAP_WITH_KEY
        return HOST_GAPS.get(host, 1.0)

    async def get(
        self, url: str, params: dict[str, Any], *, headers: dict[str, str] | None = None
    ) -> bytes:
        host = urlsplit(url).hostname or ""
        lock = self._locks.setdefault(host, asyncio.Lock())
        async with lock:
            wait = self._last.get(host, -1e9) + await self._gap(host) - self._clock()
            if wait > 0:
                await self._sleep(wait)
            try:
                return await self._fetch(url, params, headers or {})
            finally:
                self._last[host] = self._clock()

    async def _fetch(self, url: str, params: dict[str, Any], headers: dict[str, str]) -> bytes:
        sent = {"User-Agent": self.user_agent, **headers}
        try:
            async with asyncio.timeout(REQUEST_DEADLINE):
                async with httpx.AsyncClient(
                    timeout=httpx.Timeout(REQUEST_TIMEOUT, connect=10.0),
                    headers=sent,
                    transport=self._transport,
                    follow_redirects=False,
                ) as client:
                    async with client.stream("GET", url, params=params) as response:
                        if response.status_code == 429:
                            raise SourceError("混み合っているため断られました (429)")
                        if response.status_code >= 400:
                            raise SourceError(f"HTTP {response.status_code}")
                        body = bytearray()
                        async for chunk in response.aiter_bytes():
                            body.extend(chunk)
                            if len(body) > MAX_RESPONSE_BYTES:
                                raise SourceError("応答が大きすぎます")
                        return bytes(body)
        except TimeoutError as exc:
            raise SourceError("時間内に応答がありませんでした") from exc
        except httpx.TimeoutException as exc:
            raise SourceError("時間内に応答がありませんでした") from exc
        except httpx.HTTPError as exc:
            raise SourceError(f"接続できませんでした ({type(exc).__name__})") from exc

    async def get_json(
        self, url: str, params: dict[str, Any], *, headers: dict[str, str] | None = None
    ) -> Any:
        raw = await self.get(url, params, headers=headers)
        try:
            return json.loads(raw)
        except ValueError as exc:
            raise SourceError("JSON として読めない応答です") from exc

    async def get_xml(self, url: str, params: dict[str, Any]) -> Element:
        raw = await self.get(url, params)
        try:
            return parse_xml(raw)
        except FeedParseError as exc:
            raise SourceError(f"XML として読めない応答です ({exc.code})") from exc


# --- arXiv ---------------------------------------------------------------------------------------


def arxiv_query(spec: SearchSpec) -> str | None:
    """arXiv's search_query: any of the phrases (in any field), within the categories, submitted
    in the period. None when there is neither a phrase nor a category."""
    parts: list[str] = []
    phrases = [p for p in (_query_phrase(k) for k in spec.keywords) if p]
    if phrases:
        parts.append(
            "(" + " OR ".join(f'all:"{p}"' if " " in p else f"all:{p}" for p in phrases) + ")"
        )
    if spec.arxiv_categories:
        parts.append("(" + " OR ".join(f"cat:{c}" for c in spec.arxiv_categories) + ")")
    if not parts:
        return None
    since = spec.since.astimezone(UTC)
    until = spec.until.astimezone(UTC)
    parts.append(f"submittedDate:[{since:%Y%m%d%H%M} TO {until:%Y%m%d%H%M}]")
    return " AND ".join(parts)


def parse_arxiv(root: Element) -> list[Candidate]:
    """The entries of an arXiv API answer (Atom). An error answer is one entry whose id is an
    api/errors URL: SourceError."""
    found: list[Candidate] = []
    for entry in root.findall(f"{{{ATOM}}}entry"):
        ident = _text(entry.find(f"{{{ATOM}}}id"))
        if "/api/errors" in ident:
            raise SourceError("arXiv: " + _text(entry.find(f"{{{ATOM}}}summary"))[:200])
        arxiv_id = arxiv_id_of(ident)
        title = _text(entry.find(f"{{{ATOM}}}title"))
        if not title or arxiv_id is None:
            continue
        primary = entry.find(f"{{{ARXIV_NS}}}primary_category")
        category = primary.get("term") if primary is not None else None
        found.append(
            Candidate(
                source=ARXIV,
                title=title,
                url=f"https://arxiv.org/abs/{arxiv_id}",
                authors=[
                    _text(a.find(f"{{{ATOM}}}name"))
                    for a in entry.findall(f"{{{ATOM}}}author")
                    if _text(a.find(f"{{{ATOM}}}name"))
                ],
                venue=f"arXiv ({category})" if category else "arXiv",
                published=_iso_date(_text(entry.find(f"{{{ATOM}}}published"))),
                abstract=_text(entry.find(f"{{{ATOM}}}summary")),
                doi=normalise_doi(_text(entry.find(f"{{{ARXIV_NS}}}doi"))),
                arxiv_id=arxiv_id,
            )
        )
    return found


async def fetch_arxiv(http: PaperHttp, spec: SearchSpec) -> SourceResult:
    result = SourceResult(ARXIV)
    query = arxiv_query(spec)
    if query is None:
        return result
    params = {
        "search_query": query,
        "sortBy": "submittedDate",
        "sortOrder": "descending",
        "start": 0,
        "max_results": FETCH_PER_REQUEST,
    }
    result.requests += 1
    result.candidates = parse_arxiv(await http.get_xml(ARXIV_URL, params))
    return result


# --- OpenAlex ------------------------------------------------------------------------------------

OPENALEX_SELECT = (
    "id,doi,display_name,publication_date,authorships,primary_location,"
    "abstract_inverted_index,ids,type"
)
OPENALEX_TYPES = "type:article|preprint|review|letter"


def openalex_abstract(index: Any) -> str:
    """The abstract from OpenAlex's inverted index ({word: [positions]})."""
    if not isinstance(index, dict):
        return ""
    words: dict[int, str] = {}
    for word, positions in index.items():
        if not isinstance(positions, list):
            continue
        for position in positions:
            if isinstance(position, int) and 0 <= position < 5000:
                words[position] = word
    return _clean(" ".join(words[p] for p in sorted(words)))


def parse_openalex(data: Any, *, watched: bool = False) -> list[Candidate]:
    found: list[Candidate] = []
    for work in (data or {}).get("results") or []:
        if not isinstance(work, dict):
            continue
        title = _clean(work.get("display_name") or work.get("title"))
        if not title:
            continue
        location = work.get("primary_location") or {}
        source = location.get("source") or {}
        ids = work.get("ids") or {}
        doi = normalise_doi(work.get("doi"))
        pmid_url = ids.get("pmid") or ""
        pmid = pmid_url.rstrip("/").rsplit("/", 1)[-1] if pmid_url else None
        issns = [i for i in (source.get("issn") or []) if isinstance(i, str)]
        authors = [
            _clean((a.get("author") or {}).get("display_name"))
            for a in (work.get("authorships") or [])
            if isinstance(a, dict) and (a.get("author") or {}).get("display_name")
        ]
        found.append(
            Candidate(
                source=OPENALEX,
                title=strip_html(title),
                url=doi_url(doi) or _http(location.get("landing_page_url")) or work.get("id"),
                authors=authors,
                venue=_clean(source.get("display_name")) or None,
                published=_iso_date(work.get("publication_date")),
                abstract=openalex_abstract(work.get("abstract_inverted_index")),
                doi=doi,
                arxiv_id=arxiv_id_of(doi) if doi and doi.startswith("10.48550/") else None,
                pmid=pmid if pmid and pmid.isdigit() else None,
                issn=issns,
                watched=watched,
            )
        )
    return found


def _openalex_or(phrases: Iterable[str]) -> str:
    cleaned = [p for p in (_query_phrase(k) for k in phrases) if p]
    return " OR ".join(f'"{p}"' if " " in p else p for p in cleaned)


def _openalex_dates(spec: SearchSpec) -> str:
    return (
        f"from_publication_date:{spec.since.date().isoformat()},"
        f"to_publication_date:{spec.until.date().isoformat()},{OPENALEX_TYPES}"
    )


async def _openalex_headers(http: PaperHttp) -> dict[str, str] | None:
    key = await http.openalex_key()
    return {"Authorization": f"Bearer {key}"} if key else None


async def fetch_openalex(http: PaperHttp, spec: SearchSpec) -> SourceResult:
    """The phrases (one search), then the watched venues (by ISSN, by OpenAlex source id)."""
    result = SourceResult(OPENALEX)
    headers = await _openalex_headers(http)
    base = {"per_page": FETCH_PER_REQUEST, "select": OPENALEX_SELECT}
    if spec.keywords:
        params = {**base, "search": _openalex_or(spec.keywords), "filter": _openalex_dates(spec)}
        result.requests += 1
        data = await http.get_json(OPENALEX_WORKS_URL, params, headers=headers)
        result.candidates += parse_openalex(data)
    issns = [v.issn for v in spec.venues if v.issn][:50]
    ids = [v.openalex_id for v in spec.venues if v.openalex_id][:50]
    for field_name, values in (
        ("primary_location.source.issn", issns),
        ("primary_location.source.id", ids),
    ):
        if not values:
            continue
        params = {
            **base,
            "filter": f"{field_name}:{'|'.join(values)},{_openalex_dates(spec)}",
            "sort": "publication_date:desc",
        }
        result.requests += 1
        data = await http.get_json(OPENALEX_WORKS_URL, params, headers=headers)
        result.candidates += parse_openalex(data, watched=True)
    return result


def parse_openalex_sources(data: Any) -> list[dict[str, Any]]:
    """Journals / conferences matching a name (the admin's watch list lookup)."""
    found: list[dict[str, Any]] = []
    for source in (data or {}).get("results") or []:
        if not isinstance(source, dict) or not source.get("display_name"):
            continue
        ident = str(source.get("id") or "").rstrip("/").rsplit("/", 1)[-1]
        issns = [i for i in (source.get("issn") or []) if isinstance(i, str)]
        found.append(
            {
                "name": _clean(source["display_name"])[:200],
                "issn": source.get("issn_l") or (issns[0] if issns else None),
                "openalex_id": ident if re.fullmatch(r"S\d+", ident) else None,
                "publisher": _clean(source.get("host_organization_name")) or None,
                "type": source.get("type"),
                "works_count": source.get("works_count"),
            }
        )
    return found


async def lookup_venues(http: PaperHttp, query: str) -> list[dict[str, Any]]:
    params = {
        "search": _query_phrase(query)[:100],
        "per_page": 8,
        "select": "id,display_name,issn_l,issn,host_organization_name,type,works_count",
    }
    headers = await _openalex_headers(http)
    return parse_openalex_sources(
        await http.get_json(OPENALEX_SOURCES_URL, params, headers=headers)
    )


# --- Crossref ------------------------------------------------------------------------------------

CROSSREF_SELECT = "DOI,title,author,container-title,published,created,abstract,URL,ISSN,type"
CROSSREF_TYPES = "type:journal-article,type:proceedings-article"
# A DOI registered now for a paper published long ago (a journal putting its back issues online)
# is not news: published within this many days before the period (docs/AI.md §15.4).
CROSSREF_PUBLISHED_SLACK = timedelta(days=60)


def _crossref_author(author: Any) -> str:
    if not isinstance(author, dict):
        return ""
    if author.get("name"):
        return _clean(author["name"])
    return _clean(f"{author.get('given') or ''} {author.get('family') or ''}")


def parse_crossref(data: Any, *, watched: bool = False) -> list[Candidate]:
    found: list[Candidate] = []
    for item in ((data or {}).get("message") or {}).get("items") or []:
        if not isinstance(item, dict):
            continue
        titles = item.get("title") or []
        title = strip_html(_clean(titles[0])) if titles else ""
        doi = normalise_doi(item.get("DOI"))
        if not title or doi is None:
            continue
        venues = item.get("container-title") or []
        published = (item.get("published") or {}).get("date-parts") or [[]]
        found.append(
            Candidate(
                source=CROSSREF,
                title=title,
                url=doi_url(doi),
                authors=[a for a in map(_crossref_author, item.get("author") or []) if a],
                venue=_clean(venues[0]) if venues else None,
                published=_date_parts(published[0] if published else None),
                abstract=strip_html(item.get("abstract") or ""),
                doi=doi,
                arxiv_id=arxiv_id_of(doi) if doi.startswith("10.48550/") else None,
                issn=[i for i in (item.get("ISSN") or []) if isinstance(i, str)],
                watched=watched,
            )
        )
    return found


def _crossref_dates(spec: SearchSpec) -> str:
    published_from = (spec.since - CROSSREF_PUBLISHED_SLACK).date().isoformat()
    return (
        f"from-created-date:{spec.since.date().isoformat()},"
        f"until-created-date:{spec.until.date().isoformat()},"
        f"from-pub-date:{published_from},{CROSSREF_TYPES}"
    )


async def fetch_crossref(http: PaperHttp, spec: SearchSpec) -> SourceResult:
    """The phrases (one relevance-ranked query), then the watched journals by ISSN (one request:
    Crossref ORs filters of the same name)."""
    result = SourceResult(CROSSREF)
    base: dict[str, Any] = {"rows": FETCH_PER_REQUEST, "select": CROSSREF_SELECT}
    if http.contact_email:
        base["mailto"] = http.contact_email
    phrases = [p for p in (_query_phrase(k) for k in spec.keywords) if p]
    if phrases:
        params = {**base, "query.bibliographic": " ".join(phrases), "filter": _crossref_dates(spec)}
        result.requests += 1
        result.candidates += parse_crossref(await http.get_json(CROSSREF_URL, params))
    issns = [v.issn for v in spec.venues if v.issn][:20]
    if issns:
        params = {
            **base,
            "filter": ",".join(f"issn:{i}" for i in issns) + "," + _crossref_dates(spec),
            "sort": "created",
            "order": "desc",
        }
        result.requests += 1
        result.candidates += parse_crossref(await http.get_json(CROSSREF_URL, params), watched=True)
    return result


# --- PubMed --------------------------------------------------------------------------------------


async def _pubmed_params(http: PaperHttp) -> dict[str, Any]:
    params: dict[str, Any] = {"tool": PUBMED_TOOL}
    if http.contact_email:
        params["email"] = http.contact_email
    key = await http.ncbi_key()
    if key:
        params["api_key"] = key
    return params


def parse_pubmed_ids(data: Any) -> list[str]:
    ids = ((data or {}).get("esearchresult") or {}).get("idlist") or []
    return [str(i) for i in ids if str(i).isdigit()]


_MONTHS = {
    m: i
    for i, m in enumerate(
        ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1
    )
}


def _pubmed_date(element: Element | None) -> str | None:
    if element is None:
        return None
    year = _text(element.find("Year"))
    if not year.isdigit():
        medline = _text(element.find("MedlineDate"))
        return medline[:4] if medline[:4].isdigit() else None
    month = _text(element.find("Month"))
    month_number = int(month) if month.isdigit() else _MONTHS.get(month[:3].lower())
    if not month_number:
        return year
    day = _text(element.find("Day"))
    if day.isdigit():
        return f"{year}-{month_number:02d}-{int(day):02d}"
    return f"{year}-{month_number:02d}"


def parse_pubmed(root: Element, *, watched_issns: Iterable[str] = ()) -> list[Candidate]:
    """PubmedArticleSet (efetch, XML)."""
    watched = {i.lower() for i in watched_issns}
    found: list[Candidate] = []
    for article in root.findall("PubmedArticle"):
        citation = article.find("MedlineCitation")
        if citation is None:
            continue
        pmid = _text(citation.find("PMID"))
        body = citation.find("Article")
        if body is None or not pmid.isdigit():
            continue
        title = strip_html(_text(body.find("ArticleTitle")))
        if not title:
            continue
        parts: list[str] = []
        for part in body.findall("Abstract/AbstractText"):
            label = part.get("Label")
            text = _text(part)
            if text:
                parts.append(f"{label}: {text}" if label else text)
        authors: list[str] = []
        for author in body.findall("AuthorList/Author"):
            collective = _text(author.find("CollectiveName"))
            last = _text(author.find("LastName"))
            initials = _text(author.find("Initials"))
            name = collective or _clean(f"{last} {initials}")
            if name:
                authors.append(name)
        journal = body.find("Journal")
        venue = _text(journal.find("Title")) if journal is not None else ""
        issns = [_text(i) for i in (journal.findall("ISSN") if journal is not None else [])]
        issns = [i for i in issns if i]
        published = _pubmed_date(body.find("ArticleDate")) or _pubmed_date(
            journal.find("JournalIssue/PubDate") if journal is not None else None
        )
        doi = None
        for ident in article.findall("PubmedData/ArticleIdList/ArticleId"):
            if ident.get("IdType") == "doi":
                doi = normalise_doi(_text(ident))
        if doi is None:
            for location in body.findall("ELocationID"):
                if location.get("EIdType") == "doi":
                    doi = normalise_doi(_text(location))
        found.append(
            Candidate(
                source=PUBMED,
                title=title,
                url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                authors=authors,
                venue=venue or None,
                published=published,
                abstract=_clean(" ".join(parts)),
                doi=doi,
                pmid=pmid,
                issn=issns,
                watched=bool(watched and any(i.lower() in watched for i in issns)),
            )
        )
    return found


def _pubmed_term(phrases: Sequence[str]) -> str:
    return " OR ".join(f"({p})" for p in phrases)


async def fetch_pubmed(http: PaperHttp, spec: SearchSpec) -> SourceResult:
    """esearch for the phrases and for the watched journals' ISSNs (added to PubMed in the period:
    the Entrez date), then one efetch for the abstracts."""
    result = SourceResult(PUBMED)
    common = {
        **await _pubmed_params(http),
        "db": "pubmed",
        "datetype": "edat",
        "mindate": spec.since.strftime("%Y/%m/%d"),
        "maxdate": spec.until.strftime("%Y/%m/%d"),
        "retmax": FETCH_PER_REQUEST,
        "retmode": "json",
    }
    phrases = [p for p in (_query_phrase(k) for k in spec.keywords) if p]
    ids: list[str] = []
    if phrases:
        result.requests += 1
        data = await http.get_json(
            PUBMED_SEARCH_URL, {**common, "term": _pubmed_term(phrases), "sort": "relevance"}
        )
        ids += parse_pubmed_ids(data)
    issns = [v.issn for v in spec.venues if v.issn][:20]
    if issns:
        result.requests += 1
        term = " OR ".join(f"{i}[is]" for i in issns)
        data = await http.get_json(PUBMED_SEARCH_URL, {**common, "term": term, "sort": "pub_date"})
        ids += [i for i in parse_pubmed_ids(data) if i not in ids]
    if not ids:
        return result
    result.requests += 1
    root = await http.get_xml(
        PUBMED_FETCH_URL,
        {**await _pubmed_params(http), "db": "pubmed", "id": ",".join(ids), "retmode": "xml"},
    )
    by_id = {c.pmid: c for c in parse_pubmed(root, watched_issns=issns)}
    result.candidates = [by_id[i] for i in ids if i in by_id]  # esearch's order (relevance)
    return result


# --- J-STAGE -------------------------------------------------------------------------------------


def _lang_pair(element: Element | None) -> tuple[str, str]:
    """(ja, en) of a J-STAGE bilingual element (<x><en>…</en><ja>…</ja></x>)."""
    if element is None:
        return "", ""
    return _text(element.find(f"{{{ATOM}}}ja")), _text(element.find(f"{{{ATOM}}}en"))


def parse_jstage(
    root: Element, *, since: date | None = None, language: str = "ja", watched: bool = False
) -> list[Candidate]:
    """A J-STAGE search answer (service=3). Status ERR_001 is "no result"; any other ERR_ is a
    SourceError. Entries published on J-STAGE before `since` are left out (the API has no date
    sort, only the publication year). J-STAGE gives no abstract."""
    status = _text(root.find(f"{{{ATOM}}}result/{{{ATOM}}}status"))
    if status.startswith("ERR"):
        if status == "ERR_001":
            return []
        raise SourceError(f"J-STAGE: {status}")
    found: list[Candidate] = []
    for entry in root.findall(f"{{{ATOM}}}entry"):
        title_ja, title_en = _lang_pair(entry.find(f"{{{ATOM}}}article_title"))
        if not (title_ja or title_en):
            continue
        published = _iso_date(_text(entry.find(f"{{{ATOM}}}updated")))
        if since is not None and published is not None and published < since.isoformat():
            continue
        link_ja, link_en = _lang_pair(entry.find(f"{{{ATOM}}}article_link"))
        venue_ja, venue_en = _lang_pair(entry.find(f"{{{ATOM}}}material_title"))
        author_box = entry.find(f"{{{ATOM}}}author")
        names: list[str] = []
        if author_box is not None:
            preferred = ("ja", "en") if language == "ja" else ("en", "ja")
            for lang in preferred:
                part = author_box.find(f"{{{ATOM}}}{lang}")
                if part is not None:
                    names = [_text(n) for n in part.findall(f"{{{ATOM}}}name") if _text(n)]
                if names:
                    break
        ja_first = language == "ja"
        title = (title_ja or title_en) if ja_first else (title_en or title_ja)
        alt = (title_en if title == title_ja else title_ja) or None
        issns = [_text(entry.find(f"{{{PRISM}}}issn")), _text(entry.find(f"{{{PRISM}}}eIssn"))]
        found.append(
            Candidate(
                source=JSTAGE,
                title=title,
                alt_title=alt if alt and alt != title else None,
                url=_http((link_ja or link_en) if ja_first else (link_en or link_ja)),
                authors=names,
                venue=((venue_ja or venue_en) if ja_first else (venue_en or venue_ja)) or None,
                published=published or _text(entry.find(f"{{{ATOM}}}pubyear")) or None,
                doi=normalise_doi(_text(entry.find(f"{{{PRISM}}}doi"))),
                issn=[i for i in issns if i],
                watched=watched,
            )
        )
    return found


async def fetch_jstage(http: PaperHttp, spec: SearchSpec) -> SourceResult:
    """Each phrase in the abstracts (abst=), then each watched journal with an ISSN, from the
    period's first year; entries older than the period are left out by date."""
    result = SourceResult(JSTAGE)
    base = {"service": 3, "pubyearfrom": spec.since.year, "count": 100}
    since = spec.since.date()
    phrases = [p for p in (_query_phrase(k) for k in spec.keywords) if p][:JSTAGE_MAX_PHRASES]
    for phrase in phrases:
        result.requests += 1
        root = await http.get_xml(JSTAGE_URL, {**base, "abst": phrase})
        result.candidates += parse_jstage(root, since=since, language=spec.language)
    for venue in [v for v in spec.venues if v.issn][:JSTAGE_MAX_VENUES]:
        result.requests += 1
        root = await http.get_xml(JSTAGE_URL, {**base, "issn": venue.issn})
        result.candidates += parse_jstage(root, since=since, language=spec.language, watched=True)
    return result


# --- journal feeds (RSS / Atom) ------------------------------------------------------------------


def _first(element: Element, *paths: str) -> str:
    for path in paths:
        value = _text(element.find(path))
        if value:
            return value
    return ""


def _feed_date(value: str) -> str | None:
    value = value.strip()
    if not value:
        return None
    iso = _iso_date(value)
    if iso:
        return iso
    try:
        return parsedate_to_datetime(value).date().isoformat()
    except (TypeError, ValueError, IndexError):
        return None


def _feed_doi(item: Element, link: str | None) -> str | None:
    for path in (f"{{{PRISM}}}doi", f"{{{PRISM_OLD}}}doi", f"{{{DC}}}identifier"):
        doi = normalise_doi(_text(item.find(path)))
        if doi:
            return doi
    if link and "doi.org/" in link:
        return normalise_doi(link)
    return None


_LISTING = re.compile(
    r"^Publication date:\s*(?P<date>.+?)\s+Source:\s*(?P<source>.+?)"
    r"(?:\s+Author\(s\):\s*(?P<authors>.+))?$"
)
_MONTH_NAMES = (
    "january february march april may june july august september october november december"
).split()


def _month_year(text: str) -> str | None:
    """「February 2027」 / 「1 February 2027」 as 2027-02 / 2027-02-01."""
    match = re.search(r"(?:(\d{1,2})\s+)?([A-Za-z]+)\s+(\d{4})", text)
    if match is None or match.group(2).lower() not in _MONTH_NAMES:
        return None
    month = _MONTH_NAMES.index(match.group(2).lower()) + 1
    if match.group(1):
        return f"{match.group(3)}-{month:02d}-{int(match.group(1)):02d}"
    return f"{match.group(3)}-{month:02d}"


def _feed_item(
    item: Element, *, title: str, link: str | None, summary: str, date_text: str, venue: str | None
) -> Candidate | None:
    title = strip_html(title)
    if not title:
        return None
    authors = [_text(c) for c in item.findall(f"{{{DC}}}creator") if _text(c)]
    authors += [_text(a.find(f"{{{ATOM}}}name")) for a in item.findall(f"{{{ATOM}}}author")]
    item_venue = _first(item, f"{{{PRISM}}}publicationName", f"{{{PRISM_OLD}}}publicationName")
    doi = _feed_doi(item, link)
    abstract = strip_html(summary)
    published = _feed_date(date_text)
    # ScienceDirect's feeds describe an article as 「Publication date: February 2027 Source: …
    # Author(s): A, B」: the authors and the date, not an abstract.
    listing = _LISTING.match(abstract)
    if listing is not None:
        if not authors and listing.group("authors"):
            authors = [a.strip() for a in listing.group("authors").split(",")]
        published = published or _month_year(listing.group("date"))
        abstract = ""
    return Candidate(
        source=FEED,
        title=clip(title, 300),
        url=link or doi_url(doi),
        authors=[a for a in authors if a][:20],
        venue=item_venue or venue,
        published=published,
        abstract=abstract,
        doi=doi,
        arxiv_id=arxiv_id_of(link) if link and "arxiv.org/abs/" in link else None,
        watched=True,
    )


def parse_journal_feed(data: bytes, *, name: str | None = None) -> list[Candidate]:
    """A journal's RSS 2.0 / RSS 1.0 (RDF) / Atom feed of new articles. The venue is the item's
    prism:publicationName, else the name the administrator gave, else the feed's title."""
    root = parse_xml(data)
    found: list[Candidate | None] = []
    if root.tag == "rss":
        channel = root.find("channel")
        if channel is None:
            raise FeedParseError("not_a_feed", "An RSS document without a channel")
        venue = name or _text(channel.find("title")) or None
        for item in (channel.findall("item") or root.findall("item"))[:200]:
            found.append(
                _feed_item(
                    item,
                    title=_text(item.find("title")),
                    link=_http(_text(item.find("link"))),
                    summary=_first(item, "description", f"{{{CONTENT}}}encoded"),
                    date_text=_first(
                        item,
                        "pubDate",
                        f"{{{DC}}}date",
                        f"{{{PRISM}}}publicationDate",
                        f"{{{PRISM}}}coverDate",
                    ),
                    venue=venue,
                )
            )
    elif root.tag == f"{{{ATOM}}}feed":
        venue = name or _text(root.find(f"{{{ATOM}}}title")) or None
        for item in root.findall(f"{{{ATOM}}}entry")[:200]:
            link = None
            for candidate in item.findall(f"{{{ATOM}}}link"):
                if candidate.get("rel", "alternate") == "alternate":
                    link = _http(candidate.get("href"))
                    break
            found.append(
                _feed_item(
                    item,
                    title=_text(item.find(f"{{{ATOM}}}title")),
                    link=link,
                    summary=_first(item, f"{{{ATOM}}}summary", f"{{{ATOM}}}content"),
                    date_text=_first(item, f"{{{ATOM}}}published", f"{{{ATOM}}}updated"),
                    venue=venue,
                )
            )
    elif root.tag == f"{{{RDF}}}RDF":
        channel = root.find(f"{{{RSS1}}}channel")
        title = _text(channel.find(f"{{{RSS1}}}title")) if channel is not None else ""
        venue = name or title or None
        for item in root.findall(f"{{{RSS1}}}item")[:200]:
            found.append(
                _feed_item(
                    item,
                    title=_text(item.find(f"{{{RSS1}}}title")),
                    link=_http(_text(item.find(f"{{{RSS1}}}link")) or item.get(f"{{{RDF}}}about")),
                    summary=_first(item, f"{{{RSS1}}}description", f"{{{CONTENT}}}encoded"),
                    date_text=_first(
                        item,
                        f"{{{DC}}}date",
                        f"{{{PRISM}}}publicationDate",
                        f"{{{PRISM}}}coverDate",
                    ),
                    venue=venue,
                )
            )
    else:
        raise FeedParseError("not_a_feed", f"Not an RSS or Atom feed (root <{root.tag}>)")
    return [c for c in found if c is not None]


async def fetch_feeds(http: PaperHttp, spec: SearchSpec) -> SourceResult:
    """Each listed feed through the SSRF-guarded fetcher; entries dated before the period are left
    out (undated ones stay: what was posted already is dropped later). A failing feed is noted,
    the others go on; the source fails only when every feed did."""
    result = SourceResult(FEED)
    if not spec.feeds or http.feed_fetch is None:
        return result
    errors: list[str] = []
    since = spec.since.date().isoformat()
    for url, name in spec.feeds:
        result.requests += 1
        label = name or (urlsplit(url).hostname or url)
        try:
            response = await http.feed_fetch(url, None, None)
            entries = parse_journal_feed(response.body, name=name)
        except UrlNotAllowed:
            errors.append(f"{label}: 公開のアドレスではありません")
            continue
        except PreviewError as exc:
            errors.append(f"{label}: {exc.code}")
            continue
        except FeedParseError as exc:
            errors.append(f"{label}: {exc.code}")
            continue
        except (httpx.HTTPError, ValueError) as exc:
            errors.append(f"{label}: {type(exc).__name__}")
            continue
        result.candidates += [c for c in entries if c.published is None or c.published >= since]
    if errors:
        result.error = "; ".join(errors)[:500]
    return result


# --- all sources, merged -------------------------------------------------------------------------

Fetch = Callable[[PaperHttp, SearchSpec], Awaitable[SourceResult]]
FETCHERS: dict[str, Fetch] = {
    ARXIV: fetch_arxiv,
    OPENALEX: fetch_openalex,
    CROSSREF: fetch_crossref,
    PUBMED: fetch_pubmed,
    JSTAGE: fetch_jstage,
    FEED: fetch_feeds,
}


async def gather(
    http: PaperHttp,
    spec: SearchSpec,
    sources: Iterable[str],
    fetchers: dict[str, Fetch] | None = None,
) -> list[SourceResult]:
    """Every chosen source at once (each keeps its own host's spacing); a source that fails is
    reported with its error and the others go on."""
    table = fetchers or FETCHERS
    chosen = [s for s in sources if s in table]

    async def one(name: str) -> SourceResult:
        try:
            return await table[name](http, spec)
        except SourceError as exc:
            log.warning("paper source %s failed: %s", name, exc)
            return SourceResult(name, error=str(exc)[:300])
        except Exception as exc:  # a parser surprise must not stop the other sources
            log.exception("paper source %s failed", name)
            return SourceResult(name, error=f"予期しないエラー ({type(exc).__name__})")

    return list(await asyncio.gather(*(one(name) for name in chosen)))


def _merge_into(kept: Candidate, other: Candidate) -> Candidate:
    """`kept` completed with what `other` knows (the longer abstract, missing identifiers, a
    journal's venue over a preprint server's)."""
    venue = kept.venue
    if other.venue and (
        not venue or (venue.startswith("arXiv") and not other.venue.startswith("arXiv"))
    ):
        venue = other.venue
    return replace(
        kept,
        abstract=kept.abstract if len(kept.abstract) >= len(other.abstract) else other.abstract,
        doi=kept.doi or other.doi,
        arxiv_id=kept.arxiv_id or other.arxiv_id,
        pmid=kept.pmid or other.pmid,
        authors=kept.authors or other.authors,
        venue=venue,
        published=kept.published or other.published,
        url=kept.url or other.url,
        issn=kept.issn or other.issn,
        watched=kept.watched or other.watched,
        alt_title=kept.alt_title or other.alt_title,
        found_in=[*kept.found_in, *(s for s in other.found_in if s not in kept.found_in)],
    )


def dedupe(candidates: Iterable[Candidate]) -> list[Candidate]:
    """One candidate per paper, across all sources: two that share a DOI, an arXiv id, a PMID or
    a normalised title are one (merged into the first seen)."""
    merged: list[Candidate] = []
    by_key: dict[str, int] = {}
    for candidate in candidates:
        if not candidate.found_in:
            candidate = replace(candidate, found_in=[candidate.source])
        keys = candidate.keys()
        index = next((by_key[k] for k in keys if k in by_key), None)
        if index is None:
            index = len(merged)
            merged.append(candidate)
        else:
            merged[index] = _merge_into(merged[index], candidate)
        for key in merged[index].keys() + keys:
            by_key.setdefault(key, index)
    return merged


def mark_watched(candidates: list[Candidate], venues: Sequence[Venue]) -> list[Candidate]:
    """A candidate from a watched venue (by ISSN, or by name when the venue has no identifier)
    is watched, whichever source found it."""
    issns = {v.issn.lower() for v in venues if v.issn}
    names = {normalise_title(v.name) for v in venues if v.name}
    out: list[Candidate] = []
    for c in candidates:
        hit = (
            c.watched
            or any(i.lower() in issns for i in c.issn)
            or (bool(c.venue) and normalise_title(c.venue or "") in names)
        )
        out.append(replace(c, watched=hit) if hit != c.watched else c)
    return out


def select(
    candidates: Sequence[Candidate],
    *,
    posted: set[str],
    total: int = TOTAL_CAP,
    per_source: int = PER_SOURCE_CAP,
    watched_cap: int = WATCHED_CAP,
) -> list[Candidate]:
    """What goes to the model: none already posted; the watched ones first (taken in turn from
    each source, up to `watched_cap`), then the rest in turn from each source, no source more than
    `per_source`, `total` at most. Each source keeps its own order (relevance or date)."""
    fresh = [c for c in candidates if not any(k in posted for k in c.keys())]
    queues: dict[str, list[Candidate]] = {}
    for c in fresh:
        queues.setdefault(c.source, []).append(c)
    taken: dict[str, int] = dict.fromkeys(queues, 0)
    chosen: list[Candidate] = []
    chosen_ids: set[int] = set()

    def take_round(only_watched: bool, limit: int) -> None:
        progress = True
        while progress and len(chosen) < limit:
            progress = False
            for name, queue in queues.items():
                if len(chosen) >= limit or taken[name] >= per_source:
                    continue
                for c in queue:
                    if id(c) in chosen_ids or (only_watched and not c.watched):
                        continue
                    chosen.append(c)
                    chosen_ids.add(id(c))
                    taken[name] += 1
                    progress = True
                    break

    take_round(True, min(watched_cap, total))
    take_round(False, total)
    return chosen


def trim(candidate: Candidate, abstract_chars: int = ABSTRACT_CHARS) -> Candidate:
    return replace(
        candidate,
        title=clip(candidate.title, 300),
        abstract=clip(candidate.abstract, abstract_chars) if candidate.abstract else "",
        authors=candidate.authors[:6],
    )


def summarise_counts(results: Sequence[SourceResult]) -> dict[str, dict[str, Any]]:
    """{"arxiv": {"found": 12, "error": null}, …} for the run's record and the admin screen."""
    return {
        r.source: {"found": len(r.candidates), "error": r.error, "requests": r.requests}
        for r in results
    }


def window(
    *, last_covered: datetime | None, now: datetime, first_days: int = 7, overlap_days: int = 2
) -> tuple[datetime, datetime]:
    """The period a run looks through: from where the last successful run stopped (two days of
    overlap: services index late; what was posted is not offered again), else the last 7 days;
    never more than 31 days back."""
    if last_covered is None:
        since = now - timedelta(days=first_days)
    else:
        since = last_covered - timedelta(days=overlap_days)
    return max(since, now - timedelta(days=31)), now
