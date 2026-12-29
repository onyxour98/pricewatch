"""Polite and careful downloads: robots.txt, a pause per host, public addresses only."""

import ipaddress
import socket
import time
from collections.abc import Callable
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx

USER_AGENT = "pricewatch/0.1"
MAX_BYTES = 3_000_000
MAX_REDIRECTS = 5


class FetchError(Exception):
    pass


def resolve(host: str) -> list[str]:
    try:
        return [info[4][0] for info in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)]
    except (OSError, UnicodeError):
        raise FetchError(f"cannot resolve {host}") from None


def check_url(url: str, resolver: Callable[[str], list[str]] = resolve) -> None:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise FetchError("only http and https URLs are supported")
    for address in resolver(parts.hostname):
        if not ipaddress.ip_address(address.split("%")[0]).is_global:
            raise FetchError(f"{parts.hostname} is not a public address")


class Fetcher:
    def __init__(
        self,
        client: httpx.Client | None = None,
        delay: float = 5.0,
        resolver: Callable[[str], list[str]] = resolve,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.client = client or httpx.Client(timeout=20)
        self.delay = delay
        self.resolver = resolver
        self.sleep = sleep
        self.clock = clock
        self._last: dict[str, float] = {}
        self._robots: dict[str, RobotFileParser] = {}

    def _download(self, url: str) -> tuple[int, str]:
        # Redirects are followed by hand so that every hop is checked.
        for _ in range(MAX_REDIRECTS + 1):
            check_url(url, self.resolver)
            headers = {"user-agent": USER_AGENT}
            try:
                with self.client.stream(
                    "GET", url, headers=headers, follow_redirects=False
                ) as response:
                    if response.has_redirect_location:
                        url = urljoin(url, response.headers["location"])
                        continue
                    body = bytearray()
                    for chunk in response.iter_bytes():
                        body += chunk
                        if len(body) > MAX_BYTES:
                            raise FetchError("page is too large")
                    encoding = response.encoding or "utf-8"
                    return response.status_code, bytes(body).decode(encoding, "replace")
            except (httpx.HTTPError, httpx.InvalidURL) as exc:
                raise FetchError(f"request failed: {type(exc).__name__}") from None
        raise FetchError("too many redirects")

    def _allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self._robots:
            rules = RobotFileParser()
            status, text = self._download(f"{origin}/robots.txt")
            if status >= 500:
                raise FetchError("robots.txt is unavailable, trying again later")
            # Any other error means that the site has no rules.
            rules.parse(text.splitlines() if status < 400 else [])
            self._robots[origin] = rules
        return self._robots[origin].can_fetch(USER_AGENT, url)

    def get(self, url: str) -> str:
        host = urlsplit(url).netloc
        if host in self._last:
            wait = self._last[host] + self.delay - self.clock()
            if wait > 0:
                self.sleep(wait)
        try:
            if not self._allowed(url):
                raise FetchError("robots.txt does not allow this page")
            status, text = self._download(url)
        finally:
            self._last[host] = self.clock()
        if status != 200:
            raise FetchError(f"HTTP {status}")
        return text
