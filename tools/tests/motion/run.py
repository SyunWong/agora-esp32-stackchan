#!/usr/bin/env python3
"""Compile the actual optional motor module against bounded hardware stubs. No device I/O."""
from pathlib import Path
import os
import shlex
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
APP = HERE.parents[2] / 'esp-webrtc-solution/solutions/agora_demo/main'

def main():
    with tempfile.TemporaryDirectory(prefix='stackchan-motion-') as directory:
        build = Path(directory)
        for name in ('stackchan_motion.c', 'stackchan_motion.h', 'stackchan_motion_math.h'):
            shutil.copyfile(APP / name, build / name)
        shutil.copyfile(HERE / 'stubs.h', build / 'stubs.h')
        for name in ('esp_err.h', 'driver/i2c_master.h', 'driver/uart.h', 'esp_board_manager.h',
                     'esp_heap_caps.h', 'esp_io_expander.h', 'esp_log.h', 'esp_timer.h',
                     'freertos/FreeRTOS.h', 'freertos/task.h', 'nvs.h', 'nvs_flash.h'):
            p = build / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text('#include "stubs.h"\n')
        command = shlex.split(os.environ.get('CC', 'cc')) + [
            '-std=c11', '-Wall', '-Wextra', '-Werror', '-DCONFIG_STACKCHAN_HEAD_MOTION=1',
            f'-I{build}', str(HERE / 'regression.c'), '-o', str(build / 'motion-test')]
        subprocess.run(command, check=True)
        subprocess.run([str(build / 'motion-test')], check=True)

if __name__ == '__main__':
    main()
