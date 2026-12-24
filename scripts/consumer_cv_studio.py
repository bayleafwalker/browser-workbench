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
from workbench.util import pretty_json  # noqa: E402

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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cv-studio", type=Path, required=True, help="a CV Studio checkout")
    parser.add_argument("--output", type=Path, default=ROOT / "evidence" / "consumer-cv-studio")
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    revision = subprocess.run(
        ["git", "-C", str(args.cv_studio), "rev-parse", "HEAD"], capture_output=True, text=True, check=False
    ).stdout.strip() or None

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

    passed = result["status"] == "passed" and saved_name == "Invented Person" and refusal["status"] == "unsupported" \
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
    }
    (output / "consumer-report.json").write_text(pretty_json(report), encoding="utf-8")
    print(pretty_json(report), end="")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
