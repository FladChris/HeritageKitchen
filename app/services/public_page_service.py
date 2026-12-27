"""Fetch public web pages without giving users access to the server's own network."""

import http.client
import ipaddress
import socket
import ssl
import time
import zlib
from contextlib import suppress
from threading import Lock, Timer
from typing import Self
from urllib.parse import SplitResult, quote, urljoin, urlsplit

import idna

MAX_PAGE_BYTES = 5 * 1024 * 1024
MAX_REDIRECTS = 5
FETCH_TIMEOUT_SECONDS = 15
DEFAULT_PORTS = {"http": 80, "https": 443}
# Translation prefixes embed an IPv4 address that may be private.
BLOCKED_NETWORKS = [
    ipaddress.ip_network(network) for network in ("64:ff9b::/96", "2002::/16", "fec0::/10")
]


class InvalidPageAddress(Exception):
    pass


class PageUnavailable(Exception):
    pass


class _Deadline:
    """Shut down the active socket when time is up, even if the server keeps trickling data."""

    def __init__(self, seconds: float) -> None:
        self._ends_at = time.monotonic() + seconds
        self._socket: socket.socket | None = None
        self._lock = Lock()
        self._timer = Timer(seconds, self._expire)
        self._timer.daemon = True

    def __enter__(self) -> Self:
        self._timer.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._timer.cancel()

    def remaining(self) -> float:
        remaining = self._ends_at - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        return remaining

    def watch(self, active_socket: socket.socket) -> None:
        with self._lock:
            self._socket = active_socket
        self.remaining()

    def _expire(self) -> None:
        with self._lock:
            if self._socket is not None:
                with suppress(OSError):
                    # SSLSocket.shutdown would change state used by the reading thread.
                    socket.socket.shutdown(self._socket, socket.SHUT_RDWR)


def is_public_address(value: str) -> bool:
    address = ipaddress.ip_address(value.split("%", 1)[0])
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return (
        address.is_global
        and not address.is_multicast
        and not any(address in network for network in BLOCKED_NETWORKS)
    )


def _ascii_host(parts: SplitResult) -> str:
    if parts.hostname.isascii():
        return parts.hostname.encode("idna").decode()
    # Match browsers; Python's built-in codec would turn "ß" into "ss".
    return idna.encode(parts.hostname, uts46=True).decode()


def _parse_url(url: str) -> SplitResult:
    try:
        parts = urlsplit(url)
        if (
            parts.scheme not in DEFAULT_PORTS
            or not parts.hostname
            or parts.username is not None
            or parts.port not in {None, DEFAULT_PORTS[parts.scheme]}
        ):
            raise InvalidPageAddress
        _ascii_host(parts)
    except ValueError as exc:
        raise InvalidPageAddress from exc
    return parts


def _connect(parts: SplitResult, deadline: _Deadline) -> socket.socket:
    addresses = socket.getaddrinfo(
        _ascii_host(parts), DEFAULT_PORTS[parts.scheme], type=socket.SOCK_STREAM
    )
    if not addresses or not all(is_public_address(item[4][0]) for item in addresses):
        raise PageUnavailable
    # Connect to the checked address itself, so a second DNS answer cannot replace it.
    error: OSError | None = None
    for family, kind, protocol, _, address in addresses:
        connection = socket.socket(family, kind, protocol)
        try:
            connection.settimeout(deadline.remaining())
            connection.connect(address)
            return connection
        except OSError as exc:
            connection.close()
            error = exc
    raise PageUnavailable from error


def _read_body(response: http.client.HTTPResponse) -> bytes:
    body = response.read(MAX_PAGE_BYTES + 1)
    if response.getheader("Content-Encoding", "").strip().lower() == "gzip":
        compressed, body = body, b""
        while compressed and len(body) <= MAX_PAGE_BYTES:
            member = zlib.decompressobj(zlib.MAX_WBITS | 16)
            body += member.decompress(compressed, MAX_PAGE_BYTES + 1 - len(body))
            if not member.eof:
                raise PageUnavailable
            compressed = member.unused_data
    if len(body) > MAX_PAGE_BYTES:
        raise PageUnavailable
    return body


def _request(parts: SplitResult, deadline: _Deadline) -> tuple[str | None, str]:
    """Return a redirect target or the decoded page."""
    host = _ascii_host(parts)
    connection = http.client.HTTPConnection(host, DEFAULT_PORTS[parts.scheme])
    try:
        connection.sock = _connect(parts, deadline)
        if parts.scheme == "https":
            connection.sock = ssl.create_default_context().wrap_socket(
                connection.sock, server_hostname=host, do_handshake_on_connect=False
            )
        deadline.watch(connection.sock)
        if isinstance(connection.sock, ssl.SSLSocket):
            connection.sock.do_handshake()
        target = quote(parts.path or "/", safe="/%:=&~+!$,;'@()*")
        if parts.query:
            target += "?" + quote(parts.query, safe="/%:=&~+!$,;'@()*?[]")
        connection.request(
            "GET",
            target,
            headers={
                "User-Agent": "HeritageKitchen (+https://github.com/FladChris/HeritageKitchen)",
                "Accept": "text/html,application/xhtml+xml",
                "Accept-Encoding": "gzip",
                "Connection": "close",
            },
        )
        response = connection.getresponse()
        location = response.getheader("Location")
        if response.status in {301, 302, 303, 307, 308} and location:
            return location, ""
        if response.status != 200:
            raise PageUnavailable
        body = _read_body(response)
        # A socket shut down at the deadline can look like a regular end of the page.
        deadline.remaining()
        charset = response.headers.get_content_charset("utf-8")
        try:
            return None, body.decode(charset, errors="replace")
        except LookupError:
            return None, body.decode("utf-8", errors="replace")
    finally:
        connection.close()


def fetch_public_page(url: str) -> str:
    parts = _parse_url(url)
    try:
        with _Deadline(FETCH_TIMEOUT_SECONDS) as deadline:
            for _ in range(MAX_REDIRECTS + 1):
                location, page = _request(parts, deadline)
                if location is None:
                    return page
                parts = _parse_url(urljoin(parts.geturl(), location))
    except (OSError, ValueError, http.client.HTTPException, zlib.error, InvalidPageAddress) as exc:
        raise PageUnavailable from exc
    raise PageUnavailable
