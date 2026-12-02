"""Persistent, observational charging ledger. Never sends device commands.

A shared meter cannot provide per-outlet billing. Integrate its measured power
only while exactly one charger reports Charging, at the observed tariff. Values
are estimates; unobserved time and missing prices are explicitly retained.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
import math
from uuid import uuid4

KEYS = ("smartevse_1", "smartevse_2")
MAX_GAP_SECONDS = 120
# A charger that drops off the API for a moment (0.0.20.0): the shared EV meter goes on
# measuring, so a dropout no longer than this, after which every charger is back in the
# charging state it had before it, is metered as if the charger had answered. The
# controller passes its own hand-off hold (the time after which it plans without the
# charger), so the plan and the ledger call the same dropout short.
BRIDGE_MAX_SECONDS = 60.0
# One rule for an incomplete charge (0.0.20.0), shared with the realised windows of
# charge_model (REALISED_MAX_UNOBSERVED_S, UNPRICED_TOLERANCE_KWH; a test keeps them
# equal): more than two minutes not observed, or energy without a price. "Charged …
# partial estimate" and a withheld saving then follow the same fact.
PARTIAL_MAX_UNOBSERVED_S = 120.0
PARTIAL_UNPRICED_KWH = 1e-6
HISTORY_LIMIT = 100  # Per outlet, including the current session.
_STATUSES = {"charging", "paused", "complete", "finished", "unavailable"}
# The parts of a charge (0.0.14.0): what made the charger charge while the energy was metered.
PART_GUARANTEED = "guaranteed"  # Intelligent charging, up to the car's minimum
PART_EXTRA = "extra"            # Intelligent charging, above the minimum
PART_SCHEDULE = "schedule"      # Charge with schedule
PART_FORCE = "force"            # Force charge (now, timer, by price)
PART_OTHER = "other"            # charging the controller did not ask for
PART_KINDS = (PART_GUARANTEED, PART_EXTRA, PART_SCHEDULE, PART_FORCE, PART_OTHER)
PARTS_LIMIT = 48  # per session; the oldest two of the same kind are joined beyond it
# A part goes on when the next metered interval starts where it ended (pauses split it).
PART_JOIN_SECONDS = 1.0
_CURRENCIES = {"EUR", "USD", "GBP", "SEK", "NOK", "DKK"}


def _valid_number(value, *, nonnegative=False):
    return (type(value) in (int, float) and math.isfinite(value)
            and (not nonnegative or value >= 0))


def is_partial(unobserved_seconds, unpriced_kwh) -> bool:
    """Whether a charge, or a window of one, has gaps too large to stand behind."""
    return (float(unpriced_kwh or 0.0) > PARTIAL_UNPRICED_KWH
            or float(unobserved_seconds or 0.0) > PARTIAL_MAX_UNOBSERVED_S)


def _valid_time(value):
    if not isinstance(value, str):
        return False
    try:
        return datetime.fromisoformat(value).utcoffset() is not None
    except ValueError:
        return False


def _validate_stored(data):
    """Reject damaged history before any observation can mutate or save it.

    Store schema versions alone do not validate nested values. In particular,
    invalid checkpoints must not repeatedly integrate the same interval, and an
    orphaned active ID must not silently replace the user's session history.
    Additive fields remain compatible with version 1.
    """
    valid = (isinstance(data, dict) and data.get("version") == 1
             and isinstance(data.get("records"), list)
             and isinstance(data.get("active"), dict))
    if not valid:
        raise ValueError("Unsupported or invalid charging ledger; do not overwrite")
    records = {}
    for record in data["records"]:
        valid = (isinstance(record, dict)
                 and {"id", "charger", "status", "started_at", "ended_at", "currency", "cost",
                      "energy_kwh", "priced_kwh", "unpriced_kwh", "unobserved_seconds", "issues"} <= record.keys()
                 and isinstance(record.get("id"), str)
                 and bool(record["id"]) and record["id"] not in records
                 and record.get("charger") in KEYS
                 and isinstance(record.get("status"), str) and record["status"] in _STATUSES
                 and _valid_time(record.get("started_at"))
                 and (record.get("ended_at") is None or _valid_time(record["ended_at"]))
                 and (record.get("currency") is None or
                      isinstance(record["currency"], str) and record["currency"] in _CURRENCIES)
                 and _valid_number(record.get("cost"))
                 and all(_valid_number(record.get(k), nonnegative=True) for k in
                         ("energy_kwh", "priced_kwh", "unpriced_kwh", "unobserved_seconds"))
                 and isinstance(record.get("issues"), list)
                 and all(isinstance(issue, str) for issue in record["issues"]))
        if not valid:
            raise ValueError("Invalid charging history record; do not overwrite")
        records[record["id"]] = record
    for key, ident in data["active"].items():
        if (key not in KEYS or not isinstance(ident, str) or ident not in records
                or records[ident]["charger"] != key or records[ident]["status"] == "finished"):
            raise ValueError("Invalid active charging session; do not overwrite")
    bridge = data.get("bridge")
    if bridge is not None:
        valid = (isinstance(bridge, dict)
                 and isinstance(bridge.get("sessions"), list)
                 and all(isinstance(ident, str) and ident in records for ident in bridge["sessions"])
                 and type(bridge.get("exclusive")) is bool
                 and isinstance(bridge.get("intervals"), list)
                 and all(isinstance(item, dict)
                         and _valid_time(item.get("start")) and _valid_time(item.get("end"))
                         and _valid_number(item.get("seconds"), nonnegative=True)
                         and (item.get("power_kw") is None or _valid_number(item["power_kw"], nonnegative=True))
                         and (item.get("price") is None or _valid_number(item["price"]))
                         and (item.get("currency") is None or item["currency"] in _CURRENCIES)
                         and (item.get("kind") is None or isinstance(item["kind"], str))
                         and (item.get("charging") is None or isinstance(item["charging"], list)
                              and all(isinstance(ident, str) and ident in records for ident in item["charging"]))
                         and isinstance(item.get("sessions"), list)
                         and all(isinstance(ident, str) and ident in records for ident in item["sessions"])
                         for item in bridge["intervals"]))
        if not valid:
            raise ValueError("Invalid charger dropout checkpoint; do not overwrite")
    sample = data.get("sample")
    if sample is None:
        return
    valid = (isinstance(sample, dict)
             and {"at", "sessions", "available", "exclusive", "power_kw", "price", "currency", "sources"} <= sample.keys()
             and _valid_time(sample.get("at"))
             and isinstance(sample.get("sessions"), list)
             and all(isinstance(ident, str) and ident in data["active"].values()
                     for ident in sample["sessions"])
             and len(sample["sessions"]) == len(set(sample["sessions"]))
             and isinstance(sample.get("available"), dict)
             and set(sample["available"]) == set(KEYS)
             and all(type(value) is bool for value in sample["available"].values())
             and type(sample.get("exclusive")) is bool
             and (sample.get("power_kw") is None or _valid_number(sample["power_kw"], nonnegative=True))
             and (sample.get("price") is None or _valid_number(sample["price"]))
             and (sample.get("currency") is None or
                  isinstance(sample["currency"], str) and sample["currency"] in _CURRENCIES)
             and isinstance(sample.get("sources"), list) and len(sample["sources"]) == 2
             and all(value is None or isinstance(value, str) for value in sample["sources"]))
    if not valid:
        raise ValueError("Invalid charging checkpoint; do not overwrite")


def finite(value):
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError):
        return None


def power_kw(state):
    """Require a supported meter unit; unknown is never interpreted as zero."""
    if state is None or (value := finite(state.state)) is None or value < 0:
        return None
    factor = {"W": 0.001, "kW": 1}.get(state.attributes.get("unit_of_measurement"))
    return value * factor if factor is not None else None


def price_unit(unit):
    """Return (factor to currency/kWh, ISO currency) for a price unit such as "€/kWh".

    Unsupported or missing units give (None, None); a price in such a unit is
    never interpreted. Price-list sensors carry the unit even while their state
    is ``unknown``, so this is usable without a numeric state.
    """
    unit = str(unit if unit is not None else "").replace(" ", "")
    numerator, _, denominator = unit.partition("/")
    currency = {"€": "EUR", "EUR": "EUR", "USD": "USD", "GBP": "GBP", "£": "GBP", "SEK": "SEK", "NOK": "NOK", "DKK": "DKK"}.get(numerator)
    factor = {"kWh": 1, "MWh": .001, "Wh": 1000}.get(denominator)
    if currency is None or factor is None:
        return None, None
    return factor, currency


def tariff(state):
    """Normalize full Real Electricity Price (including its configured fees)."""
    if state is None or (value := finite(state.state)) is None:
        return None, None
    factor, currency = price_unit(state.attributes.get("unit_of_measurement", ""))
    if currency is None or factor is None:
        return None, None
    return value * factor, currency


class ChargingLedger:
    """One record per plug-in session; pauses and price gates do not split it."""

    def __init__(self, stored=None):
        if stored is not None:
            _validate_stored(stored)
        self.data = deepcopy(stored) if stored is not None else {
            "version": 1, "records": [], "active": {}, "sample": None,
        }
        # Persisted samples are checkpoints, not evidence of activity while HA was off.
        self.restored = self.data.get("sample") is not None

    def _record(self, ident):
        return next((r for r in self.data["records"] if r["id"] == ident), None)

    @staticmethod
    def _issue(record, issue):
        if issue not in record["issues"]:
            record["issues"].append(issue)

    @staticmethod
    def _part(record, kind, start: str, end: str, energy: float, cost: float | None):
        """Add one metered interval to the parts of a session: a time range, what made
        the charger charge in it, its energy and (when priced) its cost. Consecutive
        intervals of one kind are one part; a pause or another kind starts a new one."""
        if energy <= 0:
            return
        kind = kind if kind in PART_KINDS else PART_OTHER
        parts = record.get("parts")
        if not isinstance(parts, list):
            parts = record["parts"] = []
        last = parts[-1] if parts else None
        joined = False
        if isinstance(last, dict) and last.get("kind") == kind:
            try:
                gap = (datetime.fromisoformat(start) - datetime.fromisoformat(last["end"])).total_seconds()
                joined = abs(gap) <= PART_JOIN_SECONDS
            except (KeyError, TypeError, ValueError):
                joined = False
        if joined:
            last["end"] = end
            last["energy_kwh"] = float(last.get("energy_kwh") or 0.0) + energy
            if cost is None or last.get("cost") is None:
                last["cost"] = None
            else:
                last["cost"] = float(last["cost"]) + cost
        else:
            parts.append({"kind": kind, "start": start, "end": end, "energy_kwh": energy, "cost": cost})
        while len(parts) > PARTS_LIMIT:
            # Join the oldest neighbours of one kind (their pause is lost), else the two oldest.
            at = next((i for i in range(len(parts) - 1) if parts[i].get("kind") == parts[i + 1].get("kind")), 0)
            first, second = parts[at], parts.pop(at + 1)
            first["end"] = second.get("end", first.get("end"))
            first["energy_kwh"] = float(first.get("energy_kwh") or 0.0) + float(second.get("energy_kwh") or 0.0)
            first["cost"] = (None if first.get("cost") is None or second.get("cost") is None
                             else float(first["cost"]) + float(second["cost"]))

    def _book(self, records, seconds, start: str, end: str, *, exclusive: bool,
              power: float | None, price: float | None, currency: str | None, kind: str | None):
        """Meter one observed interval to the sessions that charged in it."""
        for record in records:
            if len(records) != 1 or not exclusive:
                record["unobserved_seconds"] += seconds
                self._issue(record, "shared_meter_ambiguous")
            elif power is None:
                record["unobserved_seconds"] += seconds
                self._issue(record, "power_unavailable")
            else:
                energy = power * seconds / 3600
                record["energy_kwh"] += energy
                cost = None
                if price is None or currency is None:
                    record["unpriced_kwh"] += energy
                    if energy: self._issue(record, "price_unavailable")
                elif record["currency"] not in (None, currency):
                    record["unpriced_kwh"] += energy
                    if energy: self._issue(record, "currency_changed")
                else:
                    record["currency"] = currency
                    cost = energy * price
                    record["cost"] += cost
                    record["priced_kwh"] += energy
                self._part(record, kind, start, end, energy, cost)

    def _flush_bridge(self):
        """A held dropout that cannot be metered (too long, a charger came back in another
        state, or Home Assistant restarted): its time is not observed, as before 0.0.20.0."""
        bridge = self.data.pop("bridge", None)
        if not bridge:
            return
        for item in bridge["intervals"]:
            for ident in item["sessions"]:
                if (record := self._record(ident)) is not None:
                    record["unobserved_seconds"] += item["seconds"]
                    self._issue(record, "charger_unavailable")

    def _close_bridge(self):
        """A short dropout after which every charger is back in the state it had before it:
        the sessions that charged before it charged through it, and the meter measured it."""
        bridge = self.data.pop("bridge", None)
        if not bridge:
            return
        records = [r for ident in bridge["sessions"] if (r := self._record(ident))]
        for item in bridge["intervals"]:
            self._book(records, item["seconds"], item["start"], item["end"],
                       exclusive=bridge["exclusive"], power=item["power_kw"],
                       price=item["price"], currency=item["currency"], kind=item.get("kind"))
            for record in records:
                record["bridged_seconds"] = round(float(record.get("bridged_seconds") or 0.0) + item["seconds"], 3)

    def observe(self, now: datetime, statuses: dict, power: float | None,
                price: float | None, currency: str | None, sources: list[str],
                kind: str | None = None, bridge_seconds: float = BRIDGE_MAX_SECONDS):
        """Close the preceding measured interval, then retain the new sample.

        ``kind`` says what made the charger charge in the interval that is closed now
        (one of PART_KINDS); the energy is added to that part of the session.
        ``bridge_seconds`` is the longest charger dropout that is metered once the
        chargers answer again in the state they had before it (see BRIDGE_MAX_SECONDS).
        """
        timestamp = now.isoformat()
        previous = self.data.get("sample")
        gap = self.restored
        if self.restored:
            self._flush_bridge()
        if previous:
            seconds = (now - datetime.fromisoformat(previous["at"])).total_seconds()
            records = [r for ident in previous["sessions"] if (r := self._record(ident))]
            if seconds > 0:
                gap = self.restored or seconds > MAX_GAP_SECONDS or previous.get("sources") != sources
                if gap:
                    self._flush_bridge()
                bridge = self.data.get("bridge")
                if gap:
                    for record in records:
                        record["unobserved_seconds"] += seconds
                        self._issue(record, "restart_or_telemetry_gap")
                elif bridge is not None and not all(previous["available"].values()):
                    # A charger is off the API: held until it answers (see _close_bridge).
                    bridge["intervals"].append({
                        "start": previous["at"], "end": timestamp, "seconds": seconds,
                        "power_kw": previous["power_kw"], "price": previous["price"],
                        "currency": previous["currency"], "kind": kind,
                        "sessions": list(previous["sessions"]),
                        # Seen charging on a charger that answered (status set by that sample).
                        "charging": [r["id"] for r in records if r["status"] == "charging"]})
                elif not all(previous["available"].values()):
                    for record in records:
                        record["unobserved_seconds"] += seconds
                        self._issue(record, "charger_unavailable")
                else:
                    self._book(records, seconds, previous["at"], timestamp,
                               exclusive=previous["exclusive"], power=previous["power_kw"],
                               price=previous["price"], currency=previous["currency"], kind=kind)
                if not records and gap:
                    # Keep uncertainty on any retained paused session too.
                    for ident in self.data["active"].values():
                        if (record := self._record(ident)) is not None and record["status"] != "complete":
                            record["unobserved_seconds"] += seconds
                            self._issue(record, "restart_or_telemetry_gap")
            elif seconds < 0:
                for record in records: self._issue(record, "clock_changed")
                return  # Retain the later checkpoint; never count the same time twice.
        self.restored = False
        charging = []
        for key in KEYS:
            status = statuses[key]
            record = self._record(self.data["active"].get(key))
            if not status["available"]:
                if record:
                    record["status"] = "unavailable"
                    charging.append(record["id"])
                continue
            if not status["connected"]:
                if record:
                    record["ended_at"] = record["ended_at"] or timestamp
                    record["status"] = "finished"
                    self.data["active"].pop(key, None)
                continue
            if status["charging"]:
                if record is None:
                    record = {"id": uuid4().hex, "charger": key, "vehicle": status.get("vehicle"),
                              "started_at": timestamp, "ended_at": None, "status": "charging",
                              "cost": 0.0, "currency": currency, "energy_kwh": 0.0,
                              "priced_kwh": 0.0, "unpriced_kwh": 0.0,
                              "unobserved_seconds": 0.0, "issues": [], "method": "power_integration"}
                    self.data["records"].append(record)
                    self.data["active"][key] = record["id"]
                    if previous is None or gap or not previous.get("available", {}).get(key, False):
                        self._issue(record, "start_not_observed")
                record["status"] = "charging"
                record["ended_at"] = None
                charging.append(record["id"])
            elif record:
                record["status"] = "complete" if status.get("complete") else "paused"
                if status.get("complete") and not record["ended_at"]:
                    record["ended_at"] = timestamp
            if record and status.get("vehicle") not in (None, "unknown"):
                record["vehicle"] = status["vehicle"]
        available = all(s["available"] for s in statuses.values())
        bridge = self.data.get("bridge")
        if bridge is not None:
            held = sum(item["seconds"] for item in bridge["intervals"])
            if held > bridge_seconds:
                self._flush_bridge()
            elif available:
                # Back: the same sessions charge as before the dropout, and no other charged
                # on a charger that answered during it; otherwise it is not metered.
                anchor = set(bridge["sessions"])
                if set(charging) == anchor and all(
                        set(item.get("charging") or ()) <= anchor for item in bridge["intervals"]):
                    self._close_bridge()
                else:
                    self._flush_bridge()
        elif (not available and previous is not None and not gap
              and all(previous["available"].values())):
            # A charger has just dropped off the API: what the meter measures from here is
            # held, with the sessions that were charging, until the charger answers.
            self.data["bridge"] = {"sessions": list(previous["sessions"]),
                                   "exclusive": bool(previous["exclusive"]), "intervals": []}
        self.data["sample"] = {"at": timestamp, "sessions": charging,
            "exclusive": len(charging) == 1 and available,
            "available": {k:s["available"] for k,s in statuses.items()},
            "power_kw": power, "price": price, "currency": currency, "sources": sources}
        keep = {r["id"] for key in KEYS for r in [r for r in self.data["records"] if r["charger"] == key][-HISTORY_LIMIT:]}
        self.data["records"] = [r for r in self.data["records"] if r["id"] in keep]

    def snapshot(self):
        """Detached, compact values for all clients; amounts are never bill claims."""
        result = {"version": 1, "method": "power_integration", "history_limit": HISTORY_LIMIT, "chargers": {}}
        for key in KEYS:
            records = deepcopy([r for r in reversed(self.data["records"]) if r["charger"] == key])
            for r in records:
                for name in ["cost", "energy_kwh", "priced_kwh", "unpriced_kwh"]:
                    r[name] = round(r[name], 6)
                # One rule with the realised windows (is_partial); the issues stay as
                # the reasons. Before 0.0.20.0 any issue at all made a charge partial.
                r["partial"] = is_partial(r["unobserved_seconds"], r["unpriced_kwh"])
                # Sessions recorded before 0.0.14.0 have no parts: an empty list.
                parts = r.get("parts") if isinstance(r.get("parts"), list) else []
                r["parts"] = [
                    {"kind": part.get("kind") if part.get("kind") in PART_KINDS else PART_OTHER,
                     "start": part.get("start"), "end": part.get("end"),
                     "energy_kwh": round(float(part.get("energy_kwh") or 0.0), 4),
                     "cost": None if part.get("cost") is None else round(float(part["cost"]), 4)}
                    for part in parts if isinstance(part, dict) and _valid_time(part.get("start")) and _valid_time(part.get("end"))
                ]
            result["chargers"][key] = {"session": records[0] if records else None, "history": records}
        return result
