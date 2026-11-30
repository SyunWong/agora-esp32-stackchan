"""Prepare private cloud bindings; provision the device only with --provision.

The source credential file is the existing local Quickstart .env. Values never
appear on stdout. The live local configuration and firmware remain untouched
unless --provision is explicitly passed after HTTPS smoke checks.
"""
import argparse
import getpass
import json
import os
from pathlib import Path
import re
import secrets
import time
import warnings
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]


def valid_password(value):
    if not isinstance(value, str) or not 0 < len(value) <= 128:
        return False
    try:
        return len(value.encode('utf-8')) <= 256
    except UnicodeError:
        return False


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--origin', required=True)
    parser.add_argument('--provision', action='store_true')
    parser.add_argument('--env-file', type=Path, default=ROOT / 'private' / 'providers.env')
    args = parser.parse_args(argv)
    url = urlsplit(args.origin)
    if (url.scheme != 'https' or not url.hostname or url.username or url.password
            or url.path or url.query or url.fragment or url.netloc != url.netloc.lower()):
        parser.error('An exact HTTPS origin is required')
    os.umask(0o077)
    directory = ROOT / 'private/cloud'
    directory.mkdir(parents=True, exist_ok=True)
    os.chmod(directory, 0o700)
    path = directory / 'bindings.json'
    changed = not path.exists()
    if not changed:
        bindings = json.loads(path.read_text())
        if bindings['PUBLIC_ORIGIN'] != args.origin:
            parser.error('Existing cloud origin differs; review before changing it')
    else:
        from dotenv import dotenv_values
        env = dotenv_values(args.env_file)
        keys = ('AGORA_APP_ID', 'AGORA_APP_CERTIFICATE', 'DEEPSEEK_API_KEY', 'FISH_AUDIO_API_KEY')
        if any(not isinstance(env.get(key), str) or not env[key].strip() for key in keys):
            parser.error('Required provider credentials are missing')
        bindings = {key: env[key].strip() for key in keys}
        bindings.update(PUBLIC_ORIGIN=args.origin, DEVICE_ID='stackchan-main',
            DEVICE_KEY=secrets.token_hex(32), CALLER_INVITE=secrets.token_urlsafe(32),
            INVITE_EXPIRES_AT=str(int(time.time()) + 30 * 86400))
    # Preserve all existing values, including the old invitation for rollback.
    # Never accept a password through argv or fall back to an echoed stdin prompt.
    if 'CALLER_PASSWORD' not in bindings:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter('error', getpass.GetPassWarning)
                password = getpass.getpass('Website password (hidden): ')
        except (EOFError, getpass.GetPassWarning):
            parser.error('Hidden password input is unavailable; use an interactive terminal')
        if not valid_password(password):
            parser.error('Website password must be 1..128 characters and at most 256 UTF-8 bytes')
        bindings['CALLER_PASSWORD'] = password
        password = None
        changed = True
    elif not valid_password(bindings['CALLER_PASSWORD']):
        parser.error('Existing website password is invalid; no bindings were changed')
    if changed:
        path.write_text(json.dumps(bindings, indent=2) + '\n')
        os.chmod(path, 0o600)
    # Public share URL contains no credential. Do not refresh legacy invite links.
    share = directory / 'caller-url.txt'
    share.write_text(args.origin + '/\n')
    os.chmod(share, 0o600)
    if args.provision:
        header = ROOT / 'esp-webrtc-solution/solutions/agora_demo/main/stackchan_session_local.h'
        original = header.read_text()
        backup = directory / 'local-session-header.backup'
        if not backup.exists():
            backup.write_text(original)
        text = re.sub(r'^#define STACKCHAN_CONTROL_(?:URL|KEY) .*\n?', '', original, flags=re.M)
        text = re.sub(r'^#define STACKCHAN_BUILD_UNIX_TIME .*\n?', '', text, flags=re.M)
        text += '\n#define STACKCHAN_CONTROL_URL ' + json.dumps(args.origin) + '\n'
        text += '#define STACKCHAN_CONTROL_KEY ' + json.dumps(bindings['DEVICE_KEY']) + '\n'
        text += '#define STACKCHAN_BUILD_UNIX_TIME ' + str(int(time.time())) + '\n'
        header.write_text(text)
        os.chmod(header, 0o600)
    print('Cloud bindings ready; secret values suppressed; provisioned=' + str(args.provision))


if __name__ == '__main__':
    main()
