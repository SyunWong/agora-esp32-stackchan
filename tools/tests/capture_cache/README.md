# AFE input/output cache regression

Run `python3 tools/tests/capture_cache/run.py`. It runs the actual CMake patch
against the vendor source and rejects missing or duplicate patch anchors. The
vendor file is hash checked unchanged. Then it compiles the generated sizing
statements and complete `audio_aec_src_read_frame` function with simulated AFE
frames, verifying contiguous samples, timestamps and allocation guard bytes for
different feed/fetch frame sizes. No network, serial or hardware access occurs.

The IDF build additionally checks that exactly one target source is replaced.
The patched copy lives only in the build directory and keeps the capture target's
original include directories and compiler settings.
