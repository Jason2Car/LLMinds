"""
Distance to the target profile: the measure of the actual goal (hit the target
scores), as opposed to pass/fail against the rules. Pure functions, no API calls.
"""


def target_gaps(scores: dict, target: dict) -> dict:
    """Signed gap per trait: positive means the character scored ABOVE its target."""
    return {t: scores[t] - target[t] for t in target}


def target_distance(scores: dict, target: dict, heavy=()) -> float:
    """Weighted mean absolute gap over all traits; traits in `heavy` (the archetype's own
    trait) count double. 0 means the scores equal the target exactly."""
    weights = {t: (2.0 if t in heavy else 1.0) for t in target}
    return sum(weights[t] * abs(scores[t] - target[t]) for t in target) / sum(weights.values())


def hits_target(scores: dict, target: dict, within: float = 1.0) -> bool:
    """True if EVERY trait is within `within` points of its target (the strict goal)."""
    return all(abs(scores[t] - target[t]) <= within for t in target)
