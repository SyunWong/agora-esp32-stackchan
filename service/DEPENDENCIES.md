# PoC dependencies

Agora Web SDK 4.24.10, downloaded from https://registry.npmjs.org/agora-rtc-sdk-ng/-/agora-rtc-sdk-ng-4.24.10.tgz. Local served file is ignored; SHA256: 31eef1a11301aea58e4df3e584ff16b285f3dc2585c21fca75b75d6583ca0f0b.

`agora_token/` files are the official AgoraIO/Tools Python3 AccessToken2 builder, fetched 2026-11-26 from https://github.com/AgoraIO/Tools/tree/master/DynamicKey/AgoraDynamicKey/python3/src . Source copyright and repository LICENSE retained. These files require only Python standard library.

`server.py` binds only 127.0.0.1:8765 and rejects foreign Host/Origin/cross-site requests. It is a temporary single-session PoC, not a deployable cloud authentication service. It never starts an Agent. Existing App Certificate remains server-side; device receives only a 30-minute WHIP JWT, and browser gets RTC credentials valid for at most 10 minutes.

## Optional local development services

The deployed Worker uses the modules listed in `tools/bundle_cloud.py`. The Python servers below support the earlier development flows. Run them from the repository root after fetching the pinned Web SDK. Each reads `AGORA_APP_ID` and `AGORA_APP_CERTIFICATE` from the process environment.

- `python service/server.py` runs the human-only diagnostic at `http://127.0.0.1:8765/`. Set `STACKCHAN_WIFI_SSID` and `STACKCHAN_WIFI_PASSWORD` for its firmware header. The script creates the development checkout's private session header for a short-lived PoC channel. Supply an otherwise unconfigured demo checkout. To renew this specific PoC header and channel, use `--reuse-channel`. Starting this server does not flash hardware.
- `python service/ai_server.py` runs authenticated device control on the development LAN and the locally hosted caller UI at `http://127.0.0.1:8769/`. Install the Agora Python agent SDK with AgentKit and HTTPX in the local environment. Configure `DEEPSEEK_API_KEY` and `FISH_AUDIO_API_KEY`. Provide an owner-readable `private/ai-control.json` containing the development computer's LAN `host`, integer `port`, and a random `key` matching the development firmware. Limit this plain HTTP development service to a trusted LAN.
- `python service/microphone_monitor.py` opens a loopback listener for the AI development session recorded in `private/ai-session-journal.json`. The operator explicitly starts monitoring. The monitor's browser does not open a microphone.

Run service regressions with `python -m unittest discover -s service/tests`. SDK parity checks run when the optional SDK is installed. Run the hosted caller’s offline lifecycle tests with `node tools/tests/caller/run.cjs`.
