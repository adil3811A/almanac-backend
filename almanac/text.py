"""Turning HTML into plain text, and web addresses into comparable ones."""
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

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
