"""
Stage 3: Trait Evaluator.

Scores the candidate response against T along each of the 8 trait
dimensions. Each trait has its own tolerance (some traits are allowed to
vary more than others), so "how bad" a deviation is depends on how far
it exceeds THAT trait's own tolerance, not raw distance from target.

We call (deviation - tolerance) the "excess": <=0 means the trait is
within its allowed range, >0 means it's over by that many points. The
flagged trait is whichever has the largest excess -- the one most
urgently violating its own allowed variance, not just the one with the
biggest raw gap (a loosely-toleranced trait can be way off but still
fine; a tightly-toleranced trait can be only slightly off but still the
most urgent problem).
"""

import config
import llm_client
import prompts
from config import TRAIT_DIMENSIONS


def rules_from(settings: dict) -> dict:
    """The per-trait rules from a profile's settings, as evaluate_response keyword args."""
    return {
        "at_least": settings["at_least"],
        "non_gating": settings["non_gating"],
        "priority": settings["priority"],
    }


def evaluate_response(
    target_profile: dict, tolerances: dict, response_text: str, background: dict = None,
    at_least=(), non_gating=(), priority=(),
) -> dict:
    """Score a response and compare it with the target.

    The evaluator never sees the target. Each trait has one of these roles:
    - normal: fails when it is too far from its target in either direction;
    - `at_least`: fails only when BELOW target minus tolerance (higher is fine);
    - `non_gating`: still scored and logged (and its target still steers the generator),
      but never fails a round or triggers refinement.
    `misses` lists the out-of-range traits with the direction and size of each
    miss. `focus_trait` is what the refiner should work on first: the first
    out-of-range trait in `priority` order, otherwise the worst one.
    """
    prompt = prompts.evaluator_prompt(response_text, background)
    result = llm_client.call_json(config.EVALUATOR_MODEL, prompt, max_tokens=1500)
    scores = result["scores"]
    # Reasoning is an optional extra: keep going without it.
    reasoning = result.get("reasoning") if isinstance(result.get("reasoning"), dict) else {}

    deviations = {}
    for trait in TRAIT_DIMENSIONS:
        gap = scores[trait] - target_profile[trait]
        deviations[trait] = max(0, -gap) if trait in at_least else abs(gap)
    # A non-gating trait counts as always within range.
    excess = {
        trait: -tolerances[trait] if trait in non_gating else deviations[trait] - tolerances[trait]
        for trait in TRAIT_DIMENSIONS
    }
    worst_trait = max(excess, key=excess.get)

    def rank(trait):  # priority traits first, then the biggest miss first
        return (priority.index(trait) if trait in priority else len(priority), -excess[trait])

    misses = [
        {
            "trait": trait,
            "score": scores[trait],
            "target": target_profile[trait],
            "direction": "increase" if scores[trait] < target_profile[trait] else "decrease",
            "points_outside_range": excess[trait],
            "reason": reasoning.get(trait, ""),
        }
        for trait in sorted((t for t in excess if excess[t] > 0), key=rank)
    ]

    return {
        "scores": scores,
        "reasoning": reasoning,  # trait -> one-sentence evidence for its score
        "misses": misses,        # out-of-range traits, computed here from the scores
        "focus_trait": misses[0]["trait"] if misses else worst_trait,
        "deviations": deviations,
        "excess": excess,
        "worst_trait": worst_trait,
        "worst_excess": excess[worst_trait],
    }


def within_tolerance(evaluation: dict) -> bool:
    return evaluation["worst_excess"] <= 0
