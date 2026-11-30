# Firmware interaction regression

Run `python3 tools/tests/interaction/run.py` from the recipe root.
It compiles the actual `stackchan_interaction.c` with the existing cJSON source,
simulated HTTP responses, WebRTC hooks, a deterministic clock, and touch events.
It performs no network, serial, audio, service or firmware operations.

The cases verify the privacy barrier before issuing human credentials, scoped
grant checks, monotonic call phases, late start/ready/connected cancellation,
standby ringing cleanup, normal prior-AI restoration, terminal cleanup ack
before a resumed AI starts, and fail-closed network/abnormal-call handling.
Both HTTP and HTTPS configurations run the same cases. Additional checks verify
persistent client reuse, HTTPS CA attachment and redirect refusal, timeout
selection, clearing borrowed response/body pointers, and cleanup without replay
after transport errors, non-200 responses, oversized data or malformed JSON.
Typed control results distinguish transport, HTTP, authentication, protocol,
normal cleanup-pending and local failures. Error text only comes from fixed
allowlisted codes; unknown provider text is discarded. Cleanup-pending preserves
the healthy connection, while authentication/protocol failures during readiness
close the call without issuing a grant.

Standby poll failures use equal-jitter exponential backoff (1–2, 2–4, 4–8,
8–16, then 15–30 seconds). A valid poll resets the interval to one second and
an explicit tap bypasses backoff. Active poll failures still close media on the
first failure; the backoff does not extend a call lease or resume recording.
These conditions are exercised in both HTTP and HTTPS configurations.
Only a cold HTTPS poll in strict standby (no media, call, AI intent, retained
cleanup identity, pending touch command or shutdown) may use a 15-second timeout.
Warm HTTPS polls and all active/cleanup paths retain a five-second HTTP timeout
parameter (not a proven total deadline for a reused TLS socket);
plain HTTP retains two seconds. Regressions cover these boundaries and touch
cancellation during the longer cold poll. Numeric failure diagnostics are read
before client cleanup and never include an origin, bearer key, or request body.
The connection-event flag applies to the current request; a reused connection
can legitimately have no new connection event.
TCP_NODELAY is applied only to the control socket on each actual connection
event, after TLS completes. Tests cover warm reuse, reconnect, valid descriptor
zero, missing sockets, failed option/readback calls and errno restoration even
when getters or logging change it. Optional socket tuning never rejects the
HTTP request. Diagnostic builds read back the setting once per connection;
this does not claim to improve the preceding TLS handshake or prove a network fix.
Hardware still must verify both audio directions, spoken acceptance/rejection,
speaker queue drain and transport teardown under load.

Use the default test command for the call-volume firmware. After applying the optional HTTP experiment, pass `--http-experiment` to exercise its standby connection-reuse cases.
