"""Short cues for the receiving display and speech output."""
from .schemas import Verdict


def format_hud(verdict, destination=None):
    destination = " ".join((destination or "").split())
    if verdict == Verdict.PASS:
        tone, title, speech = "GREEN", "PASS", "Pallet accepted."
    elif verdict == Verdict.QUARANTINE:
        tone, title, speech = "RED", "STOP", "Stop. Move pallet to quarantine."
    else:
        return {"tone": "AMBER", "headline": "WIPE OR SPEAK LOT",
                "speech": "Wipe the label or verify the lot and expiry before continuing."}
    headline = f"{title} — {destination.upper()}" if destination else title
    if destination:
        speech += f" Destination {destination}."
    return {"tone": tone, "headline": headline[:28], "speech": " ".join(speech.split()[:18])}
