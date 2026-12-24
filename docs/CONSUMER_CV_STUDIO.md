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

```sh
cargo build -p browser-workbench-webkitgtk-worker --no-default-features --features native
xvfb-run -a python3 scripts/consumer_cv_studio.py --cv-studio ../cv-studio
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

Console, DOM, keyboard and pointer support is injected into the page, not
engine truth. A page can see and defeat the console bridge.

## Authority

The one script-message handler the host injects turns whatever a page posts into
a console event and nothing else: `tests/test_content_authority.py`, which covers
forged messages only. A page also controls its title and can raise dialogs and
permission requests through the engine; the test does not cover those. The loopback fixture and the editor get no
token and cannot add steps to a run spec. The workflow's JavaScript is declared
in the spec, and runs in the page, so its result is page-controlled data: it is
compared, never executed.

## Observed

2026-12-23, x86_64 NixOS, WebKitGTK 2.52.6 under Xvfb: passed against CV Studio
`981ed00` (v0.12.0) and `7277f80` (cv-studio pull request 5). CI does not run
this consumer; it is a native-host check.

## Not covered

Supplier swap records (VU-K10) to reference these runs from, the Playwright
oracle, repeated runs, the persistent-profile variant, CV Studio's hosted mode,
and any authenticated site. The workflow exercises no sign-in, so it qualifies
no authentication boundary beyond the one above.
