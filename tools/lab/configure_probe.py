"""Seed the isolated offline probe config after `idf.py bmgr -b m5stack_cores3`.

Run with the ESP-IDF environment active, then `idf.py -D IDF_TARGET=esp32s3 build`
inside esp-webrtc-solution/solutions/agora_demo. This overwrites only that
experimental sdkconfig, and refuses to overwrite populated Agora credentials.
"""
from pathlib import Path
import re

root = Path(__file__).resolve().parents[2]
app = root / 'esp-webrtc-solution/solutions/agora_demo'
config = app / 'sdkconfig'
if config.exists() and re.search(r'^CONFIG_AGORA_DEMO_(?:APP_ID|APP_CERT|WIFI_PASSWORD)=".+"$',
                                 config.read_text(), re.M):
    raise SystemExit('Populated credentials found; refusing to replace config')
parts = [app / name for name in ('sdkconfig.defaults', 'sdkconfig.defaults.esp32s3',
                                'components/gen_bmgr_codes/board_manager.defaults')]
text = '\n'.join(p.read_text() for p in parts)
if 'CONFIG_ESP_BOARD_M5STACK_CORES3=y' not in text:
    raise SystemExit('Generate the official CoreS3 board profile first')
# Keep the verified current whale bootloader/flash mode; board profile defaults QIO.
text = text.replace('CONFIG_ESPTOOLPY_FLASHMODE_QIO=y',
                    'CONFIG_ESPTOOLPY_FLASHMODE_QIO=n\nCONFIG_ESPTOOLPY_FLASHMODE_DIO=y')
config.write_text(text)
print('Seeded CoreS3 offline probe configuration; build explicitly for esp32s3')
