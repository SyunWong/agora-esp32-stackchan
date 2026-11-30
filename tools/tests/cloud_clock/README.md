Run `python3 tools/tests/cloud_clock/run.py` from the outer project.

Compiles the actual `webrtc_utils_time.c` and extracts the boot clock branch from
`stackchan_human.c`. Simulated SNTP verifies that HTTPS does not accept a plausible
build clock as synchronization; offline/init failures and timeout waits retain
the closed uplink and continue display ticks. A hotspot appearing after 65 seconds
still reaches cloud time synchronization; local HTTP keeps its 30-second Wi-Fi
timeout. It also checks the local HTTP path
and propagation of exact SNTP timeout/error results. No device, cloud request or
firmware build is involved. Actual CA validation, handshake memory and HTTP
connection reuse still require target integration testing.
