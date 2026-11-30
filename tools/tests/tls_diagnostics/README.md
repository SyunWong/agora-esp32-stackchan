# Optional TLS handshake observer

Run `python3 tools/tests/tls_diagnostics/run.py`. It compiles the actual firmware
observer with harmless stubs and checks strict line matching, malformed/thread
prefixes, unknown and sensitive text, levels 3/4, integer bounds, saturation,
owner/request scope, and rejection of build-time debug levels other than 2.
`TLS_DIAGNOSTICS_ONLY=1 python3 tools/tests/interaction/run.py` verifies the
observer scope surrounds actual control `perform`, including failed and
cancelled requests. Neither test accesses a device or network.

`CONFIG_STACKCHAN_TLS_HANDSHAKE_DIAGNOSTICS` defaults off. The diagnostic build
requires network diagnostics, mbedTLS debug enabled, and its INFO level (2).
The project linker wraps `mbedtls_esp_enable_debug_log`, installs a replacement
callback, and never invokes the original raw logger. Only the active control
task is observed; no SDK files or TLS/network policy are changed.

Only fixed phase IDs and strictly parsed numbers reach the logger. Each phase
logs at most once per request; one summary follows the handshake attempt.
Warm requests without a handshake produce no TLS-observer lines. Return counts
are **observed return logs**, not all BIO calls: mbedTLS suppresses WANT_READ.
Positive send/receive return bytes are accumulated, with saturation.

| Phase | Observed mbedTLS client state |
| --- | --- |
| 1 | CLIENT_HELLO |
| 2 | SERVER_HELLO |
| 3 | SERVER_CERTIFICATE |
| 4 | SERVER_KEY_EXCHANGE |
| 5 | CERTIFICATE_REQUEST |
| 6 | SERVER_HELLO_DONE |
| 7 | CLIENT_CERTIFICATE |
| 8 | CLIENT_KEY_EXCHANGE |
| 9 | CERTIFICATE_VERIFY |
| 10 | CLIENT_CHANGE_CIPHER_SPEC |
| 11 | CLIENT_FINISHED |
| 12 | SERVER_CHANGE_CIPHER_SPEC |
| 13 | SERVER_FINISHED |
| 14 | FLUSH_BUFFERS |
| 15 | HANDSHAKE_WRAPUP (if no prior done event) |
| 16 | `handshake: done`; subsequent events are ignored |

For the pinned TLS 1.2 implementation, phase 2 occurs **after** the previous
ClientHello output has flushed to the socket BIO. It proves local acceptance,
not remote delivery. Phase 3 means ServerHello parsing advanced to the
certificate stage; phase 4 means the preceding certificate stage passed or was
skipped by the negotiated protocol. Do not equate stage entry with completion.

`rx=0`, `first_rx_ms=-1`, `want=5`, `in_left=0` at phase 2 means the observer saw
no returned TLS record-header bytes. A positive `rx` and a larger `want` with
`in_left < want` distinguish partial record input. These numeric fields describe
the last `mbedtls_ssl_fetch_input` operation; they do not identify MTU or server
policy as a cause. `tx`/`rx` count TLS transport bytes, never payload contents.

The observer allocates no heap or task; its static trace is 64 bytes on the
native test platform. Enabling upstream debug formatting also introduces
512-byte and 532-byte nested temporary stack buffers before optimization.
This is a temporary diagnostic build, not a reason to leave debugging enabled
in the everyday firmware.
