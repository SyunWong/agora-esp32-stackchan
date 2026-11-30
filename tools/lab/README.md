# StackChan development utilities

The original project used these scripts to exercise the local prototype and diagnose the robot. For the normal build, deployment, backup and installation workflow, follow the [build guide](../../docs/GETTING-STARTED.md).

| Script | Use |
| --- | --- |
| `preview_caller.py --origin https://robot.example.com` | Serve the local caller on loopback and forward its allowlisted calls to the chosen deployment. Fetch the pinned web SDK first. |
| `configure_probe.py` | Prepare the offline probe configuration in a disposable ESP-IDF checkout after generating the CoreS3 board profile. |
| `probe_roundtrip.py` | Validate a probe against a private backup. With `--apply`, install the probe, collect serial logs and restore the previously running application. Supply the backup directory, candidate image and USB identity. |
| `capture_whale_boot.py` | Identify the restored firmware’s display from its USB boot log. Takes a verified round-trip evidence directory and matching USB identity. |
| `summarize_probe.py`, `summarize_rtc.py`, `summarize_browser.py` | Summarize an offline probe directory, RTC capture directory or browser telemetry file, respectively. |
| `wifi_setup.py`, `apply_test_wifi.py` | Enter Wi-Fi settings through a loopback-only form, then apply them to the private lab firmware header. |
| `prepare_interactive.py --address LAN_IP` | Create a local control key and point the private firmware header to the local prototype server on that LAN address. |
| `prepare_cloud.py` | Prepare the original lab deployment bindings in `private/cloud/`. It reads provider values from `private/providers.env` or an explicit `--env-file`. |
| `cloud_smoke.py --simulate-device` | Exercise a separate lab deployment using those lab bindings. This starts a real, bounded agent session and requires an idle deployment with no physical device online. |
| `query_ai_health.py` | Summarize the local active session using the provider settings from the process environment. Optional `--check-llm` also queries DeepSeek model metadata. |

Hardware tools use the ESP-IDF Python environment with pySerial and esptool. The cloud smoke tool uses `requests`, and the lab bindings importer uses `python-dotenv`. The session queries require the service's Agora SDK environment.

The early single-device backup and installation scripts were replaced by the portable `tools/install_interactive.py` and its offline checks in `tools/check_release_tools.py`. The probe round trip uses that same installer for both writes. Device identities, reference flash dumps, credentials and captures are supplied locally.

Run the lab-only offline tests with `python3 -m unittest discover -s tools/lab`.
