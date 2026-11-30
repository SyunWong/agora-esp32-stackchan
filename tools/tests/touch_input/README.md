# Touch input regression

Run `python3 tools/tests/touch_input/run.py` from the experiment root, or invoke
that script by absolute path from any directory. Requires the nested firmware
checkout, Python 3, and a C11 compiler (`CC` overrides `cc`).

The test compiles the real `stackchan_touch.c` against simulated touch samples.
It checks one-time initialization, held-at-start suppression, one event on
release, release bounce, cooldown, swipes, multiple fingers, long holds, delayed
polling, failed reads and recovery, and the 32-bit millisecond timer wrapping.
Compiler artifacts are temporary. It never touches hardware or cloud services;
physical taps and shared-I2C behavior still require device validation.
