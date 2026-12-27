import gzip
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.services import public_page_service
from app.services.public_page_service import (
    InvalidPageAddress,
    PageUnavailable,
    fetch_public_page,
    is_public_address,
)

PUBLIC_IP = "93.184.215.14"


@pytest.mark.parametrize("address", [
    "127.0.0.1", "10.0.0.1", "172.16.0.1", "192.168.1.1", "169.254.169.254", "100.64.0.1",
    "0.0.0.0", "224.0.0.1", "255.255.255.255", "::", "::1", "fc00::1", "fe80::1%eth0", "fec0::1",
    "ff02::1", "::ffff:127.0.0.1", "::ffff:192.168.1.1", "64:ff9b::7f00:1", "2002:7f00:1::",
])
def test_internal_addresses_are_not_public(address):
    assert not is_public_address(address)


@pytest.mark.parametrize("address", [PUBLIC_IP, "2606:2800:21f:cb07::1", f"::ffff:{PUBLIC_IP}"])
def test_public_addresses_are_allowed(address):
    assert is_public_address(address)


@pytest.mark.parametrize("url", [
    "", "kuchen", "file:///etc/passwd", "ftp://example.com/", "http://", "http://[",
    "http://user:secret@example.com/", "http://example.com:8000/", "http://example.com:abc/",
])
def test_invalid_addresses_are_rejected_without_a_request(url, monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: pytest.fail("no lookup expected"))
    with pytest.raises(InvalidPageAddress):
        fetch_public_page(url)


def dns_answers(*addresses):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 80)) for address in addresses]


def test_host_with_any_internal_address_is_never_contacted(monkeypatch):
    monkeypatch.setattr(
        socket, "getaddrinfo", lambda *a, **k: dns_answers(PUBLIC_IP, "192.168.1.1")
    )
    monkeypatch.setattr(socket, "socket", lambda *a: pytest.fail("no connection expected"))
    with pytest.raises(PageUnavailable):
        fetch_public_page("http://example.com/")


@pytest.fixture
def web(monkeypatch):
    """Serve pages locally while the service believes that it contacts a public address."""
    responses = {}
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append((self.headers["Host"], self.path))
            status, headers, body = responses[self.path]
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            for part in [body] if isinstance(body, bytes) else body:
                try:
                    self.wfile.write(part)
                    self.wfile.flush()
                except OSError:
                    return

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    hosts = {"example.com": PUBLIC_IP, "intern.example": "192.168.1.1"}
    lookups = []

    def getaddrinfo(host, *args, **kwargs):
        lookups.append(host)
        return dns_answers(hosts.get(host, host))

    class RoutedSocket(socket.socket):
        def connect(self, address):
            assert address == (PUBLIC_IP, 80)
            super().connect(server.server_address)

    monkeypatch.setattr(public_page_service.socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(public_page_service.socket, "socket", RoutedSocket)
    try:
        yield responses, requests, lookups
    finally:
        server.shutdown()
        server.server_close()


def test_page_is_read_through_relative_redirects_with_one_lookup_each(web):
    responses, requests, lookups = web
    responses["/alt"] = (301, {"Location": "/%C3%A4pfel?x=1"}, b"")
    responses["/%C3%A4pfel?x=1"] = (
        200, {"Content-Type": "text/html; charset=iso-8859-1"}, "Äpfel".encode("latin-1"),
    )
    assert fetch_public_page("http://example.com/alt") == "Äpfel"
    assert requests == [("example.com", "/alt"), ("example.com", "/%C3%A4pfel?x=1")]
    assert lookups == ["example.com", "example.com"]


@pytest.mark.parametrize("target", [
    "http://intern.example/", "http://127.0.0.1/", "http://169.254.169.254/latest", "file:///etc/passwd",
    "http://example.com:8000/", "//192.168.1.1/",
])
def test_redirects_to_internal_or_unsupported_addresses_are_not_followed(web, target):
    responses, requests, _ = web
    responses["/"] = (302, {"Location": target}, b"")
    with pytest.raises(PageUnavailable):
        fetch_public_page("http://example.com/")
    assert len(requests) == 1


def test_redirect_loop_error_status_and_oversized_pages_are_unavailable(web, monkeypatch):
    responses, requests, _ = web
    monkeypatch.setattr(public_page_service, "MAX_PAGE_BYTES", 1000)
    responses["/loop"] = (302, {"Location": "/loop"}, b"")
    responses["/error"] = (403, {}, b"")
    responses["/large"] = (200, {}, b"x" * 1001)
    responses["/bomb"] = (200, {"Content-Encoding": "gzip"}, gzip.compress(b"x" * 100_000))
    for path in responses:
        with pytest.raises(PageUnavailable):
            fetch_public_page(f"http://example.com{path}")
    assert requests.count(("example.com", "/loop")) == public_page_service.MAX_REDIRECTS + 1


def test_compressed_page_is_read(web):
    web[0]["/"] = (200, {"Content-Encoding": "gzip"}, gzip.compress("Äpfel".encode()))
    assert fetch_public_page("http://example.com") == "Äpfel"


def test_gzip_members_are_joined_and_truncated_pages_are_unavailable(web):
    headers = {"Content-Encoding": "gzip"}
    web[0]["/"] = (200, headers, gzip.compress(b"ab") + gzip.compress(b"cd"))
    assert fetch_public_page("http://example.com/") == "abcd"
    web[0]["/"] = (200, headers, gzip.compress(b"ab")[:-4])
    with pytest.raises(PageUnavailable):
        fetch_public_page("http://example.com/")


def test_international_host_is_resolved_like_in_a_browser(monkeypatch):
    lookups = []

    def getaddrinfo(host, *args, **kwargs):
        lookups.append(host)
        return dns_answers("127.0.0.1")

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    with pytest.raises(PageUnavailable):
        fetch_public_page("http://straße.example/")
    assert lookups == ["xn--strae-oqa.example"]


def test_slowly_trickling_page_ends_at_the_total_deadline(web, monkeypatch):
    def trickle():
        for _ in range(50):
            time.sleep(0.1)
            yield b"x"

    monkeypatch.setattr(public_page_service, "FETCH_TIMEOUT_SECONDS", 0.5)
    web[0]["/"] = (200, {}, trickle())
    started = time.monotonic()
    with pytest.raises(PageUnavailable):
        fetch_public_page("http://example.com/")
    assert time.monotonic() - started < 3
