#!/usr/bin/env python3
"""Compile the actual scoped AFE wrapper against a deterministic SDK stub."""
import os
from pathlib import Path
import shlex
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parents[2] / "esp-webrtc-solution/solutions/agora_demo/main/stackchan_afe.c"
HEADER = """#pragma once
#include <stdbool.h>
typedef struct { int marker; } srmodel_list_t;
typedef enum { AFE_TYPE_SR, AFE_TYPE_VC, AFE_TYPE_VC_8K, AFE_TYPE_FD } afe_type_t;
typedef enum { AFE_MODE_LOW_COST, AFE_MODE_HIGH_PERF } afe_mode_t;
enum { AEC_MODE_SR_LOW_COST=0, AEC_MODE_FD_LOW_COST=5, AEC_NLP_LEVEL_AGGR=1, AFE_NS_MODE_WEBRTC=0 };
typedef struct {
 bool aec_init,ns_init,agc_init,vad_init,wakenet_init,se_init;
 int aec_mode,aec_nlp_level,afe_ns_mode,aec_filter_length,afe_perferred_core;
 float afe_linear_gain;
 char *ns_model_name;
 afe_type_t afe_type;
 afe_mode_t afe_mode;
} afe_config_t;
"""


def main():
    with tempfile.TemporaryDirectory(prefix="stackchan-afe-test-") as directory:
        build = Path(directory)
        (build / "esp_afe_config.h").write_text(HEADER)
        (build / "esp_log.h").write_text('#pragma once\n#include <stdio.h>\n#define ESP_LOGI(tag,...) do { if(0) { (void)(tag); printf(__VA_ARGS__); } } while(0)\n')
        executable = build / "audio-profile-test"
        cmd = shlex.split(os.environ.get("CC", "cc")) + [
            "-std=c11", "-Wall", "-Wextra", "-Werror", f"-I{build}",
            str(SOURCE), str(HERE / "regression.c"), "-o", str(executable),
        ]
        subprocess.run(cmd, check=True)
        subprocess.run([str(executable)], check=True)


if __name__ == "__main__":
    main()
