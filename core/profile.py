"""
Stage 1: Trait Profile Specification.

Just loads and exposes the target vector T = {t1...t8} from weights.json,
plus tolerance and iteration settings -- separate from the persona
background, per your request to keep weights and background in
separate files.
"""

import config


def get_target_profile() -> dict:
    weights = config.load_weights()
    return weights["target_profile"]


def get_search_settings() -> dict:
    weights = config.load_weights()
    tolerance = weights["tolerance"]
    if not isinstance(tolerance, dict):
        # A single number applies to every trait.
        tolerance = {trait: tolerance for trait in config.TRAIT_DIMENSIONS}
    return {
        "tolerances": tolerance,  # dict: one tolerance per trait
        # Traits where a higher score than the target also passes (only a shortfall fails).
        "at_least": weights.get("at_least", []),
        # The named trait must beat each trait in "over" by "margin" (see evaluate_response).
        "separation": weights.get("separation"),
        # Non-gating: still shapes the generator and is scored and logged, but never
        # fails a round or triggers refinement.
        "non_gating": weights.get("non_gating", []),
        # Traits the refiner works on first, in order, when several are out of range.
        "priority": weights.get("priority", []),
        # Whether climb acceptance should prioritize the first out-of-range trait.
        "climb_priority_first": weights.get("climb_priority_first", False),
        "max_iterations": weights["max_iterations"],
        "broad_search_deviation_threshold": weights["broad_search_deviation_threshold"],
    }


def get_background() -> dict:
    return config.load_background()
