#!/usr/bin/env python3
"""Compile the real touch module against simulated BoardManager input.

Run from any directory. Requires Python 3 and a C11 host compiler (CC or cc).
No serial connection, SDK installation, network access, or credentials needed.
"""
import os
from pathlib import Path
import shlex
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
SOURCE = (HERE.parents[2] / "esp-webrtc-solution/solutions/agora_demo/main/stackchan_touch.c")
STUBS = {'esp_err.h': '#pragma once\ntypedef int esp_err_t;\n#define ESP_OK 0\n#define ESP_FAIL -1\n#define ESP_ERR_INVALID_STATE 0x103\nconst char *esp_err_to_name(esp_err_t e);\n', 'esp_lcd_touch.h': '#pragma once\n#include <stdint.h>\n#include "esp_err.h"\ntypedef void *esp_lcd_touch_handle_t;\ntypedef struct { uint16_t x,y; } esp_lcd_touch_point_data_t;\nesp_err_t esp_lcd_touch_read_data(esp_lcd_touch_handle_t t);\nesp_err_t esp_lcd_touch_get_data(esp_lcd_touch_handle_t t,esp_lcd_touch_point_data_t *p,uint8_t *n,uint8_t m);\n', 'dev_lcd_touch.h': '#pragma once\n#include "esp_lcd_touch.h"\ntypedef struct {esp_lcd_touch_handle_t touch_handle; void *io_handle;} dev_lcd_touch_handles_t;\n', 'esp_board_manager.h': '#pragma once\n#include "esp_err.h"\nesp_err_t esp_board_manager_init_device_by_name(const char *s);\nesp_err_t esp_board_manager_get_device_handle(const char *s,void **p);\nesp_err_t esp_board_manager_deinit_device_by_name(const char *s);\n', 'esp_log.h': '#pragma once\n#include <stdio.h>\n#define ESP_LOGI(tag,...) do { if(0) { (void)(tag); printf(__VA_ARGS__); } } while(0)\n#define ESP_LOGW(tag,...) ESP_LOGI(tag,__VA_ARGS__)\n'}


def main():
    if not SOURCE.is_file():
        raise SystemExit(f"Missing nested firmware checkout: {SOURCE}")
    with tempfile.TemporaryDirectory(prefix="stackchan-touch-test-") as directory:
        build = Path(directory)
        for name, content in STUBS.items():
            (build / name).write_text(content)
        executable = build / "touch-test"
        command = shlex.split(os.environ.get("CC", "cc")) + [
            "-std=c11", "-Wall", "-Wextra", "-Werror", f"-I{build}",
            f'-DSTACKCHAN_TOUCH_SOURCE="{SOURCE}"', str(HERE / "regression.c"),
            "-o", str(executable),
        ]
        subprocess.run(command, check=True)
        subprocess.run([str(executable)], check=True)


if __name__ == "__main__":
    main()
