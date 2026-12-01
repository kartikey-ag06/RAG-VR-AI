# QSR opening auditor: browser checks (manual, not part of pytest)

1. Start a local server on :8770 with `ADMIN_TOKEN=adm-test-123456789012345678 VR_RAG_NO_DB=1`.
2. `python seed_chain.py` - a chain "Brew & Co" with 5 stores in different states (keys go to /tmp/qkeys.json).
3. Make a textured fake camera video (Chrome's own fake camera is too flat and is refused as blurry):
   `ffmpeg -framerate 5 -i cam%02d.png -pix_fmt yuv420p /tmp/cam.y4m` from a few noisy PNGs.
4. `python phone_walkthrough.py` - store manager on a 390 x 844 phone: 6 stations, a failed chiller with its fix cue,
   a retake, a photo taken offline and synced, Send to HQ.
5. `python hq_screens.py 1280` (and `390`) - board, scorecard, review, standards, stores, brand manual screenshots.
