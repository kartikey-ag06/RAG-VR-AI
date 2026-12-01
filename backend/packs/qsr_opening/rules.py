"""QSR opening standards: what HQ publishes, and the deterministic checks the server runs on every station.

A brand's standards = 2-8 stations walked in order (counter -> promo stand -> espresso bar -> chiller -> prep -> ...).
Each station has ONE check, so the whole walkthrough stays under 5 minutes:
  temperature  the manager enters what the display shows; pass if min_c <= value <= max_c
  day_dot      FIFO day-dot labels: the manager picks the colour on the prep bins; pass if it is TODAY's colour
  confirm      a yes/no against a written requirement ("menu board prices match the current menu")
  campaign     the active campaign's material is on display (HQ switches campaigns without republishing stations)
A failed check shows the station's fix cue at once ("Chiller reads 7 °C, above 4 °C: move dairy, log maintenance").

No AI decides a result: the AI display reading only adds a flag for HQ when it disagrees with what was entered.
"""
import re
from datetime import date, datetime, time, timedelta
from typing import Literal, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, field_validator, model_validator

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
COLOURS = ("blue", "yellow", "red", "brown", "green", "orange", "black", "white", "purple", "pink")
DEFAULT_DOTS = dict(zip(DAYS, ("blue", "yellow", "red", "brown", "green", "orange", "black")))
SLUG = r"^[a-z0-9][a-z0-9_-]{0,39}$"


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Check(Strict):
    kind: Literal["temperature", "day_dot", "confirm", "campaign"]
    requirement: str = Field("", max_length=240)       # confirm: what "yes" means; shown to the manager
    min_c: Optional[FiniteFloat] = Field(None, ge=-40, le=40)
    max_c: Optional[FiniteFloat] = Field(None, ge=-40, le=40)
    read_display: bool = True                           # temperature: let the AI read the display and flag mismatches
    dots: dict[str, str] = Field(default_factory=lambda: dict(DEFAULT_DOTS))

    @model_validator(mode="after")
    def _fields(self):
        if self.kind == "temperature":
            if self.min_c is None or self.max_c is None or self.min_c > self.max_c:
                raise ValueError("a temperature check needs min_c <= max_c")
        if self.kind == "confirm" and not self.requirement:
            raise ValueError("a confirm check needs the requirement the manager confirms")
        if self.kind == "day_dot":
            if set(self.dots) != set(DAYS) or any(c not in COLOURS for c in self.dots.values()):
                raise ValueError(f"day dots need a colour for each of {', '.join(DAYS)} from: {', '.join(COLOURS)}")
        return self


class Station(Strict):
    id: str = Field(pattern=SLUG)
    name: str = Field(min_length=1, max_length=60)
    prompt: str = Field(min_length=1, max_length=200)       # what to photograph
    check: Check
    on_fail: str = Field(min_length=1, max_length=240)      # the fix cue shown (and spoken) when the check fails
    manual_query: str = Field("", max_length=160)           # what to look up in the brand manual for this station


class Campaign(Strict):
    name: str = Field(min_length=1, max_length=80)
    details: str = Field("", max_length=300)                 # "Pumpkin spice poster at the counter, menu insert on table 1"
    ends_on: Optional[date] = None


class Standards(Strict):
    timezone: str = "Asia/Kolkata"
    deadline: str = Field("09:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")   # opening audits due by this local time
    stations: list[Station] = Field(min_length=2, max_length=8)
    campaign: Optional[Campaign] = None

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v):
        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"unknown time zone {v!r} (use an IANA name such as Asia/Kolkata)") from exc
        return v

    @model_validator(mode="after")
    def _unique(self):
        ids = [s.id for s in self.stations]
        if len(set(ids)) != len(ids):
            raise ValueError("station ids must be unique")
        if sum(s.check.kind == "campaign" for s in self.stations) > 1:
            raise ValueError("only one station can check the campaign")
        return self


def template() -> dict:
    """A starting point for a café / QSR brand. HQ edits it before the first publish."""
    return Standards(stations=[
        Station(id="counter", name="Front counter", prompt="Photograph the counter and the menu board.",
                check=Check(kind="confirm", requirement="Counter clean and menu-board prices match today's menu."),
                on_fail="Wipe the counter and fix the menu board before you open the doors.",
                manual_query="front counter opening standard menu board"),
        Station(id="promo", name="Promo stand", prompt="Photograph the promo stand from the queue.",
                check=Check(kind="campaign"),
                on_fail="Put up the current campaign material and remove the old one.",
                manual_query="campaign promotional display rules"),
        Station(id="espresso", name="Espresso bar", prompt="Photograph the grinder and the first shot.",
                check=Check(kind="confirm", requirement="Grinder calibrated: first shot pulled in 25-30 seconds."),
                on_fail="Recalibrate the grinder and pull another test shot.",
                manual_query="espresso calibration shot time"),
        Station(id="chiller", name="Chiller", prompt="Photograph the chiller's temperature display.",
                check=Check(kind="temperature", min_c=1, max_c=4),
                on_fail="Move dairy to the backup chiller and log a maintenance request.",
                manual_query="chiller temperature limits dairy"),
        Station(id="prep", name="Prep station", prompt="Photograph the labels on the prep bins.",
                check=Check(kind="day_dot"),
                on_fail="Discard items without today's day dot and relabel the bins.",
                manual_query="FIFO day dot labels prep"),
        Station(id="handwash", name="Handwash station", prompt="Photograph the handwash sink.",
                check=Check(kind="confirm", requirement="Soap, paper towels and hot water available; sink clear."),
                on_fail="Restock soap and paper towels; clear the sink.",
                manual_query="handwash station hygiene FSSAI"),
    ]).model_dump(mode="json")


# ------------------------------------------------------------------ time
def local_now(tz: str, now: datetime) -> datetime:
    return now.astimezone(ZoneInfo(tz))


def deadline_at(tz: str, day: date, deadline: str) -> datetime:
    h, m = (int(x) for x in deadline.split(":"))
    return datetime.combine(day, time(h, m), ZoneInfo(tz))


def campaign_active(campaign: Optional[dict], day: date) -> bool:
    return bool(campaign) and (not campaign.get("ends_on") or date.fromisoformat(campaign["ends_on"]) >= day)


# ------------------------------------------------------------------ the checks
class Invalid(ValueError):
    """The observation does not fit the station's check (wrong type / range). Nothing is saved."""


def expected_text(station: dict, day: date, campaign: Optional[dict]) -> str:
    c = station["check"]
    if c["kind"] == "temperature":
        return f"Display between {c['min_c']:g} and {c['max_c']:g} °C"
    if c["kind"] == "day_dot":
        return f"Today's day dot is {c['dots'][DAYS[day.weekday()]]}"
    if c["kind"] == "campaign":
        return (f"Current campaign on display: {campaign['name']}" + (f" ({campaign['details']})" if campaign.get("details") else "")
                if campaign_active(campaign, day) else "No campaign running: no expired promo material on display")
    return c["requirement"]


def evaluate(station: dict, observation, day: date) -> bool:
    """True = pass. Raises Invalid for an observation that does not fit the check."""
    c = station["check"]
    if c["kind"] == "temperature":
        if isinstance(observation, bool) or not isinstance(observation, (int, float)) or not -60 <= observation <= 80:
            raise Invalid("Enter the temperature the display shows, in °C")
        return c["min_c"] <= observation <= c["max_c"]
    if c["kind"] == "day_dot":
        if observation not in COLOURS:
            raise Invalid("Choose the colour of the day dots on the bins")
        return observation == c["dots"][DAYS[day.weekday()]]
    if not isinstance(observation, bool):
        raise Invalid("Answer yes or no")
    return observation


NUMBER = re.compile(r"-?\d+(?:[.,]\d+)?")


def parse_display(text: str) -> Optional[float]:
    """The temperature in a vision reply such as '{"temperature_c": 6.5}' or '6.5'. None if there is no clear number."""
    found = NUMBER.findall(str(text or ""))
    return float(found[0].replace(",", ".")) if len(found) == 1 else None


# ------------------------------------------------------------------ the 9:00 board
def latest(attempts: list) -> Optional[dict]:
    return attempts[-1] if attempts else None


def summarise(opening: dict) -> dict:
    """Counts the HQ board and the scorecard use. 'fixed' = failed first, passed on a retake (fixed on the spot)."""
    passed = failed = fixed = 0
    open_items = []
    for station in opening["standards"]["stations"]:
        attempts = opening["observations"].get(station["id"], [])
        last = latest(attempts)
        if not last:
            continue
        if last["result"] == "passed":
            passed += 1
            fixed += any(a["result"] == "failed" for a in attempts)
        else:
            failed += 1
            review = latest(opening["reviews"].get(station["id"], []))
            if not review or review["status"] != "resolved":
                open_items.append(station["id"])
    flags = [f for f in opening.get("flags", [])] + [
        f for attempts in opening["observations"].values() for a in attempts[-1:] for f in a.get("flags", [])]
    return {"stations": len(opening["standards"]["stations"]), "done": len(opening["observations"]),
            "passed": passed, "failed": failed, "fixed": fixed, "open": open_items, "flags": len(flags)}


def count(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def rag(opening: Optional[dict], now_local: datetime, due: datetime) -> tuple[str, str]:
    """Red / amber / green (or waiting) for one store on one day, with the reason in plain words."""
    late = now_local > due
    if opening is None:
        return ("red", "No opening audit by the deadline") if late else ("waiting", "Not started yet")
    if opening["status"] != "submitted":
        return ("red", "Started but not submitted by the deadline") if late else ("amber", "Walkthrough in progress")
    s = summarise(opening)
    if s["open"]:
        return "red", f"{count(len(s['open']), 'failed check')} open"
    reasons = []
    if opening.get("late"):
        reasons.append("submitted late")
    if s["failed"]:
        reasons.append(f"{count(s['failed'], 'failed check')} resolved by HQ")
    if s["fixed"]:
        reasons.append(f"{s['fixed']} fixed on the spot")
    if s["flags"]:
        reasons.append(f"{count(s['flags'], 'flag')} to look at")
    text = ", ".join(reasons)
    return ("amber", text[:1].upper() + text[1:]) if reasons else ("green", "All checks passed")


def iso_day(value: Optional[str], tz: str, now: datetime) -> date:
    if not value:
        return local_now(tz, now).date()
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise Invalid("Use a date like 2026-12-01") from exc


def days_back(day: date, n: int) -> list:
    return [day - timedelta(days=i) for i in range(n)]
