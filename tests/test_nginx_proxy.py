"""Real Nginx regression: DNS recovery, address changes and public route forwarding.

Set NGINX_BINARY for an explicit Nginx 1.29.3 or newer, or install a compatible
nginx on PATH. The CI proxy job uses the frontend image pin and its BusyBox wget.
Only temporary files and unprivileged loopback listeners are used.
"""

import contextlib
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shutil
import socket
import socketserver
import ssl
import struct
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

import pytest


ROOT = Path(__file__).resolve().parents[1]
MIN_NGINX_VERSION = (1, 29, 3)


def compatible_nginx():
    explicit = os.environ.get("NGINX_BINARY")
    nginx = explicit or shutil.which("nginx")
    if not nginx:
        pytest.skip("real Nginx required; CI runs the pinned frontend image")
    try:
        version = subprocess.run([nginx, "-v"], capture_output=True, text=True, check=True, timeout=5)
        match = re.search(r"nginx/(\d+)\.(\d+)\.(\d+)", version.stderr + version.stdout)
        observed = tuple(map(int, match.groups())) if match else ()
    except (OSError, subprocess.SubprocessError):
        observed = ()
    if observed >= MIN_NGINX_VERSION:
        return nginx
    found = ".".join(map(str, observed)) if observed else "unknown version"
    message = f"Nginx 1.29.3 or newer is required for add_header_inherit; {nginx} reports {found}"
    if explicit:
        pytest.fail(message, pytrace=False)
    pytest.skip(message)


class DNS(socketserver.ThreadingUDPServer):
    address = None
    drop = False
    daemon_threads = True


class DNSHandler(socketserver.BaseRequestHandler):
    def handle(self):
        packet, sock = self.request
        if self.server.drop:
            return
        # Questions from Nginx contain one uncompressed DNS name.
        end = 12
        while packet[end]:
            end += packet[end] + 1
        end += 5
        question = packet[12:end]
        is_a = struct.unpack("!H", question[-4:-2])[0] == 1
        address = self.server.address
        found = address is not None and is_a
        flags = 0x8180 if address is not None else 0x8183
        response = packet[:2] + struct.pack("!HHHHH", flags, 1, int(found), 0, 0) + question
        if found:
            response += b"\xc0\x0c" + struct.pack("!HHIH", 1, 1, 1, 4) + socket.inet_aton(address)
        sock.sendto(response, self.client_address)


class Backend(BaseHTTPRequestHandler):
    def do_GET(self):
        payload = json.dumps({
            "path": self.path, "headers": dict(self.headers), "request": self.client_address[1],
        }).encode()
        status = self.server.readiness if self.path == "/api/health/ready" else 200
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        if self.path in {"/api/release-context", "/api/discovery/context"}:
            self.send_header("X-Accel-Expires", "30")
            self.send_header("Cache-Control", "private, no-cache")
            self.send_header("Vary", "Cookie, Authorization, X-MODAVIS-POD-Snapshot")
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *_):
        pass


@contextlib.contextmanager
def running(server):
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def unused_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def eventually(check, timeout=20):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        try:
            result = check()
            if result:
                return result
        except (OSError, URLError) as error:
            last = error
        time.sleep(0.1)
    raise AssertionError(f"Condition did not become true within {timeout}s; last error: {last}")


def test_frontend_recovers_without_reload_and_preserves_public_routes(tmp_path):
    nginx = compatible_nginx()
    frontend_port = unused_port()
    html = tmp_path / "html"
    html.mkdir()
    shell = (
        '<!doctype html><head><script type="application/json" id="navigator-release-bootstrap">'
        '{"version":1,"context":{"releaseVersion":"1.6.0"}}'
        '</script></head><body>synthetic frontend</body>'
    ).encode()
    (html / "index.html").write_bytes(shell)
    for guidance in ("robots.txt", "llms.txt"):
        shutil.copyfile(ROOT / "frontend/public" / guidance, html / guidance)
    catalogue_pages = html / "catalogue-first-page" / "v1"
    catalogue_pages.mkdir(parents=True)
    catalogues = {
        "/organs": "organs", "/persons": "people", "/events": "events", "/scores": "scores",
        "/literature": "literature", "/temperaments": "temperaments", "/virtual-instruments": "virtual-instruments",
        "/vocab/usage/stops": "stop-wordings",
    }
    for page in catalogues.values():
        (catalogue_pages / f"{page}.json").write_text(json.dumps({"page": page}))
    snapshot = "a" * 64
    overview_dir = html / "map-overview" / "v1" / snapshot / "3" / "4"
    overview_dir.mkdir(parents=True)
    tile_content = b"synthetic overview tile"
    (overview_dir / "2.mvt").write_bytes(tile_content)
    overview_url = f"/api/map/tiles/3/4/2.mvt?precision=all&release=1.6.0&markers=2&density=2&snapshot={snapshot}"
    (tmp_path / "logs").mkdir()
    opener = build_opener(ProxyHandler({}))

    def open_response(path, *, headers=None, method="GET"):
        req = Request(f"http://127.0.0.1:{frontend_port}{path}",
                      headers={"X-Forwarded-Proto": "https", **(headers or {})}, method=method)
        try:
            return opener.open(req, timeout=5)
        except HTTPError as response:
            return response

    def request(path):
        with open_response(path) as response:
            return response.status, response.read()

    # Execute the image's actual health command when its wget is available.
    # The native macOS route still verifies readiness HTTP status end to end.
    health_command = (ROOT / "frontend/Dockerfile").read_text().split("    CMD ", 1)[1].splitlines()[0]
    health_command = health_command.replace("http://127.0.0.1/", f"http://127.0.0.1:{frontend_port}/")

    def healthy(expected):
        if shutil.which("wget"):
            result = subprocess.run(["sh", "-c", health_command], capture_output=True, timeout=15)
            assert (result.returncode == 0) == expected

    held_route = "/api/workbench/fixture-held"
    held_reads = threading.Semaphore(0)
    finish_reads = threading.Event()
    live_tile = overview_url.replace(snapshot, "b" * 64)
    hold_tiles = threading.Event()
    held_tiles = threading.Semaphore(0)
    finish_tiles = threading.Event()

    class HeldReadBackend(Backend):
        def do_GET(self):
            if self.path == held_route:
                held_reads.release()
                if not finish_reads.wait(timeout=4):
                    self.send_error(504)
                    return
            if self.path == live_tile and hold_tiles.is_set():
                held_tiles.release()
                if not finish_tiles.wait(timeout=4):
                    self.send_error(504)
                    return
            super().do_GET()

    backend = ThreadingHTTPServer(("127.0.0.1", 0), HeldReadBackend)
    backend.socket.listen(32)
    backend.readiness = 200
    with running(backend), running(DNS(("127.0.0.1", 0), DNSHandler)) as dns:
        # Bind the frontend, DNS and cache to the disposable fixture.
        source = (ROOT / "frontend/nginx.conf").read_text()
        source = source.replace("listen 80;", f"listen 127.0.0.1:{frontend_port};")
        source = source.replace("127.0.0.11", f"127.0.0.1:{dns.server_address[1]}")
        source = source.replace("navigator-backend:8506", f"navigator-backend:{backend.server_port}")
        source = source.replace("/usr/share/nginx/html", str(html))
        source = source.replace("/var/cache/nginx/navigator-basemap", str(tmp_path / "basemap-cache"))
        source = source.replace("/var/cache/nginx/navigator-context", str(tmp_path / "context-cache"))
        # A slow per-route refill and a small in-flight limit make it possible
        # to exercise both admission boundaries with few fixture requests.
        original_rate = "zone=navigator_expensive_by_route:1m rate=8r/s;"
        assert original_rate in source
        source = source.replace(original_rate, "zone=navigator_expensive_by_route:1m rate=1r/m;")
        original_conn = "limit_conn navigator_expensive_by_route_inflight 8;"
        assert original_conn in source
        source = source.replace(original_conn, "limit_conn navigator_expensive_by_route_inflight 2;")
        image_certificate_bundle = Path("/etc/ssl/certs/ca-certificates.crt")
        if not image_certificate_bundle.is_file():
            native_certificate_bundle = ssl.get_default_verify_paths().cafile
            assert native_certificate_bundle, "Native Nginx fixture requires a TLS certificate bundle"
            source = source.replace(str(image_certificate_bundle), f'"{native_certificate_bundle}"')
        if os.sysconf("SC_PAGE_SIZE") > 4096:
            # Native arm64 macOS requires more space for Nginx's shared zone.
            source = source.replace("zone navigator_openfreemap 64k;", "zone navigator_openfreemap 256k;")
        config = tmp_path / "nginx.conf"
        # In the disposable CI container, retain its root identity so the
        # worker can read pytest's private temporary directory.
        test_user = "user root;\n" if os.geteuid() == 0 else ""
        config.write_text(test_user + "daemon off;\nworker_processes 1;\nerror_log stderr warn;\npid nginx.pid;\n"
                          "events { worker_connections 64; }\nhttp { access_log off;\n"
                          "client_body_temp_path client-body;\nproxy_temp_path proxy;\n"
                          "fastcgi_temp_path fastcgi;\nuwsgi_temp_path uwsgi;\nscgi_temp_path scgi;\n"
                          "proxy_connect_timeout 250ms;\n" + source + "\n}\n")
        log = (tmp_path / "nginx.log").open("w+")
        process = subprocess.Popen([nginx, "-p", str(tmp_path) + "/", "-c", str(config)], stdout=log, stderr=log)

        def frontend_ready():
            code = process.poll()
            if code is not None:
                raise AssertionError(f"Nginx exited during startup with status {code}")
            return request("/")[0] == 200

        try:
            # Starting without a backend DNS record must still serve the app,
            # while readiness must detect the broken proxy path.
            eventually(frontend_ready)
            for path in ("/", "/index.html", "/areas/example-area"):
                with opener.open(f"http://127.0.0.1:{frontend_port}{path}", timeout=2) as response:
                    assert response.read() == shell
                    assert response.headers["Cache-Control"] == "no-cache"
                    expected = "</catalogue-first-page/v1/organs.json>; rel=preload; as=fetch; crossorigin=anonymous"
                    assert response.headers.get("Link") == (expected if path == "/" else None)
            with opener.open(f"http://127.0.0.1:{frontend_port}/?q=fixture", timeout=2) as response:
                assert response.headers.get("Link") is None
            for route, page in catalogues.items():
                asset = f"/catalogue-first-page/v1/{page}.json"
                for path in (route, route + "/"):
                    with opener.open(f"http://127.0.0.1:{frontend_port}{path}", timeout=2) as response:
                        assert response.read() == shell
                        assert response.headers["Cache-Control"] == "no-cache"
                        assert response.headers["Link"] == f"<{asset}>; rel=preload; as=fetch; crossorigin=anonymous"
                with opener.open(f"http://127.0.0.1:{frontend_port}{route}?q=fixture", timeout=2) as response:
                    assert response.read() == shell
                    assert response.headers.get("Link") is None
                status, payload = request(asset)
                assert status == 200 and json.loads(payload) == {"page": page}
            (catalogue_pages / "scores.json").unlink()
            status, body = request("/catalogue-first-page/v1/scores.json")
            assert status == 404 and body != shell
            assert request("/api/health/ready")[0] == 502
            assert request(overview_url) == (200, tile_content)
            assert request(f"/map-overview/v1/{snapshot}/3/4/2.mvt")[0] == 404
            healthy(False)
            dns.address = "127.0.0.1"
            eventually(lambda: request("/api/health/ready")[0] == 200)
            healthy(True)

            for path in ("/api/release-context", "/api/discovery/context"):
                with open_response(path) as first:
                    body = first.read()
                    assert first.headers["X-Navigator-Context-Cache"] == "MISS"
                    assert first.headers["Cache-Control"] == "private, no-cache"
                with open_response(path) as second:
                    assert second.headers["X-Navigator-Context-Cache"] == "HIT"
                    assert second.read() == body
            for headers in (
                {"Authorization": "Bearer example"}, {"Accept-Profile": "test"},
                {"X-MODAVIS-POD-Snapshot": snapshot}, {"Cache-Control": "no-cache"},
            ):
                with open_response("/api/discovery/context", headers=headers) as response:
                    assert response.headers["X-Navigator-Context-Cache"] == "BYPASS"
            for path, state in (
                ("/api/discovery/context?snapshot=fixture", "BYPASS"),
                ("/api/workbench/context", "MISS"), ("/api/workbench/context", "MISS"),
            ):
                with open_response(path) as response:
                    assert response.headers["X-Navigator-Context-Cache"] == state

            paths = [
                "/api/echo/a%20b?q=a%2Fb&limit=1&same=one&same=two&empty=",
                "/dataset/pod/version/1.6.0?format=jsonld&name=a%20b",
                "/sitemap.xml?lastmod=2026-10-22",
                "/vocab/event-type/building?format=ttl&term=a+b",
                "/resolve/entity/fixture-token?format=ttl&redirect=0",
                overview_url.replace("/2.mvt", "/3.mvt"),
                overview_url.replace(snapshot, "b" * 64),
                overview_url + "&q=Hamburg",
            ]
            for path in paths:
                status, body = request(path)
                assert status == 200, (path, status, body)
                payload = json.loads(body)
                assert payload["path"] == path
                assert payload["headers"]["Host"] == "127.0.0.1"
                assert payload["headers"]["X-Forwarded-Proto"] == ("https" if path.startswith("/resolve/") else "http")

            # A reachable web process with an unready backend is unhealthy.
            backend.readiness = 503
            assert request("/")[0] == 200
            assert request("/api/health/ready")[0] == 503
            healthy(False)
            backend.readiness = 200

            # Change the resolved address to an unavailable replacement, then
            # restore it. Both changes must take effect in the same master.
            dns.address = "127.0.0.2"
            eventually(lambda: request("/api/health/ready")[0] in (502, 504))
            healthy(False)
            dns.address = "127.0.0.1"
            eventually(lambda: request("/api/health/ready")[0] == 200)
            healthy(True)

            # DNS itself can disappear after startup. Recover even when the
            # failed cache entry first becomes NXDOMAIN and later resolves.
            dns.drop = True
            time.sleep(8)
            assert process.poll() is None
            dns.drop = False
            dns.address = None
            eventually(lambda: request("/api/health/ready")[0] == 502)
            dns.address = "127.0.0.1"
            eventually(lambda: request("/api/health/ready")[0] == 200)
            healthy(True)
            assert process.poll() is None

            zenodo = "https://zenodo.org/records/22308263"
            crawler = {"User-Agent": "Mozilla/5.0 (compatible; GPTBot/1.0)"}
            for path in ("/robots.txt", "/llms.txt"):
                with open_response(path, headers=crawler) as response:
                    assert response.status == 200
                    assert response.headers.get_content_type() == "text/plain"
                    assert zenodo.encode() in response.read()
            for path in ("/people/TEST-0003-C", "/api/organs", "/sitemap.xml", "/dataset/pod/version/1.6.0"):
                with open_response(path, headers=crawler) as response:
                    assert response.status == 403
                    assert response.headers["Cache-Control"] == "no-store"
                    assert json.load(response)["dataset"] == zenodo
            with open_response("/api/organs", headers={"User-Agent": "Claude-SearchBot"}, method="HEAD") as response:
                assert response.status == 403 and response.read() == b""

            with ThreadPoolExecutor(max_workers=2) as pool:
                held = [pool.submit(request, held_route) for _ in range(2)]
                try:
                    assert held_reads.acquire(timeout=2)
                    assert held_reads.acquire(timeout=2)
                    assert request(held_route)[0] == 429
                    assert request("/api/entities/search?q=fixture")[0] == 200
                finally:
                    finish_reads.set()
                assert [future.result()[0] for future in held] == [200, 200]

            resolvers = ("/api/id/fixture", "/api/aliases/people/fixture",
                         "/resolve/entity/fixture", "/api/public/resources")
            for attempt in range(18):
                with open_response(
                    resolvers[attempt % len(resolvers)],
                    headers={"X-Forwarded-For": f"192.0.2.{attempt + 1}", "User-Agent": "ResearchClient/1.0"},
                ) as response:
                    if response.status == 429:
                        assert attempt > 0
                        assert int(response.headers["Retry-After"]) > 0
                        assert json.load(response)["dataset"] == zenodo
                        break
                    assert response.status == 200
            else:
                pytest.fail("The resolution aliases must share one rate budget")
            for alias in resolvers:
                assert request(alias)[0] == 429
            assert request("/api/health/ready")[0] == 200
            assert request("/api/discovery/context")[0] == 200
            # One zoom gesture can replace several tile viewports in quick
            # succession. Their admission is independent of the resolver.
            for tile_x in range(28):
                assert request(f"/api/map/tiles/12/{2370 + tile_x}/1440.mvt")[0] == 200
            assert request("/api/map/summary.json")[0] == 200
            # Let the tile bucket refill. A full viewport can request
            # sixteen live tiles in parallel, even with stricter limits
            # on concurrent map summaries and other costly route families.
            time.sleep(2)
            hold_tiles.set()
            with ThreadPoolExecutor(max_workers=16) as pool:
                tiles = [pool.submit(request, live_tile) for _ in range(16)]
                try:
                    assert all(held_tiles.acquire(timeout=2) for _ in tiles)
                    status, body = request(live_tile)
                    assert status == 429
                    assert json.loads(body)["dataset"] == zenodo
                    assert request(overview_url) == (200, tile_content)
                    assert request("/api/map/marker-style.json")[0] == 200
                    assert request("/api/health/live")[0] == 200
                finally:
                    finish_tiles.set()
                assert [future.result()[0] for future in tiles] == [200] * len(tiles)
        except Exception:
            log.flush()
            log.seek(0)
            print(log.read())
            raise
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
            log.close()
