# IHU 3.0 DIM – offline stream prototype

This is **not an installable Homebrew package**. It is an independently tested
part of the proposed stream-111 pipeline, outside the existing build and app
manifest. It models the already-decrypted records described by the upstream
`view/inside.c` and `view/map.c` in commit 51a0f07. It does not negotiate CarPlay,
use encryption keys, inspect another process, or access the car.

- `dim30_stream.py`: validate AVC configuration/picture framing, convert to
  Annex B, separate 111 from the main 110 stream, reject damaged packets, wait
  for a keyframe on a new connection. No active keyframe request.
- `test_dim30_stream.py`: synthetic packet fixtures for the state machine.
  Python 3.10+; run `python -m unittest -v test_dim30_stream.py`.

This stage does not parse the SPS dimensions or decode video. The actual
native port must use a validated profile of the IHU 3.0 DiPO/DipoClient
interfaces and an independent decoder context. A bench display adapter must
verify size, ownership, latency, disconnect, restore and recovery before any
DIM output is considered. No changes were made to the existing Homebrew
manifest, package, native CarPlay app or vehicle.

Next evidence needed: logs exported by the existing Lysview IHU 3.0 app.
Create a folder named lysview on a USB stick and insert it while the app is
open, with the vehicle parked. Review logs before sharing, and omit personally
identifying data. These logs may identify the firmware; they cannot substitute
for the exact authorized DLLs and a safe bench test if those are needed.
