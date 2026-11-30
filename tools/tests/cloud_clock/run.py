#!/usr/bin/env python3
"""Exercise actual SNTP utility and boot clock branch with no network/hardware."""
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
APP = ROOT / "esp-webrtc-solution/solutions/agora_demo"
TIME_SOURCE = ROOT / "esp-webrtc-solution/components/webrtc_utils/webrtc_utils_time.c"


def main():
    source = (APP / "main/stackchan_human.c").read_text()
    start = "    bool cloud_control = false;"
    end = "    time_t now = time(NULL);"
    assert source.count(start) == source.count(end) == 1
    boot = source.split(start, 1)[1].split(end, 1)[0]
    with tempfile.TemporaryDirectory(prefix="stackchan-cloud-clock-") as directory:
        build = Path(directory)
        (build / "esp_log.h").write_text('''#pragma once
#include <stdio.h>
#define ESP_LOGI(tag,...) do { if(0) { (void)(tag); printf(__VA_ARGS__); } } while(0)
#define ESP_LOGW(tag,...) ESP_LOGI(tag,__VA_ARGS__)
#define ESP_LOGE(tag,...) ESP_LOGI(tag,__VA_ARGS__)
''')
        (build / "esp_netif.h").write_text('''#pragma once
#include <stdint.h>
typedef int esp_err_t;
#define ESP_OK 0
#define ESP_ERR_TIMEOUT 1
#define ESP_FAIL -1
''')
        (build / "esp_netif_sntp.h").write_text('''#pragma once
#include "esp_netif.h"
typedef struct { int unused; } esp_sntp_config_t;
#define CONFIG_LWIP_SNTP_MAX_SERVERS 2
#define ESP_NETIF_SNTP_DEFAULT_CONFIG_MULTIPLE(...) ((esp_sntp_config_t){0})
#define ESP_SNTP_SERVER_LIST(...) 0
#define pdMS_TO_TICKS(ms) (ms)
int esp_netif_sntp_sync_wait(unsigned);
int esp_netif_sntp_init(const esp_sntp_config_t *);
''')
        shutil.copyfile(TIME_SOURCE, build / "time_source.c")
        (build / "boot_source.c").write_text("static void boot_clock(void)\n{\n" + start + boot + "}\n")
        for scheme in ("http", "https"):
            executable = build / ("clock-test-" + scheme)
            command = shlex.split(os.environ.get("CC", "cc")) + [
                "-std=c11", "-Wall", "-Wextra", "-Werror", f"-I{build}",
                f'-DSTACKCHAN_CONTROL_URL="{scheme}://test.invalid"',
                str(HERE / "regression.c"), "-o", str(executable),
            ]
            subprocess.run(command, check=True)
            cases = ("early", "late") if scheme == "https" else ("early", "timeout")
            for case in cases:
                subprocess.run([str(executable), case], check=True)


if __name__ == "__main__":
    main()
