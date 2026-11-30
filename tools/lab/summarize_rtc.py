"""Summarize transport and processing progress; never infer audible success."""
import json
from pathlib import Path
import re
import sys
import statistics

folder=Path(sys.argv[1]); log=(folder/'serial.log').read_text(errors='replace')
rows=[list(map(int,m)) for m in re.findall(
    r'I \((\d+)\) webrtc: Send A:(\d+) \[(\d+):(\d+)\] Recv A:(\d+) \[(\d+):(\d+)\]',log)]
heaps=re.findall(r'Internal heap free=(\d+) minimum=(\d+)',log)
memory=[list(map(int,m)) for m in re.findall(
    r'I \((\d+)\).*Internal heap free=(\d+) minimum=(\d+) largest=(\d+) psram_free=(\d+)',log)]
levels=[list(map(int,m)) for m in re.findall(
    r'DAC_PCM written_blocks=(\d+) rms16=(\d+) peak16=(\d+) samples=(\d+)', log)]
decoded=[list(map(int,m)) for m in re.findall(
    r'DECODED_PCM blocks=(\d+) rms16=(\d+) sampled_peak16=(\d+)', log)]
result={'run':folder.name,'whip_201':'returned HTTP 201' in log,
    'rtc_connected':'WebRTC connected; Opus' in log,
    'watchdog_events':log.count('Task watchdog got triggered'),
    'capture_thread_creation_failed':'Failed to create audio src thread' in log,
    'afe_overflow_warnings':log.count('Ringbuffer of AFE(FEED) is full'),
    'afe_ns_initialization_errors':log.count('Failed to initialize NS model'),
    'afe_output_frame_size_errors':log.count('AUD_AEC_SRC: Why so huge'),
    'uplink_pcm_windows':log.count('UPLINK_PCM blocks='),
    'audio_decoder_errors':max([int(n) for n in re.findall(r'Audio decoder fifo.*err:(\d+)',log)] or [0]),
    'audio_render_errors':log.count('Fail to render audio ret'),
    'audio_conversion_errors':log.count('Conversion failed:'),
    'decoded_pcm_max_rms16':max([v[1] for v in decoded] or [0]),
    'decoded_pcm_max_sampled_peak16':max([v[2] for v in decoded] or [0]),
    'dac_pcm_windows':levels,
    'dac_pcm_max_rms16':max([v[1] for v in levels] or [0]),
    'dac_pcm_max_peak16':max([v[2] for v in levels] or [0]),
    'audio_windows':rows,'audible_success':'requires user listening; not inferred',
    'heap_latest':list(map(int,heaps[-1])) if heaps else None}
if memory:
    # Exclude codec startup allocations before assessing steady-state memory.
    warmup_end = (next((r[0] for r in rows if r[5] > 0), memory[0][0]) + 30000)
    stable = [m for m in memory if m[0] >= warmup_end]
    result['memory_latest'] = dict(zip(('time_ms','internal_free','internal_minimum','internal_largest','psram_free'),memory[-1]))
    if stable:
        result['steady_memory'] = {'window_seconds':(stable[-1][0]-stable[0][0])/1000,
            'internal_free_min':min(m[1] for m in stable),
            'internal_free_change':stable[-1][1]-stable[0][1],
            'internal_largest_min':min(m[3] for m in stable),
            'psram_free_change':stable[-1][4]-stable[0][4]}
for name,index in [('uplink',2),('downlink',5)]:
    rates=[]
    for before,after in zip(rows,rows[1:]):
        elapsed_ms=after[0]-before[0]
        if elapsed_ms>0 and after[index]>0:
            rates.append(after[index]*1000/elapsed_ms)
    if rates:
        result[name+'_active_packet_rate']={'windows':len(rates),'median_packets_per_second':statistics.median(rates),
            'min_packets_per_second':min(rates),'max_packets_per_second':max(rates)}
result['render_queue_max_bytes']=max([int(v) for v in re.findall(r'Audio render fifo size (\d+)',log)] or [0])
# Remote PTS starts at an arbitrary RTP origin. Never subtract the initial zero
# before the browser publishes: that produced huge, meaningless rate ratios.
active_rows=[r for r in rows if r[1] > 0 and r[4] > 0]
if len(active_rows)>1:
    first,last=active_rows[0],active_rows[-1]
    elapsed=last[0]-first[0]
    if elapsed:
        result['measured_window_seconds']=elapsed/1000
        result['uplink_media_time_per_wall_time']=(last[1]-first[1])/elapsed
        result['downlink_media_time_per_wall_time']=(last[4]-first[4])/elapsed
(folder/'rtc-summary.json').write_text(json.dumps(result,indent=2)+'\n')
print(json.dumps({k:v for k,v in result.items() if k not in ('audio_windows','dac_pcm_windows')},indent=2))
