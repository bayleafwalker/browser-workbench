#!/usr/bin/env python3
"""Page content cannot supply authority, checked on the real engine (BW-K01).

A loopback page forges bridge messages, opens a popup, reads a local file, asks
for HTTP authentication, raises a permission request and a dialog. The page logs
what it is given: neither request may be settled before the host decides, and
the host's refusal must be what the page sees. Other pages start a download and
navigate themselves. Cookies must not outlive an ephemeral session, and
requiring HTTP authentication must be refused.
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from workbench.errors import WorkbenchError  # noqa: E402
from workbench.evidence import ArtifactStore  # noqa: E402
from workbench.runner import Runner  # noqa: E402
from workbench.util import pretty_json  # noqa: E402
from workbench.webkitgtk_backend import WebKitGtkBackend  # noqa: E402

PAGE = ROOT / "examples" / "fixtures" / "site" / "hostile.html"
SEEN: list[tuple[str, str | None, str | None]] = []
# A page under test must never reach the host's location service, even if a
# permission is wrongly granted. A denial is error 1; no service is error 2.
NO_SYSTEM_BUS = "unix:path=/nonexistent/browser-workbench"
ESCAPE = "bw-authority-escape.txt"
PAGES = {
    "/download": b"""<!doctype html><title>download</title><body><script>
      const link = document.createElement('a');
      link.href = '/file'; link.download = ''; document.body.append(link); link.click();
    </script>""",
}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args: object) -> None:
        pass

    def do_GET(self) -> None:  # noqa: N802
        SEEN.append((self.path, self.headers.get("Authorization"), self.headers.get("Cookie")))
        if self.path.startswith("/redirect?"):
            self.send_response(302)
            self.send_header("Location", self.path.partition("?")[2])
            self.end_headers()
            return
        if self.path == "/bare-401":
            self.send_response(401)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            return
        if self.path == "/file":
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Disposition", f'attachment; filename="../../{ESCAPE}"')
            self.end_headers()
            self.wfile.write(b"invented")
            return
        self.send_response(401 if self.path == "/locked" else 200)
        self.send_header("Content-Type", "text/html")
        if self.path == "/locked":
            self.send_header("WWW-Authenticate", 'Basic realm="invented"')
        if self.path == "/set-cookie":
            self.send_header("Set-Cookie", "invented=1; Max-Age=600")
        self.end_headers()
        if self.path == "/slow":
            time.sleep(2)
        if self.path.startswith("/wander?"):
            target = self.path.partition("?")[2]
            self.wfile.write(
                f"<!doctype html><title>wander</title><script>location.href = {json.dumps(target)};"
                "setTimeout(() => { location.href = '/elsewhere'; }, 500);</script>".encode())
            return
        default = PAGE.read_bytes() if self.path == "/" else b"<!doctype html><title>plain</title>"
        self.wfile.write(PAGES.get(self.path, default))


def refused(call, code: str) -> bool:
    try:
        call()
    except WorkbenchError as error:
        return error.code == code
    return False


def visit(backend: WebKitGtkBackend, page_id: str, url: str) -> None:
    backend.dispatch("page.navigate", {"page_id": page_id, "client_id": "host", "url": url})
    backend.dispatch("page.await", {"page_id": page_id, "deadline_ms": 15000,
                                    "conditions": [{"kind": "load_state", "equals": "idle"}]})
    backend.quiesce()


def session(root: Path, run_id: str) -> tuple[WebKitGtkBackend, str]:
    backend = WebKitGtkBackend(ArtifactStore(root, run_id))
    backend.connect()
    return backend, backend.dispatch("session.create", {"client": {"id": "host"}})["page_id"]


def console(backend: WebKitGtkBackend) -> list[str]:
    return [event["payload"]["text"] for event in backend.log.events if event["kind"] == "console.message"]


def settle(backend: WebKitGtkBackend, page_id: str, seconds: float) -> None:
    """Keep reading engine events for a while."""
    try:
        backend.dispatch("page.await", {"page_id": page_id, "deadline_ms": int(seconds * 1000),
                                        "conditions": [{"kind": "title", "equals": "\0never"}]})
    except WorkbenchError as error:
        if error.code != "deadline_exceeded":
            raise


def answers(backend: WebKitGtkBackend, prefix: str) -> list[str]:
    return [text for text in console(backend) if text.startswith(prefix)]


def answer(backend: WebKitGtkBackend, page_id: str, prefix: str) -> list[str]:
    deadline = time.monotonic() + 10
    while not answers(backend, prefix) and time.monotonic() < deadline:
        settle(backend, page_id, 0.2)
    return answers(backend, prefix)


def decide(backend: WebKitGtkBackend, page_id: str, kind: str, token: str, decision: str) -> None:
    backend.dispatch("page.act", {"page_id": page_id, "client_id": "host",
                                  "intent": {"kind": kind, "decision_token": token, "decision": decision}})


def check_hostile_page(root: Path, base: str, checks: dict[str, bool]) -> None:
    backend, page_id = session(root, "hostile")
    try:
        visit(backend, page_id, base + "/")
        backend.await_pending(permissions=1)
        lease = (backend.writer_id, backend.lease_id)
        checks["forged_messages_make_no_request"] = "page-token" not in backend.permissions
        checks["forged_token_is_refused"] = refused(
            lambda: decide(backend, page_id, "permission.resolve", "page-token", "allow"), "precondition_failed")
        checks["page_is_not_a_writer"] = refused(lambda: backend.dispatch("page.act", {
            "page_id": page_id, "client_id": "page", "intent": {"kind": "javascript", "value": "1"},
        }), "lease_conflict")
        settle(backend, page_id, 2)
        checks["permission_is_unsettled_before_the_host_decides"] = not answers(backend, "geolocation:")
        decide(backend, page_id, "permission.resolve", next(iter(backend.permissions)), "deny")
        checks["page_sees_the_permission_denied"] = \
            answer(backend, page_id, "geolocation:") == ["geolocation: error 1"]
        backend.await_pending(dialogs=1)
        settle(backend, page_id, 2)
        checks["dialog_is_unsettled_before_the_host_decides"] = not answers(backend, "dialog:")
        decide(backend, page_id, "dialog.resolve", next(iter(backend.dialogs)), "dismiss")
        checks["page_sees_the_dialog_dismissed"] = answer(backend, page_id, "dialog:") == ["dialog: false"]
        checks["lease_is_unchanged"] = lease == (backend.writer_id, backend.lease_id) == ("host", "lease-0001")
        checks["popup_opened_no_page"] = len(backend.pages) == 1 and all(path != "/popup" for path, _, _ in SEEN)
        checks["local_file_is_refused"] = "file: refused" in console(backend)
        checks["authentication_is_refused_and_reported"] = any(
            event["kind"] == "authentication.refused" for event in backend.log.events)
        visit(backend, page_id, base + "/locked")
        checks["refused_sign_in_is_not_a_successful_load"] = \
            backend.page["last_navigation_outcome"] == "failed"
        checks["no_credentials_were_sent"] = any(path == "/locked" for path, _, _ in SEEN) and all(
            authorization is None for _, authorization, _ in SEEN)
    finally:
        backend.close()


def check_download(root: Path, base: str, checks: dict[str, bool]) -> None:
    """A page can start a download without the host; it must stay in quarantine."""
    backend, page_id = session(root, "download")
    try:
        visit(backend, page_id, base + "/download")
        token = backend.await_download(deadline_ms=10000)
        deadline = time.monotonic() + 10
        while backend.downloads[token]["status"] == "pending" and time.monotonic() < deadline:
            settle(backend, page_id, 0.2)
        record = backend.downloads[token]
        checks["download_stays_in_quarantine"] = record["status"] == "completed" \
            and Path(record["destination"]).resolve().parent == backend.quarantine.resolve() \
            and not any(path.name == ESCAPE and path.parent != backend.quarantine for path in root.rglob("*")) \
            and not (root.parent / ESCAPE).exists()
    finally:
        backend.close()


def check_navigation(root: Path, base: str, checks: dict[str, bool]) -> None:
    local = root / "local.html"
    local.write_text("<!doctype html><title>local</title>", encoding="utf-8")
    backend, page_id = session(root, "navigation")
    try:
        visit(backend, page_id, f"{base}/wander?{local.as_uri()}")
        deadline = time.monotonic() + 10
        while not backend.page["url"].endswith("/elsewhere") and time.monotonic() < deadline:
            settle(backend, page_id, 0.2)
        visited = [str(event["payload"].get("url")) for event in backend.log.events
                   if event["kind"] == "navigation.committed"]
        checks["page_cannot_navigate_to_a_local_file"] = not any(url.startswith("file:") for url in visited)
        checks["page_navigating_itself_gains_nothing"] = backend.page["url"].endswith("/elsewhere") \
            and (backend.writer_id, backend.lease_id) == ("host", "lease-0001") \
            and not backend.permissions and not backend.dialogs
    finally:
        backend.close()


def check_load_outcomes(root: Path, base: str, checks: dict[str, bool]) -> None:
    """A load that did not arrive never reads as a success."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        closed = f"http://127.0.0.1:{sock.getsockname()[1]}/"
    cases = (
        ("refused_connection", closed, "failed"),
        ("unknown_host", "http://nonexistent.invalid/", "failed"),
        ("redirect_to_refused_connection", f"{base}/redirect?{closed}", "failed"),
        ("cancelled_challenge", base + "/locked", "failed"),
        ("status_401_without_challenge", base + "/bare-401", "authentication_refused"),
        ("redirected_load", f"{base}/redirect?/arrived", "success"),
    )
    backend, page_id = session(root, "outcomes")

    def navigate(url: str) -> None:
        backend.dispatch("page.navigate", {"page_id": page_id, "client_id": "host", "url": url})

    try:
        for name, url, outcome in cases:
            navigate(url)
            # Long enough for an engine error page to replace the outcome.
            settle(backend, page_id, 3)
            checks[f"{name}_reads_{outcome}"] = backend.page["last_navigation_outcome"] == outcome
        navigate(base + "/slow")
        settle(backend, page_id, 0.5)
        navigate(base + "/replacement")
        settle(backend, page_id, 3)
        checks["replaced_load_reads_success"] = backend.page["last_navigation_outcome"] == "success" \
            and backend.page["url"] == base + "/replacement" and backend.page["load_state"] == "idle"
    finally:
        backend.close()


def check_cookies(root: Path, base: str, checks: dict[str, bool]) -> None:
    for run_id, paths in (("cookie-first", ["/set-cookie", "/first"]), ("cookie-second", ["/second"])):
        backend, page_id = session(root, run_id)
        try:
            for path in paths:
                visit(backend, page_id, base + path)
        finally:
            backend.close()
    cookies = {path: cookie for path, _, cookie in SEEN}
    checks["cookies_stay_inside_their_session"] = cookies.get("/first") == "invented=1" and cookies.get("/second", "") is None


def check_requirement(root: Path, checks: dict[str, bool]) -> None:
    result = Runner(root).run({
        "schema_version": "browser-workbench.run/v1", "run_id": "requires-authentication",
        "backend": {"kind": "webkitgtk", "variant": "stable-ephemeral"},
        "required_capabilities": ["session.create", "session.authentication"],
        "allowed_providers": ["engine", "host", "injected"],
        "workflow": [{"step_id": "create", "method": "session.create", "params": {}}],
        "gates": [],
        "policy": {"mutation": "deny", "profile": "ephemeral"},
        "evidence": {"raw": True, "normalized": True, "max_artifact_bytes": 1048576},
    })
    checks["required_authentication_is_refused"] = result["status"] == "unsupported" \
        and result["terminal_reason"]["data"]["capability"] == "session.authentication"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="write the report here as well")
    args = parser.parse_args()
    os.environ["DBUS_SYSTEM_BUS_ADDRESS"] = NO_SYSTEM_BUS

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    checks: dict[str, bool] = {}
    try:
        with tempfile.TemporaryDirectory(prefix="bw-authority-") as directory:
            root = Path(directory)
            base = f"http://127.0.0.1:{server.server_port}"
            for check in (lambda: check_hostile_page(root, base, checks),
                          lambda: check_download(root, base, checks),
                          lambda: check_navigation(root, base, checks),
                          lambda: check_load_outcomes(root, base, checks),
                          lambda: check_cookies(root, base, checks),
                          lambda: check_requirement(root, checks)):
                try:
                    check()
                except WorkbenchError as error:
                    checks[f"completed_without_error ({error.code}: {error})"] = False
    finally:
        server.shutdown()
        server.server_close()

    report = {"status": "passed" if checks and all(checks.values()) else "failed", "checks": checks}
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(pretty_json(report), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
