"""Capture the restored whale's panel autodetection without flashing anything.

Run only after probe_roundtrip.py has restored and verified the original app,
with other serial monitors closed. Raw boot logs stay private.
"""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

import serial

os.umask(0o077)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from install_interactive import identity, port_for
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('folder', type=Path, help='Private probe evidence directory')
parser.add_argument('--usb-identity', required=True, type=identity)
args = parser.parse_args()
folder = args.folder.resolve()
result = json.loads((folder / 'result.json').read_text())
if result.get('restored') is not True:
    raise SystemExit('Original firmware restoration must be verified first')
if result.get('usb_identity') != args.usb_identity:
    raise SystemExit('Selected USB identity differs from the verified probe')
port = port_for(args.usb_identity)
with (folder / 'whale-reset.log').open('w') as output:
    subprocess.run([sys.executable, '-u', '-m', 'esptool', '--chip', 'esp32s3',
                    '--port', port, '--before', 'usb-reset', '--after', 'watchdog-reset',
                    'read-mac'], stdout=output, stderr=subprocess.STDOUT,
                   check=True, timeout=30)
deadline = time.monotonic() + 10
while True:
    try:
        stream = serial.Serial(port, 115200, timeout=.25)
        break
    except serial.SerialException:
        if time.monotonic() >= deadline:
            raise
        time.sleep(.25)
with stream, (folder / 'whale-boot.log').open('wb') as output:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        data = stream.read(4096)
        if data:
            output.write(data)
log = (folder / 'whale-boot.log').read_text(errors='replace')
lines = [re.sub(r'\x1b\[[0-9;]*m', '', line) for line in log.splitlines()
         if 'ILI9342 read-back' in line or '[Autodetect] board_M5Stack' in line]
(folder / 'panel-identification.json').write_text(json.dumps({'panel_log':lines}, indent=2)+'\n')
print('\n'.join(lines) if lines else 'Panel variant log not captured; no panel type assumed.')
