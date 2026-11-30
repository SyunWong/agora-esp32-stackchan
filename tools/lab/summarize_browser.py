"""Summarize numeric browser telemetry; SDK delays are not mouth-to-ear latency."""
import json
import math
from pathlib import Path
import statistics
import sys

path = Path(sys.argv[1])
rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
sessions = []
for row in rows:
    if not sessions or row['elapsed_seconds'] < sessions[-1][-1]['elapsed_seconds']:
        sessions.append([])
    sessions[-1].append(row)

def summarize(samples):
    connected = [r for r in samples if r['connection'] == 'CONNECTED']
    active = [r for r in samples if r['connection'] == 'CONNECTED'
              and not r.get('muted', 1) and not r.get('tone_active', 0)
              and r.get('local_send_bitrate', 0) > 0 and r.get('remote_receive_bitrate', 0) > 0]
    current = longest = 0
    previous = None
    for row in samples:
        valid = row in active
        gap = row['elapsed_seconds'] - previous['elapsed_seconds'] if previous else 0
        if valid and previous in active and 0 < gap <= 8:
            current += gap
        else:
            current = 0
        longest = max(longest, current)
        previous = row
    result = {'rows':len(samples), 'observed_seconds':samples[-1]['elapsed_seconds'] - samples[0]['elapsed_seconds'],
              'connected_rows':sum(r['connection'] == 'CONNECTED' for r in samples),
              'muted_rows':sum(bool(r.get('muted')) for r in samples),
              'active_bidirectional_rows':len(active), 'longest_observed_bidirectional_seconds':longest,
              'delay_note':'SDK network/buffer delays only; no acoustic mouth-to-ear measurement.'}
    for field in ('local_rtt_ms','local_jitter_ms','remote_transport_delay_ms','remote_receive_delay_ms',
                  'local_send_bitrate','remote_receive_bitrate','local_loss_rate','remote_loss_rate',
                  'remote_freeze_seconds','remote_discarded_packets'):
        # Remote reception remains meaningful while the local mic is muted.
        scope = connected if field.startswith('remote_') or field == 'local_rtt_ms' else active
        values = sorted(r[field] for r in scope if field in r)
        if values:
            result[field] = {'samples':len(values), 'scope':'connected' if scope is connected else 'bidirectional',
                             'median':statistics.median(values), 'p95':values[max(0,math.ceil(len(values)*.95)-1)], 'max':max(values)}
    return result

result = {'source':path.name, 'sessions':[summarize(s) for s in sessions]}
path.with_suffix('.summary.json').write_text(json.dumps(result, indent=2)+'\n')
print(json.dumps(result, indent=2))
