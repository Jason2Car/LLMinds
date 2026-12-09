"""
Distance to the target profile: the measure of the actual goal (hit the target
scores), as opposed to pass/fail against the rules. Pure functions, no API calls.
"""

MAX_PRIORITY_DISTANCE_REGRESSION = 0.5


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


def priority_gap(scores: dict, target: dict, trait: str, at_least=()) -> float:
    """Distance from a priority trait's target, allowing over-target scores for `at_least` traits."""
    if trait in at_least:
        return max(0, target[trait] - scores[trait])
    return abs(scores[trait] - target[trait])


def priority_candidate_is_better(
    current_gap: float,
    candidate_gap: float,
    current_distance: float,
    candidate_distance: float,
    min_gain: float = 0.05,
    max_distance_regression: float = MAX_PRIORITY_DISTANCE_REGRESSION,
) -> bool:
    """Prefer meaningful progress on the priority trait with a small cap on overall regression."""
    return (
        candidate_gap <= current_gap - min_gain
        and candidate_distance <= current_distance + max_distance_regression
    )
