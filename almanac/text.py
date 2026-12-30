"""Turning HTML into plain text, and web addresses into comparable ones."""
import html as entities
import re
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from selectolax.lexbor import LexborHTMLParser as HTMLParser

_TRACKING = re.compile(r"^(utm_.*|fbclid|gclid|dclid|msclkid|mc_[ce]id|igshid|ref|ref_src|ref_url|cmpid|guestaccesskey)$", re.I)
_NOISE = "script, style, noscript, svg, nav, header, footer, aside, form, button, figure, template"


def squash(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def strip_html(html: str) -> str:
    if "<" not in html:
        return squash(html)
    return squash(HTMLParser(html).text(separator=" "))


def clean_url(url: str) -> str:
    """The same page without tracking parts or a #fragment. Still safe to open."""
    parts = urlsplit(url.strip())
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not _TRACKING.match(k)]
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path or "/", urlencode(query), ""))


def url_key(url: str) -> str:
    """For comparing only: also ignores http/https, www and a trailing slash."""
    parts = urlsplit(clean_url(url))
    query = f"?{parts.query}" if parts.query else ""
    return parts.netloc.removeprefix("www.") + parts.path.rstrip("/") + query


def domain(url: str) -> str:
    return (urlsplit(url).hostname or "").removeprefix("www.")


def on_domain(url: str, domains: list[str]) -> bool:
    host = domain(url)
    return any(host == d or host.endswith("." + d) for d in domains)


def preview_image(html: str, page_url: str, skip_domains: list[str]) -> str:
    """The https address of the picture a page offers for link previews, or "" if there is none to use."""
    tree = HTMLParser(html)
    for name in ("og:image", "og:image:secure_url", "twitter:image"):
        for node in tree.css(f'meta[property="{name}"], meta[name="{name}"]'):
            try:
                url = urljoin(page_url, (node.attributes.get("content") or "").strip())
                parts = urlsplit(url)
                if (parts.scheme == "https" and parts.hostname and not parts.username and len(url) <= 2000
                        and not re.search(r"\s", url) and url != page_url and not on_domain(url, skip_domains)):
                    return url
            except ValueError:  # not a usable address
                continue
    return ""


def page_description(html: str) -> str:
    """The short text a page itself offers for link previews, word for word, or "" if there is none."""
    tree = HTMLParser(html)
    for name in ("og:description", "description", "twitter:description"):
        for node in tree.css(f'meta[property="{name}"], meta[name="{name}"]'):
            # Some sites escape it twice, or leave tags in it.
            text = strip_html(entities.unescape(node.attributes.get("content") or ""))
            if text:
                return text
    return ""


def opening(text: str, limit: int) -> str:
    """The first whole sentences that fit in the limit, unchanged. A longer first sentence is cut at a word."""
    text = squash(text)
    if len(text) <= limit:
        return text
    ends = [m.end() for m in re.finditer(r"[.!?][\"”’)]*(?=\s+[\"“‘(]?[A-Z0-9])", text[:limit + 40]) if m.end() <= limit]
    # A very early stop is often an abbreviation such as "Dr." and says too little.
    if ends and ends[-1] >= limit // 4:
        return text[:ends[-1]]
    return text[:limit - 1].rsplit(" ", 1)[0].rstrip(" ,;:–—-") + "…"


def count_paragraphs(text: str) -> int:
    """Of article_text(). Short lines are list points and headings."""
    return sum(len(line) > 80 for line in text.split("\n"))


def article_text(html: str) -> str:
    """The readable part of an article page, one paragraph per line."""
    tree = HTMLParser(html)
    meta = tree.css_first('meta[property="og:description"], meta[name="description"]')
    description = squash(meta.attributes.get("content") or "") if meta else ""
    for node in tree.css(_NOISE):
        node.decompose()
    best = ""
    for selector in ("article", "main", "body"):
        for root in tree.css(selector):
            lines = [squash(n.text(separator=" ")) for n in root.css("p, h2, h3, li")]
            # Very short lines are menus, dates and buttons.
            text = "\n".join(dict.fromkeys(line for line in lines if len(line) > 40))
            if len(text) > len(best):
                best = text
        if len(best) > 500:
            break
    return best if len(best) >= len(description) else description
