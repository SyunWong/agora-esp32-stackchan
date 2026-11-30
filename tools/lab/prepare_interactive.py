"""Prepare a private, single-device LAN control configuration; print no keys."""
import argparse
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import time

os.umask(0o077)
root = Path(__file__).resolve().parents[2]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--address', required=True, help='IPv4 address on the robot LAN')
address = str(ipaddress.IPv4Address(parser.parse_args().address))
if not ipaddress.ip_address(address).is_private:
    raise SystemExit('A private Wi-Fi LAN address is required')
config = {'host': address, 'port': 8767, 'key': secrets.token_hex(32)}
path = root / 'private/ai-control.json'
path.parent.mkdir(mode=0o700, exist_ok=True)
path.write_text(json.dumps(config))
os.chmod(path, 0o600)
header = root / 'esp-webrtc-solution/solutions/agora_demo/main/stackchan_session_local.h'
text = header.read_text()
text = re.sub(r'^#define STACKCHAN_CONTROL_(?:URL|KEY) .*\n?', '', text, flags=re.M)
text = re.sub(r'^#define STACKCHAN_BUILD_UNIX_TIME .*\n?', '', text, flags=re.M)
text += '\n#define STACKCHAN_CONTROL_URL ' + json.dumps(f'http://{address}:8767') + '\n'
text += '#define STACKCHAN_CONTROL_KEY ' + json.dumps(config['key']) + '\n'
text += f'#define STACKCHAN_BUILD_UNIX_TIME {int(time.time())}\n'
header.write_text(text)
os.chmod(header, 0o600)
print('Prepared private LAN control settings; original NVS unchanged')
