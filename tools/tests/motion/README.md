# Optional calibrated head motion

Run `python3 tools/tests/motion/run.py` from the experiment root. This compiles
the actual `stackchan_motion.c` against deterministic UART/I2C/NVS/task stubs;
it does not access a serial device, motor, network or saved calibration.

Covered boundaries:

- Exact SCSCL packet vector and single-write frame; big-endian words; short,
  wrong-ID, wrong-length, checksum and nonzero-servo-status response rejection.
- Actual 100 Hz tick conversion: a 5 ms request becomes zero ticks, so response
  waits explicitly use at least one tick while the original 100 ms budget allows.
  A scheduler pause after the first byte may be followed by one nonblocking,
  bounded snapshot of the same reply's queued bytes; no READ is retransmitted.
  Later bytes cannot expand that snapshot, and missing status is reported as
  unknown. Invalid frames still disable motion. Elapsed wall time may exceed
  the response budget under preemption; the tests do not claim hard real time.
- NVS read-only calibration access, invalid calibration bounds and no erase API.
- Unsafe external supply, saturated AXP TS and unreadable supply checks refuse
  motor power; existing AW9523 output/direction bits are preserved using its
  existing cached driver. BOOST precedes BUS_OUT. Fault cleanup only lowers
  PY32 VM_EN and never disables the shared global rails.
- UART configuration failure never sends torque frames on an unconfigured port.
- Model/EEPROM position-mode limits/startup posture validation, current-position
  seeding before torque, no EEPROM writes, no new yaw targets.
- Atomic latest-pose tickets invalidate settled immediately; duplicate requests
  are idempotent; OFF is sticky; HOLD stops further slew; OFF during startup and
  preflight prevents torque enable. A cancellation during a position write still
  leaves at least 100 ms before another step (at most 2 raw units per step).
- Feedback load/temperature/stall checks and a 20-second per-pose timeout release
  torque/power and report settled, allowing the voice flow to continue. OFF and
  an expired pose deadline prevent a new target after a delayed feedback read.

The feature remains disabled by default. These tests cannot establish physical
pose direction, noise, power stability, position holding, or coexistence with
full-duplex audio. The enabled candidate still needs bounded physical acceptance
on the calibrated robot before installation is considered accepted. OFF/fault
requires reboot to rearm; no automatic movement retry runs during a call.

Init must run once during serialized startup after display initialization and
before touch/other BoardManager consumers. AW9523's cached driver is not a
transactional multi-writer interface, so only startup configures its shared
external rail. The low-priority core0 worker owns PY32/UART thereafter, using a
4 KiB PSRAM task stack. All UART reads and I2C calls are bounded; UI/interaction
requests only perform atomics. An already-submitted motor frame cannot be
recalled, so a simultaneous cancellation may complete its one small in-flight
step before HOLD/OFF is processed.
