"""Check possible timing agreement without inferring causality or sensor accuracy."""
from dataclasses import dataclass
import json


@dataclass(frozen=True)
class EvidenceTime:
    session: str
    timebase: str
    start_us: int
    end_us: int
    error_us: int | None
    usable: bool = True


def time_link(a: EvidenceTime | None, b: EvidenceTime | None, tolerance_us: int) -> str:
    """Permit a link only if every possible pair of times meets the tolerance."""
    if type(tolerance_us) is not int or tolerance_us < 0:
        raise ValueError("Expected a nonnegative timing tolerance in microseconds.")
    if a is None or b is None:
        return "missing_evidence"
    if a.session != b.session:
        return "session_mismatch"
    if not a.usable or not b.usable:
        return "unusable_evidence"
    if not a.timebase or a.timebase != b.timebase:
        return "timebase_mismatch"
    for event in (a, b):
        if (type(event.start_us) is not int or type(event.end_us) is not int
                or event.start_us > event.end_us):
            raise ValueError("Evidence must have ordered integer microsecond bounds.")
        if event.error_us is not None and (type(event.error_us) is not int or event.error_us < 0):
            raise ValueError("Expected a nonnegative timing error bound or None.")
    if a.error_us is None or b.error_us is None:
        return "unknown_timing_error"
    a_lo, a_hi = a.start_us - a.error_us, a.end_us + a.error_us
    b_lo, b_hi = b.start_us - b.error_us, b.end_us + b.error_us
    max_gap = max(a_hi - b_lo, b_hi - a_lo)
    min_gap = max(0, a_lo - b_hi, b_lo - a_hi)
    if max_gap <= tolerance_us:
        return "within_tolerance"
    if min_gap > tolerance_us:
        return "separated"
    return "timing_ambiguous"


def demo():
    """A synthetic comparison; observations and error bounds are fixtures."""
    anchor = EvidenceTime("demo", "demo_time", 2_000_000, 2_000_000, 30_000)
    cases = {
        "close_and_bounded": EvidenceTime("demo", "demo_time", 2_050_000, 2_150_000, 30_000),
        "same_window_but_separated": EvidenceTime("demo", "demo_time", 3_600_000, 3_700_000, 30_000),
        "nearby_arrival_time_only": EvidenceTime("demo", "demo_time", 2_100_000, 2_100_000, None),
        "stale": EvidenceTime("demo", "demo_time", 2_100_000, 2_100_000, 30_000, usable=False),
        "missing_audio": None,
        "overlapping_error_bounds": EvidenceTime("demo", "demo_time", 2_300_000, 2_350_000, 180_000),
        "wrong_session": EvidenceTime("other", "demo_time", 2_100_000, 2_100_000, 30_000),
    }
    return {
        "synthetic": True, "tolerance_us": 500_000,
        "cases": {
            name: {
                "same_window_rule_links": event is not None and event.session == anchor.session,
                "evidence_check": time_link(anchor, event, 500_000),
            }
            for name, event in cases.items()
        },
    }


if __name__ == "__main__":
    print(json.dumps(demo(), indent=2))
