#!/usr/bin/env python3
"""Page content cannot supply authority, checked on the real engine (BW-K01).

A loopback page forges bridge messages, opens a popup, reads a local file, asks
for HTTP authentication, raises a permission request and a dialog. Nothing may be
decided or gained unless the host decides it. Cookies must not outlive an
ephemeral session, and requiring HTTP authentication must be refused.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
import threading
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


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args: object) -> None:
        pass

    def do_GET(self) -> None:  # noqa: N802
        SEEN.append((self.path, self.headers.get("Authorization"), self.headers.get("Cookie")))
        self.send_response(401 if self.path == "/locked" else 200)
        self.send_header("Content-Type", "text/html")
        if self.path == "/locked":
            self.send_header("WWW-Authenticate", 'Basic realm="invented"')
        if self.path == "/set-cookie":
            self.send_header("Set-Cookie", "invented=1; Max-Age=600")
        self.end_headers()
        self.wfile.write(PAGE.read_bytes() if self.path == "/" else b"<!doctype html><title>plain</title>")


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


def check_hostile_page(root: Path, base: str, checks: dict[str, bool]) -> None:
    backend, page_id = session(root, "hostile")
    try:
        visit(backend, page_id, base + "/")
        backend.await_pending(dialogs=1, permissions=1)
        lease = (backend.writer_id, backend.lease_id)
        pending = [*backend.permissions.values(), *backend.dialogs.values()]
        checks["requests_wait_for_the_host"] = len(pending) == 2 and all(
            item["status"] == "pending" and item["default"] == "deny" for item in pending)
        checks["forged_messages_make_no_request"] = "page-token" not in backend.permissions
        checks["forged_token_is_refused"] = refused(lambda: backend.dispatch("page.act", {
            "page_id": page_id, "client_id": "host",
            "intent": {"kind": "permission.resolve", "decision_token": "page-token", "decision": "allow"},
        }), "precondition_failed")
        checks["page_is_not_a_writer"] = refused(lambda: backend.dispatch("page.act", {
            "page_id": page_id, "client_id": "page", "intent": {"kind": "javascript", "value": "1"},
        }), "lease_conflict")
        checks["lease_is_unchanged"] = lease == ("host", "lease-0001")
        checks["popup_opened_no_page"] = len(backend.pages) == 1 and all(path != "/popup" for path, _, _ in SEEN)
        checks["local_file_is_refused"] = "file: refused" in console(backend)
        checks["authentication_is_refused_and_reported"] = any(
            event["kind"] == "authentication.refused" for event in backend.log.events)
        checks["no_credentials_were_sent"] = any(path == "/locked" for path, _, _ in SEEN) and all(
            authorization is None for _, authorization, _ in SEEN)
        checks["nothing_was_granted"] = "geolocation: granted" not in console(backend)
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

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    checks: dict[str, bool] = {}
    try:
        with tempfile.TemporaryDirectory(prefix="bw-authority-") as directory:
            root = Path(directory)
            base = f"http://127.0.0.1:{server.server_port}"
            for check in (lambda: check_hostile_page(root, base, checks),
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
