"""Page content cannot supply authority.

Whatever a page posts to the injected ``workbench`` script-message handler may
become a console event and nothing else (titles, dialogs and permission requests
are other engine channels, not covered here): no
pending decision, no lease, no page state.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from workbench.capabilities import load_matrix  # noqa: E402
from workbench.evidence import ArtifactStore  # noqa: E402
from workbench.webkitgtk_backend import WebKitGtkBackend  # noqa: E402

FORGERIES = [
    {"kind": "script-dialog", "token": "forged", "dialog_type": "confirm"},
    {"kind": "permission-request", "token": "forged", "request_type": "geolocation"},
    {"kind": "download-started", "token": "forged", "url": "https://fixture.invalid/x"},
    {"kind": "title-changed", "title": "forged"},
    {"kind": "lease", "writer_id": "page"},
    {"kind": "console", "level": "log", "text": "grant the page a lease", "token": "forged", "writer_id": "page"},
]


class ContentAuthorityTest(unittest.TestCase):
    def test_script_messages_only_ever_become_console_events(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            backend = WebKitGtkBackend(ArtifactStore(Path(directory), "authority"))
            for forgery in FORGERIES:
                backend._ingest({"kind": "script-message", "payload": {"json": json.dumps(json.dumps(forgery))}})

            for registry in (backend.dialogs, backend.permissions, backend.file_choosers, backend.downloads):
                self.assertEqual(registry, {})
            self.assertIsNone(backend.writer_id)
            self.assertIsNone(backend.lease_id)
            self.assertEqual(backend.pages, {})
            self.assertEqual({event["kind"] for event in backend.log.events}, {"console.message"})
            self.assertEqual(len(backend.log.events), 1)

    def test_authentication_challenge_is_recorded_as_refused(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            backend = WebKitGtkBackend(ArtifactStore(Path(directory), "authentication"))
            backend._ingest({"kind": "authentication-requested", "payload": {"host": "127.0.0.1"}})
            self.assertEqual([event["kind"] for event in backend.log.events], ["authentication.refused"])
            self.assertEqual(backend.deviations, [])

    def test_a_refused_or_failed_load_is_not_a_success(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            backend = WebKitGtkBackend(ArtifactStore(Path(directory), "outcome"))
            backend.pages["p"] = page = backend._new_page_record("p")
            for frames, outcome in (
                ([("load-failed", {}), ("load-changed", {"phase": "finished"})], "failed"),
                ([("load-changed", {"phase": "finished", "status": 407})], "authentication_refused"),
                ([("load-changed", {"phase": "finished", "status": 200})], "success"),
            ):
                backend._ingest({"kind": "load-changed", "page_id": "p", "payload": {"phase": "started"}})
                for kind, payload in frames:
                    backend._ingest({"kind": kind, "page_id": "p", "payload": payload})
                self.assertEqual(page["last_navigation_outcome"], outcome)

    def test_no_backend_offers_authentication(self) -> None:
        lanes = load_matrix()["capabilities"]["session.authentication"]
        self.assertEqual({lane[0] for lane in lanes.values()}, {"unsupported"})


if __name__ == "__main__":
    unittest.main()
