"""Polite HTTP: robots.txt, retries, a hard time limit, a size limit, public addresses only."""
import ipaddress
import logging
import socket
import time
from urllib.parse import urlsplit

import httpx
from protego import Protego

log = logging.getLogger(__name__)

USER_AGENT = "AlmanacBot/0.1"
MAX_BYTES = 8_000_000


class FetchError(Exception):
    pass


def _require_public_address(request: httpx.Request) -> None:
    """Links come from strangers, so never let one point at our own network.

    Runs for every request, redirects included.
    """
    if request.url.scheme not in ("http", "https"):
        raise FetchError(f"unsupported address: {request.url.scheme}")
    host = request.url.host
    try:
        found = socket.getaddrinfo(host, None)
    except OSError as e:
        raise httpx.ConnectError(f"cannot resolve {host}") from e
    for *_, address in found:
        if not ipaddress.ip_address(address[0].split("%")[0]).is_global:
            raise FetchError(f"{host} is not a public address")


class Fetcher:
    def __init__(self, timeout: float = 30, retries: int = 2, transport: httpx.BaseTransport | None = None,
                 backoff: float = 1.0):
        self.timeout = timeout
        self.retries = retries
        self.backoff = backoff
        self._robots: dict[str, Protego] = {}
        # A custom transport means a test, where no real address is looked up.
        hooks = {} if transport else {"request": [_require_public_address]}
        self._client = httpx.Client(
            follow_redirects=True, transport=transport,
            headers={"User-Agent": USER_AGENT}, event_hooks=hooks,
        )

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self._client.close()

    def get(self, url: str, params: dict | None = None, timeout: float | None = None,
            retries: int | None = None) -> httpx.Response:
        limits = (timeout or self.timeout, self.retries if retries is None else retries)
        full = str(httpx.URL(url, params=params) if params else httpx.URL(url))
        if not self._allowed(full, *limits):
            raise FetchError(f"robots.txt does not allow {full}")
        response = self._request(full, *limits)
        if response.status_code != 200:
            raise FetchError(f"HTTP {response.status_code} from {urlsplit(full).netloc}")
        return response

    def _allowed(self, url: str, timeout: float, retries: int) -> bool:
        parts = urlsplit(url)
        site = f"{parts.scheme}://{parts.netloc}"
        if site not in self._robots:
            response = self._request(f"{site}/robots.txt", timeout, retries)
            # No robots.txt means no rules. A server error means we can't tell, so stay away.
            if response.status_code >= 500:
                raise FetchError(f"robots.txt unavailable on {parts.netloc}")
            rules = response.text if response.status_code == 200 else ""
            self._robots[site] = Protego.parse(rules)
        return self._robots[site].can_fetch(url, USER_AGENT)

    def _request(self, url: str, timeout: float, retries: int) -> httpx.Response:
        problem = ""
        for attempt in range(retries + 1):
            if attempt:
                time.sleep(self.backoff * 2 ** (attempt - 1))
            try:
                response = self._read(url, timeout)
            except httpx.HTTPError as e:
                problem = f"{type(e).__name__}: {e}"
                continue
            if response.status_code == 429 or response.status_code >= 500:
                problem = f"HTTP {response.status_code}"
                if attempt == retries:
                    return response
                continue
            return response
        raise FetchError(f"{urlsplit(url).netloc} failed: {problem}")

    def _read(self, url: str, timeout: float) -> httpx.Response:
        deadline = time.monotonic() + timeout
        with self._client.stream("GET", url, timeout=min(timeout, 15)) as response:
            body = bytearray()
            for chunk in response.iter_bytes():
                body += chunk
                if len(body) > MAX_BYTES:
                    raise FetchError(f"{urlsplit(url).netloc} sent too much data")
                if time.monotonic() > deadline:
                    raise httpx.ReadTimeout("took too long")
        # The body is already decompressed, so drop the headers that say otherwise.
        headers = [(k, v) for k, v in response.headers.items()
                   if k.lower() not in ("content-encoding", "content-length", "transfer-encoding")]
        return httpx.Response(response.status_code, headers=headers, content=bytes(body), request=response.request)
