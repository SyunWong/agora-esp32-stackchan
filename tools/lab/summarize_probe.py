"""Summarize recorded probe counters, without treating them as RTC/AEC evidence."""
import json
from pathlib import Path
import re
import sys

folder = Path(sys.argv[1])
log = (folder / 'serial.log').read_text(errors='replace')
pattern = (r'rx=(\d+) tx=(\d+) errors=(\d+)/(\d+) rms=(\d+),(\d+),(\d+) '
           r'clips=(\d+),(\d+),(\d+) elapsed_ms=(\d+) heap=(\d+)')
rows = [list(map(int, m)) for m in re.findall(pattern, log)]
done = re.search(r'DONE rx=(\d+) tx=(\d+) errors=(\d+)/(\d+)', log)
summary = {'offline_only': True, 'aec_enabled': 'AEC=1' in log, 'rtc_tested': False,
           'completed': bool(done), 'reports': len(rows),
           'layout': re.findall(r'Input layout=([^\s]+)', log),
           'completion_counts': list(map(int, done.groups())) if done else None,
           'records': [dict(zip(('rx','tx','rx_errors','tx_errors','rms0','rms1','rms2',
                                'clips0','clips1','clips2','elapsed_ms','min_internal_heap'), r))
                       for r in rows]}
if len(rows) >= 2:
    first, last = rows[0], rows[-1]
    summary['rx_frames_per_second'] = (last[0]-first[0])*320*1000/(last[10]-first[10])
    summary['tx_frames_per_second'] = (last[1]-first[1])*320*1000/(last[10]-first[10])
(folder/'summary.json').write_text(json.dumps(summary, indent=2)+'\n')
print(json.dumps({k:v for k,v in summary.items() if k != 'records'}, indent=2))
