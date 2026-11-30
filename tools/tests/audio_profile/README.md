# Scoped voice profile check

Run `python3 tools/tests/audio_profile/run.py`. The test compiles the actual
application wrapper against a stub SDK and checks its exact activation guard,
voice parameters, preserved scheduling/filter/gain, and allocation failure.
It does not access the network, device or audio hardware.

The IDF build/map must separately confirm `--wrap=afe_config_init` resolves the
capture call through the wrapper. Hardware verification must confirm the actual
AFE pipeline reports voice-call AEC, NLP and WebRTC NS, and that bidirectional
speech remains clear without feed overflows or clipped audio.
