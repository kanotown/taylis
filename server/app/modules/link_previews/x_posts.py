"""Posts on X (docs/LINK_PREVIEWS.md §2.1). x.com answers unknown clients with an empty page titled
"X", so a post is read from X's public oEmbed endpoint instead: the author and the text, no
picture. The other pages of X (profiles, searches) have nothing to show and get no card."""

import json
import re
from html.parser import HTMLParser
from urllib.parse import urlencode, urlsplit

from app.modules.link_previews.parser import PageMeta, clean

OEMBED_URL = "https://publish.x.com/oembed"
_HOSTS = {
    f"{prefix}{domain}" for prefix in ("", "www.", "mobile.") for domain in ("x.com", "twitter.com")
}
_POST = re.compile(r"^/(?:i/web|([A-Za-z0-9_]{1,15}))/status(?:es)?/([0-9]{1,20})(?:/|$)")
_PICTURE = re.compile(r"\s*\bpic\.(?:twitter|x)\.com/\w+")


def _is_x(url: str) -> bool:
    return (urlsplit(url).hostname or "") in _HOSTS


def oembed_url(url: str) -> str | None:
    """The oEmbed address of a link to a post; None for any other link."""
    match = _POST.match(urlsplit(url).path) if _is_x(url) else None
    if match is None:
        return None
    post = f"https://x.com/{match.group(1) or 'i'}/status/{match.group(2)}"
    return f"{OEMBED_URL}?{urlencode({'url': post, 'omit_script': '1', 'dnt': '1'})}"


def is_blank_page(url: str, title: str | None, description: str | None) -> bool:
    """The page X gives to clients it does not know: the title "X" and nothing else."""
    return _is_x(url) and not description and (title or "").strip() in ("", "X", "Twitter")


class _PostText(HTMLParser):
    """The text of the first <p> of the embed's blockquote."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.text = ""
        self._in = False
        self._done = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "p" and not self._done:
            self._in = True
        elif tag == "br" and self._in:
            self.text += "\n"

    def handle_endtag(self, tag: str) -> None:
        if tag == "p" and self._in:
            self._in, self._done = False, True

    def handle_data(self, data: str) -> None:
        if self._in:
            self.text += data


def parse_oembed(raw: str) -> PageMeta:
    """An answer that is not a post's oEmbed gives an empty PageMeta (a failed preview)."""
    try:
        data = json.loads(raw)
    except ValueError:
        return PageMeta()
    if not isinstance(data, dict):
        return PageMeta()
    name, author_url, html = (data.get(k) for k in ("author_name", "author_url", "html"))
    if not isinstance(name, str) or not name.strip():
        return PageMeta()
    handle = urlsplit(author_url).path.strip("/") if isinstance(author_url, str) else ""
    post = _PostText()
    if isinstance(html, str):
        post.feed(html)
    return PageMeta(
        title=clean(f"{name} (@{handle})" if handle else name, 200),
        description=clean(_PICTURE.sub("", post.text), 300),
        site_name="X",
    )
