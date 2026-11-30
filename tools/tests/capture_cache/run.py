#!/usr/bin/env python3
"""Test exact vendor-source patching and execute the patched fetch-cache code."""
import hashlib
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
APP = HERE.parents[2] / "esp-webrtc-solution/solutions/agora_demo"
SOURCE = APP / "managed_components/espressif__esp_capture/impl/capture_audio_src/capture_audio_aec_src.c"
PATCH = APP / "cmake/stackchan_capture_cache.cmake"


def cmake_command():
    found = os.environ.get("CMAKE") or shutil.which("cmake")
    if not found and (APP / "build/CMakeCache.txt").exists():
        match = re.search(r"^CMAKE_COMMAND:INTERNAL=(.+)$", (APP / "build/CMakeCache.txt").read_text(), re.M)
        found = match.group(1) if match else None
    if not found:
        raise SystemExit("Set CMAKE to the CMake executable or activate the IDF environment")
    return found


def function_body(code, name):
    start = code.index("static esp_capture_err_t " + name + "(")
    opening = code.index("{", start)
    depth = 1
    end = opening + 1
    while depth:
        depth += (code[end] == "{") - (code[end] == "}")
        end += 1
    return code[start:end]


def main():
    original = SOURCE.read_text()
    digest = hashlib.sha256(SOURCE.read_bytes()).hexdigest()
    with tempfile.TemporaryDirectory(prefix="stackchan-capture-cache-") as directory:
        build = Path(directory)
        script = build / "patch.cmake"
        script.write_text(f'include("{PATCH}")\nstackchan_prepare_capture_source("${{INPUT}}" "${{OUTPUT}}")\n')
        for label, content, valid in (
            ("valid", original, True),
            ("missing", original.replace("    int                         cache_size;\n", "    int changed_cache;\n"), False),
            ("duplicate", original + "\n    int                         cache_size;\n", False),
        ):
            source = build / f"{label}.c"
            output = build / f"{label}-patched.c"
            source.write_text(content)
            result = subprocess.run([cmake_command(), f"-DINPUT={source}", f"-DOUTPUT={output}", "-P", str(script)], capture_output=True, text=True)
            assert (result.returncode == 0) == valid, result.stdout + result.stderr
            if not valid:
                assert not output.exists()
                assert "StackChan capture patch:" in result.stderr
        patched = (build / "valid-patched.c").read_text()
        assert hashlib.sha256(SOURCE.read_bytes()).hexdigest() == digest
        feed_read = "int read_size = src->cache_size * get_src_channel(src);"
        assert patched.count(feed_read) == original.count(feed_read) == 3
        start = patched.index("    int audio_chunksize = src->afe_handle->get_feed_chunksize(src->afe_data);")
        end = patched.index("    if (src->data_on_vad)", start)
        # Execute the actual generated sizing/allocation statements and complete
        # read_frame function, with synthetic AFE frames and no SDK/hardware.
        sizing = patched[start:end] + "    src->cached_frame = capture_calloc(1, src->fetch_cache_size);\n"
        (build / "sizing.inc").write_text(sizing)
        (build / "read_frame.inc").write_text(function_body(patched, "audio_aec_src_read_frame"))
        executable = build / "capture-cache-test"
        command = shlex.split(os.environ.get("CC", "cc")) + ["-std=c11", "-Wall", "-Wextra", "-Werror", f"-I{build}", str(HERE / "regression.c"), "-o", str(executable)]
        subprocess.run(command, check=True)
        subprocess.run([str(executable)], check=True)
        print("PASS: exact CMake patch; missing/duplicate fragments fail; vendor source unchanged")


if __name__ == "__main__":
    main()
