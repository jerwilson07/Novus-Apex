"""Proposed tenure + contribution eligibility, without role mutation.

Production thresholds must be explicitly approved. Never treat missing data
or an unconfigured policy as zero points or grounds for demotion.
"""
from dataclasses import dataclass

RANKS=("squire","duellist","inquisitor","expert","knight","paladin")

@dataclass(frozen=True)
class Gate:
    rank: str
    tenure_days: int
    points: int

def validate_gates(gates):
    gates=tuple(gates)
    if tuple(g.rank for g in gates)!=RANKS:
        raise ValueError("All six tenure ranks required in canonical order")
    previous_days=previous_points=-1
    for g in gates:
        if type(g.tenure_days) is not int or type(g.points) is not int:
            raise ValueError("Integer thresholds required")
        if g.tenure_days<0 or g.points<0 or g.tenure_days<previous_days or g.points<previous_points:
            raise ValueError("Thresholds must be nonnegative and monotonic")
        previous_days,previous_points=g.tenure_days,g.points
    if gates[0].points!=0:
        raise ValueError("Entry rank cannot require contribution points")
    return gates

def evaluate(current_rank, tenure_days, lifetime_points, gates=None, *, verified_active=False):
    """Return a preview only; do not grant, revoke or modify any Discord roles."""
    if (not gates or not verified_active or type(tenure_days) is not int
            or type(lifetime_points) is not int or min(tenure_days,lifetime_points)<0):
        return {"status":"unavailable","eligible_rank":None,"promotion":None,"next":None}
    if current_rank not in RANKS:
        raise ValueError("Unrecognized current tenure rank")
    gates=validate_gates(gates)
    eligible=[g.rank for g in gates if tenure_days>=g.tenure_days and lifetime_points>=g.points]
    target=eligible[-1] if eligible else None
    current=RANKS.index(current_rank)
    next_gate=gates[current+1] if current+1<len(gates) else None
    return {"status":"ready","eligible_rank":target,
            "promotion":target if target and RANKS.index(target)>current else None,
            "next":({"rank":next_gate.rank,
                "days_remaining":max(0,next_gate.tenure_days-tenure_days),
                "points_remaining":max(0,next_gate.points-lifetime_points)}
                if next_gate else None)}
