# Named consumer: CV Studio editor debugging (BW-K01)

Decided 2026-12-23: the first named consumer of Browser Workbench is debugging
the [CV Studio](https://github.com/bayleafwalker/cv-studio) editor. It is a
real editor with its own behaviour to observe (saves, a preview frame,
background requests), it runs entirely on loopback, and it starts with invented
example content, so no personal data is involved. The choice can be revisited;
nothing else depends on it.

## Workflow

`examples/consumer-cv-studio.json`: open the editor in an ephemeral WebKitGTK
session, change the name field, wait for the editor to report the save, check
the preview frame, observe state, DOM, console, network and a screenshot, and
export. `scripts/consumer_cv_studio.py` starts CV Studio with an empty scratch
content folder, runs the spec, checks the file CV Studio wrote, and confirms
that requiring `page.observe.accessibility` is refused.

On a Wayland desktop GTK ignores the display `xvfb-run` sets up, so unset
`WAYLAND_DISPLAY` to keep the window off the desktop.

The script builds the worker from this checkout before it runs, so the recorded
revision is the one that ran (`-dirty` when the files differ from it).

```sh
cargo build -p browser-workbench-webkitgtk-worker --no-default-features --features native
env -u WAYLAND_DISPLAY GDK_BACKEND=x11 xvfb-run -a python3 scripts/native_authority.py
env -u WAYLAND_DISPLAY GDK_BACKEND=x11 xvfb-run -a python3 scripts/consumer_cv_studio.py --cv-studio ../cv-studio
```

The output directory holds `consumer-report.json` and, per run, the raw and
normalized traces, screenshot, export, capability report and manifest.

The host needs the pinned WebKitGTK 2.52.6. On NixOS, revision
`94e5fcc0c926264b8b7ca374b8cf31a49471f4a8` of nixpkgs provides it with `gtk4`,
`webkitgtk_6_0`, `glib-networking`, `pkg-config`, `cargo`, `rustc` and
`xvfb-run`.

## Unsupported and partial capabilities

A run that requires one of these is refused:

| Capability | Declared | Consequence for this consumer |
| --- | --- | --- |
| `page.observe.network` | partial (engine) | Requests and responses are recorded but cannot be required |
| `page.observe.accessibility` | partial (injected) | Not used |
| `session.authentication` | unsupported | No sign-in; a challenge is cancelled and recorded as `authentication.refused` |

Console, DOM, keyboard and pointer support is injected into the page, not
engine truth. A page can see and defeat the console bridge.

## Authority

The one script-message handler the host injects turns whatever a page posts into
a console event and nothing else (`tests/test_content_authority.py`, forged
messages). `scripts/native_authority.py` checks a hostile loopback page on the
real engine:

- neither its permission request nor its dialog is settled before the host
  decides, the page sees the host's refusal, and a decision token the page made
  up is refused;
- it does not become a writer and the lease does not move;
- its popup opens no page, and it cannot read or navigate to a local file;
- a download it starts stays in the quarantine directory, whatever name the
  server suggests;
- an HTTP authentication challenge is cancelled and recorded, no credential is
  sent, and a run that requires `session.authentication` is refused;
- a cookie set in one ephemeral session is not sent by the next.

Limits: a page needs no host decision to start a download (the file is written to
quarantine at once) or to navigate itself to another http(s) address. The engine
raises a proxy challenge once per session, so a later 407 shows only as a
`network.response` status and a load outcome of `authentication_refused` (a cancelled challenge on the
page itself reads `failed`). Of the
permission kinds, only geolocation is exercised.
Kerberos (Negotiate) and stored credentials are untested.

A page still controls its title, DOM and script results, so a title or a script
value is a claim by the page. This consumer checks the saved file outside the
browser for that reason.

The loopback fixture and the editor get no
token and cannot add steps to a run spec. The workflow's JavaScript is declared
in the spec, and runs in the page, so its result is page-controlled data: it is
compared, never executed.

## Observed

2026-12-23, x86_64 NixOS, WebKitGTK 2.52.6 under Xvfb: passed against CV Studio
`981ed00` (v0.12.0) and `7277f80` (cv-studio pull request 5). CI does not run
this consumer; it is a native-host check.

2026-12-26, same host and engine: the consumer passed against CV Studio
`482666a` and `scripts/native_authority.py` passed.

## Evidence and records

`consumer-report.json` carries a `conformance_reference`: adapter and engine
versions, both revisions, digests of the worker binary, spec, result and
manifest, and every capability the adapter does not fully support. A supplier swap record (VU-K10)
can cite it. No swap record does yet: the
[rehearsal of 2026-12-23](https://github.com/bayleafwalker/vuoro/blob/main/docs/verification/supplier-swap-rehearsal.md)
has no browser adapter row and replaced no supplier.

Each artifact is held to the spec's `max_artifact_bytes`, and the session export
has its own byte bound and is redacted. The raw and normalized traces on disk are
not redacted, so treat them as session content.

## Not covered

A browser adapter swap, the Playwright oracle, repeated runs, the
persistent-profile variant, CV Studio's hosted mode, form or token sign-in, and
any authenticated site.
