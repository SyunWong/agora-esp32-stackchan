#!/usr/bin/env python3
"""Exercise the actual strict TLS observer without SDK/network/device access."""
from pathlib import Path
import os
import shlex
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
APP = HERE.parents[2] / 'esp-webrtc-solution/solutions/agora_demo/main'

def main():
    with tempfile.TemporaryDirectory(prefix='stackchan-tls-diag-') as directory:
        build = Path(directory)
        for name in ('stackchan_tls_diagnostics.c', 'stackchan_tls_diagnostics.h'):
            shutil.copyfile(APP / name, build / name)
        shutil.copyfile(HERE / 'stubs.h', build / 'stubs.h')
        for name in ('sdkconfig.h', 'esp_log.h', 'esp_timer.h', 'freertos/FreeRTOS.h',
                     'freertos/task.h', 'mbedtls/debug.h', 'mbedtls/ssl.h'):
            path = build / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('#include "stubs.h"\n')
        command = shlex.split(os.environ.get('CC', 'cc')) + [
            '-std=c11', '-Wall', '-Wextra', '-Werror',
            '-DCONFIG_STACKCHAN_TLS_HANDSHAKE_DIAGNOSTICS=1', '-DCONFIG_MBEDTLS_DEBUG=1',
            f'-I{build}', str(HERE / 'regression.c'), '-o', str(build / 'test')]
        subprocess.run(command + ['-DCONFIG_MBEDTLS_DEBUG_LEVEL=2'], check=True)
        subprocess.run([str(build / 'test')], check=True)
        for level in (1, 3, 4):
            result = subprocess.run(command + [f'-DCONFIG_MBEDTLS_DEBUG_LEVEL={level}'], capture_output=True, text=True)
            assert result.returncode and 'Handshake diagnostics require opt-in' in result.stderr
        print('TLS diagnostic invalid-level build guards passed')

if __name__ == '__main__':
    main()
