"""Apply locally entered Wi-Fi credentials to the ignored experiment header."""
import json
import os
from pathlib import Path
import re
import time
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from configure import c_string

os.umask(0o077)
root=Path(__file__).resolve().parents[2]
wifi=json.loads((root/'private/test-wifi.json').read_text())
if not 1<=len(wifi['ssid'].encode())<=32 or not 8<=len(wifi['password'].encode())<=63:
    raise SystemExit('Invalid credential lengths; values not displayed')
p=root/'esp-webrtc-solution/solutions/agora_demo/main/stackchan_session_local.h'
s=p.read_text()
for macro,key in [('STACKCHAN_WIFI_SSID','ssid'),('STACKCHAN_WIFI_PASSWORD','password')]:
    s,count=re.subn(r'^#define '+macro+r' .*$',lambda _: '#define '+macro+' '+c_string(wifi[key]),s,flags=re.M)
    if count!=1:raise SystemExit('Unexpected private header format')
if '#define STACKCHAN_WIFI_OVERRIDE' not in s:s+='\n#define STACKCHAN_WIFI_OVERRIDE 1\n'
s=re.sub(r'^#define STACKCHAN_BUILD_UNIX_TIME .*\n?', '', s, flags=re.M)
s+=f'\n#define STACKCHAN_BUILD_UNIX_TIME {int(time.time())}\n'
p.write_text(s)
print('Applied local test network override; no values displayed; original NVS unchanged')
