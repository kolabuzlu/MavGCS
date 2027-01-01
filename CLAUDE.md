# MavGCS

MavGCS is ground control station software for autonomous UAVs, built on ArduPilot and MAVLink. It controls a real plane in the air, so robustness and reliability come before everything else.

## Core rules

- **Be predictable.** Every part of the software must behave predictably. The plane must never behave unexpectedly because of MavGCS.
- **Do not break what works.** Existing, working behavior must stay the same unless I explicitly ask you to change it.
- **Only fix confirmed bugs.** Before changing anything, prove the problem is real by tracing the code or reproducing it. Do not "fix" code just because it looks unusual.
- **If you are not 100 percent sure, do not change the code.** Report what you found, explain your doubt, and ask first.
- **Keep changes small.** Change only what the task requires. Do not refactor, rename, or clean up unrelated code.
- **Do not guess about ArduPilot or MAVLink.** Check message fields, units, coordinate frames, and command parameters against the official documentation or source code.
- **Call out flight-critical changes.** Before changing anything that affects what is sent to the plane (commands, modes, missions, parameters, RC overrides, or failsafes), explain the effect and wait for my approval. If I explicitly asked for that exact change, explain the effect and continue without waiting.
- **Never hide a failure.** Do not show old telemetry as if it were live. Do not show a command as successful until the plane confirms it. Never silently ignore errors, timeouts, or a lost link.
- **Never test against a real plane.** Use SITL only, unless I say otherwise.
- **Report honestly.** After each change, say what you changed, what you tested, and what you could not test.
- **Keep both platforms working.** MavGCS must work on both Windows and macOS. A fix for one must not change or break the other. Keep platform-specific code separate and clearly marked, and say which platform you tested on.
