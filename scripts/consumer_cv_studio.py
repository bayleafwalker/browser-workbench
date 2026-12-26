#!/usr/bin/env python3
"""BW-K01 named consumer: debug the CV Studio editor in a real WebKitGTK session.

Starts the given CV Studio checkout on a loopback port with an empty scratch
content folder, so only its invented example CV exists, runs the declared spec
against it, and then checks the outcome outside the browser: the file CV Studio
wrote. Also asks for a capability the adapter lacks, which must be refused.
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from workbench.runner import Runner  # noqa: E402
from workbench.util import pretty_json, sha256_file  # noqa: E402
from workbench.webkitgtk_backend import worker_binary  # noqa: E402

SPEC = ROOT / "examples" / "consumer-cv-studio.json"
UNSUPPORTED = "page.observe.accessibility"


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_for(url: str) -> None:
    deadline = time.monotonic() + 30
    while True:
        try:
            urllib.request.urlopen(url, timeout=2).close()
            return
        except OSError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.2)


def conformance_reference(run_root: Path, result: dict, consumer_revision: str | None) -> dict:
    """What a supplier swap record would cite for this run: digests and declared limits."""
    declared = result["capabilities"].get("capabilities", {})
    events = run_root / "traces" / "normalized.ndjson"
    engine = next(
        (event["payload"]["engine"] for event in map(json.loads, events.read_text(encoding="utf-8").splitlines())
         if event["kind"] == "session.created"), None,
    ) if events.is_file() else None
    return {
        "adapter": result["backend"],
        "engine": engine,
        "workbench_revision": git_revision(ROOT),
        "consumer_revision": consumer_revision,
        "sha256": {
            name: sha256_file(path) if path.is_file() else None
            for name, path in (("spec", SPEC), ("result", run_root / "result.json"),
                               ("manifest", run_root / "manifest.json"))
        },
        "limited_capabilities": {
            name: entry["availability"]
            for name, entry in sorted(declared.items()) if entry["availability"] != "supported"
        },
    }


def build_worker() -> str:
    """Build the adapter from this checkout, so the revision names what ran."""
    subprocess.run(["cargo", "build", "-p", "browser-workbench-webkitgtk-worker", "--no-default-features",
                    "--features", "native", "--target-dir", str(ROOT / "target")], cwd=ROOT, check=True)
    return sha256_file(worker_binary(ROOT))


def git_revision(checkout: Path) -> str | None:
    """HEAD of a checkout, marked when the files differ from it."""
    def git(*args: str) -> str:
        return subprocess.run(["git", "-C", str(checkout), *args], capture_output=True, text=True,
                              check=False).stdout.strip()

    head = git("rev-parse", "HEAD")
    if not head:
        return None
    return f"{head}-dirty" if git("status", "--porcelain", "--untracked-files=no") else head


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cv-studio", type=Path, required=True, help="a CV Studio checkout")
    parser.add_argument("--output", type=Path, default=ROOT / "evidence" / "consumer-cv-studio")
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    revision = git_revision(args.cv_studio)
    built_from = git_revision(ROOT)
    worker_sha256 = build_worker()

    port = free_port()
    with tempfile.TemporaryDirectory(prefix="bw-cv-studio-") as content:
        environment = {**os.environ, "CV_STUDIO_CONTENT": content}
        environment.pop("CV_STUDIO_PERSONS", None)
        server = subprocess.Popen(
            [sys.executable, "server.py", "--port", str(port)],
            cwd=args.cv_studio.resolve(), env=environment, stdout=subprocess.DEVNULL,
        )
        try:
            base_url = f"http://127.0.0.1:{port}/"
            wait_for(base_url + "health")
            resolved = json.loads(json.dumps(spec).replace("${APP_BASE_URL}", base_url))
            result = Runner(output).run(resolved)
            saved = Path(content) / "cv.local.json"
            saved_name = json.loads(saved.read_text(encoding="utf-8"))["person"]["name"] if saved.is_file() else None

            refused = {**resolved, "run_id": f"{resolved['run_id']}-unsupported",
                       "required_capabilities": [*resolved["required_capabilities"], UNSUPPORTED]}
            refusal = Runner(output).run(refused)
        finally:
            server.terminate()
            server.wait(timeout=10)

    reference = conformance_reference(output / resolved["run_id"], result, revision)
    reference["sha256"]["worker"] = worker_sha256
    # The checkout or the binary moving under the run would break that link.
    unchanged = git_revision(ROOT) == built_from and sha256_file(worker_binary(ROOT)) == worker_sha256

    passed = unchanged and result["status"] == "passed" and saved_name == "Invented Person" and refusal["status"] == "unsupported" \
        and refusal["terminal_reason"]["data"]["capability"] == UNSUPPORTED
    report = {
        "schema_version": "browser-workbench.consumer/v1",
        "consumer": "cv-studio editor",
        "consumer_revision": revision,
        "status": "passed" if passed else "failed",
        "run": {"status": result["status"], "terminal_reason": result["terminal_reason"],
                "steps": {step["step_id"]: step["status"] for step in result["steps"]}},
        "saved_outside_the_browser": saved_name,
        "unsupported_capability": {"required": UNSUPPORTED, "status": refusal["status"],
                                   "terminal_reason": refusal["terminal_reason"]},
        "conformance_reference": reference,
    }
    (output / "consumer-report.json").write_text(pretty_json(report), encoding="utf-8")
    print(pretty_json(report), end="")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
