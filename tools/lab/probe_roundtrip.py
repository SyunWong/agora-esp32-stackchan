"""Capture a bounded firmware probe and restore the app running before the probe."""
import argparse
import json
import os
from pathlib import Path
import signal
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from install_interactive import ROOT, identity, install, port_for, validate_backup, validate_image


def capture(usb, out, seconds):
    import serial

    deadline = time.monotonic() + 30
    while True:
        try:
            stream = serial.Serial(port_for(usb), 115200, timeout=0.25)
            break
        except serial.SerialException:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.25)
    markers = (b'Wi-Fi timeout', b'Entering gdb stub', b'PoC session closed',
               b'Clock invalid', b'Failed to create audio src thread')
    with stream, (out / 'serial.log').open('wb') as log:
        deadline = time.monotonic() + seconds
        tail = b''
        while time.monotonic() < deadline:
            data = stream.read(8192)
            if data:
                log.write(data)
                log.flush()
                tail = (tail + data)[-4096:]
                if any(marker in tail for marker in markers):
                    return


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--usb-identity', required=True, type=identity)
    parser.add_argument('--backup-dir', required=True, type=Path)
    parser.add_argument('--candidate', required=True, type=Path)
    parser.add_argument('--seconds', type=int, default=40)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    if not 20 <= args.seconds <= 2100:
        parser.error('Capture time must be between 20 and 2100 seconds')
    private = (ROOT / 'private').resolve()
    backup = args.backup_dir.resolve()
    if private not in backup.parents:
        parser.error('Select a backup in this checkout’s private directory')
    validate_backup(backup, args.usb_identity)
    image = args.candidate.read_bytes()
    validate_image(image)
    if not args.apply:
        print('Probe and backup validated. Add --apply to run the round trip.')
        return

    os.umask(0o077)
    out = private / ('probe-' + str(time.time_ns()))
    out.mkdir(mode=0o700)
    install(args.usb_identity, backup, image, out / 'install')
    try:
        capture(args.usb_identity, out, args.seconds)
    finally:
        previous = (out / 'install' / 'restore-app.bin').read_bytes()
        size = validate_image(previous, padded=True)
        install(args.usb_identity, backup, previous[:size], out / 'restore')
        result = {'restored': True, 'usb_identity': args.usb_identity}
        (out / 'result.json').write_text(json.dumps(result) + '\n')
        print('Previous application restored and verified. Evidence:', out)


if __name__ == '__main__':
    def interrupted(signum, frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, interrupted)
    main()
