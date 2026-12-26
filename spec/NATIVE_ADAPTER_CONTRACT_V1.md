# Native adapter contract v1

The host runner and a native adapter process communicate over one ordered,
bidirectional, line-delimited JSON channel. This document is the contract; the
WebKitGTK worker is its first implementation.

The adapter is a subordinate process, not a peer service. It binds no socket,
accepts no external connection, and holds no authority over the run. The host
owns session identity, evidence, causality, and every decision.

## Channel

| Direction | Stream | Framing |
| --- | --- | --- |
| host to adapter | adapter `stdin` | one UTF-8 JSON object per line |
| adapter to host | adapter `stdout` | one UTF-8 JSON object per line |
| adapter diagnostics | adapter `stderr` | free text, captured as raw evidence |

No frame may contain a literal newline. `stdout` carries protocol frames only;
anything a library prints to `stdout` corrupts the channel, so the adapter
redirects library chatter to `stderr`.

## Request frames

```json
{"v": 1, "seq": 1, "op": "session.open", "params": {}}
```

- `seq` starts at 1 and increases by exactly 1 per request.
- The host has at most one request in flight. There is no pipelining.
- An unknown `op` is an error reply, never a silent success.

## Response frames

Every adapter line carries `ordinal`, a single counter shared by all frame
kinds, starting at 1 and increasing by exactly 1.

```json
{"v": 1, "ordinal": 1, "type": "ready",  "identity": {}}
{"v": 1, "ordinal": 2, "type": "event",  "kind": "load-changed", "monotonic_ms": 12, "payload": {}}
{"v": 1, "ordinal": 3, "type": "reply",  "seq": 1, "ok": true, "result": {}}
```

- `ready` appears exactly once, as `ordinal` 1, before any other frame. It
  carries the engine, GTK, and adapter build identity the host records.
- `event` frames are raw engine callbacks. The adapter reports what a callback
  gave it and nothing else: it never synthesizes an event, never coalesces two
  callbacks into one, and never normalizes. Normalization is host-side.
- `reply` frames terminate exactly one request. Exactly one reply per `seq`,
  in request order.

Because events and replies share one `ordinal` sequence, the host can place
every engine observation before or after each reply without guessing. A gap in
`ordinal` is an integrity failure and terminates the run; it is never patched
over by requesting the missing range.

## Errors

```json
{"v": 1, "ordinal": 7, "type": "reply", "seq": 3, "ok": false,
 "error": {"code": "backend_rejected", "message": "bounded", "details": {}}}
```

Adapter error codes are drawn from the protocol's stable set. The adapter
never retries an effect and never converts a failure into a partial success.
An operation the pinned engine surface cannot express returns
`capability_unsupported` rather than an approximation.

## Lifecycle

1. Host spawns the adapter with a controlled environment and no inherited
   `stdout`.
2. Adapter initializes GTK, emits `ready`, and enters its main loop.
3. Host sends `handshake` and verifies the declared protocol version and
   engine identity against the pins.
4. Host issues declared operations, one at a time.
5. Host sends `shutdown`. The adapter replies, closes its windows, and exits 0.
6. If the adapter does not exit within the declared grace period the host
   terminates it and records a deviation. A killed adapter never upgrades to a
   clean teardown in the result.

An adapter that exits unexpectedly ends the run. Captured evidence is flushed
and marked incomplete. The host does not infer that an in-flight action had no
effect, because a crash after a native effect looks identical to a crash
before it.

## Operation surface

| `op` | Purpose | Reply |
| --- | --- | --- |
| `handshake` | version and engine identity | immediate |
| `session.open` | create the window and the first hosted content view | immediate |
| `page.new` | add a content view to the session | immediate |
| `page.list` | enumerate live content views | immediate |
| `page.close` | drop one content view | immediate |
| `page.navigate` | begin a navigation; acceptance only | immediate |
| `page.observe` | read engine-owned page state | immediate |
| `page.evaluate` | evaluate declared JavaScript, return its JSON projection | deferred |
| `page.snapshot` | capture an engine snapshot as inline PNG bytes | deferred |
| `page.decide` | resolve one browser-owned request | immediate |
| `page.terminate` | kill the page's web process | immediate |
| `shutdown` | orderly teardown | immediate |

### Browser-owned requests

Script dialogs, permission requests, file choosers, and downloads are raised by
the engine. Except for downloads, the adapter holds them open until the host
decides. The adapter
emits an event carrying an opaque token and the default decision, and answers
nothing on its own.

`page.decide` consumes a token exactly once. A second decision on the same
token is `precondition_failed`, because a decision that could be replayed is
not a decision. Every default is the refusing one: deny, or cancel.

Downloads are the exception to holding: the engine starts them without a host
decision, and the host can only cancel one. They are constrained to a host-declared quarantine
directory supplied at `session.open`. Without it the engine picks its own
destination and the file escapes the evidence boundary before the host ever
sees it.

### Authentication challenges

The adapter holds no credentials. It cancels every engine authentication
challenge and emits `authentication-requested` with the host, port, scheme and
proxy flag, and no page-supplied text. No operation answers one, and
`session.authentication` is declared unsupported.

### Deferred replies

`page.evaluate` and `page.snapshot` resolve asynchronously in the engine. The
adapter replies when the engine resolves, so engine events observed while the
operation is in flight are emitted first and keep their place in the ordinal
sequence. The host still has exactly one request outstanding, and the reply
still terminates it exactly once; only the wall-clock gap widens.

Inline evidence is bounded. A snapshot whose encoded payload exceeds the
declared bound is an `evidence_incomplete` error, never a downscaled or
cropped image.

`page.await` is deliberately absent. Waiting is a host concern evaluated over
the ordered event stream, which is why the capability matrix declares
`page.await` with `provider: host`. An adapter-side wait would hide the engine
events the evidence exists to record.

Operations outside this table are not yet implemented and return
`capability_unsupported`. That is the honest state of slice 1, and it is what
the capability report says.
