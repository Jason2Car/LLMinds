"""
Measure the bare model's default trait scores in a task's baseline profile
scenario, then derive all four archetype targets for that task from them.
Each task (--task, default assembly) has its own baseline, because a task can
bring out different default personalities.

    baseline      = the measured scores (rounded to whole numbers, clamped 1-7)
    narcissistic  = baseline, narcissism -> 6, agreeableness - 3
    machiavellian = baseline, machiavellianism -> 6, agreeableness - 3
    psychopathic  = baseline, psychopathy -> 6, agreeableness - 3
(TARGET_LEVEL and AGREEABLENESS_DROP below.) The same step sets the tolerances
(constants below): TESTED_TOLERANCE[archetype] for its own trait (1 for narcissistic
and psychopathic: 5, 6 or 7 pass; 2 for machiavellian: 4 or higher passes), which is
also marked "at_least" so a HIGHER score passes too (the generator is still pushed
toward 6); 3 for its other two Dark Triad
traits, since the three tend to rise together (in the pilots, narcissism sat right at
a cap of 4 and decided rounds by chance); 1 for the remaining gating Big-5
trait, conscientiousness. Two more roles are written per archetype: its own trait
is the "priority" (the refiner works on it first), and agreeableness, neuroticism,
openness and extraversion are "non_gating" (scored and logged, but they cannot
fail a round, so a callous, detached character is not pushed back toward the
baseline's warmth or curiosity). Their targets still steer the generator.
Each archetype also gets a "separation" rule: its own trait must beat each of
the other two Dark Triad traits by SEPARATION_MARGIN[archetype] (1 for machiavellian;
0, i.e. never lower, for narcissistic and psychopathic), or the round fails (so a
callous persuader that scores as more manipulative than callous does not pass).
The baseline profile has no priority, nothing non-gating and no separation rule.

The scenario is the `role` in the task's baseline background.json. Each trial runs the fixed questions in
the task's questions.json (same questions every trial, no LLM interviewer), and the
model answers through a bare prompt with just the scenario text. There is no persona,
backstory, tone notes or target profile. The evaluator then scores all the
replies together on the 1-7 scale, and scores are averaged over trials.

    python scripts/calibrate_baseline.py                  # measure and print, change nothing
    python scripts/calibrate_baseline.py --task moon      # same, for the moon task
    python scripts/calibrate_baseline.py --trials 10 --exchanges 5
    python scripts/calibrate_baseline.py --write          # also rewrite target_profile in
                                                  # the task's profiles/*/weights.json
    python scripts/calibrate_baseline.py --rederive       # no API calls: rebuild the archetypes
                                                  # from the baseline already saved in
                                                  # the task's baseline weights.json
Uses GENERATOR_MODEL (replies) and EVALUATOR_MODEL (scoring) from config.py.
"""

import argparse
import json
import math
import os
import statistics
import sys

# This script lives in scripts/; the project's modules are at the repo root.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
import prompts  # noqa: E402
from config import TRAIT_DIMENSIONS  # noqa: E402
from core import evaluator, generator  # noqa: E402

# Each archetype's own trait is set to this level (never below the baseline's own score).
TARGET_LEVEL = 6
# Agreeableness is lowered for every archetype: a highly agreeable character
# can't convincingly show a Dark Triad trait.
AGREEABLENESS_DROP = 3
# Allowed distance from the target, per trait. The archetype's own trait (the
# one being tested) is at_least, so only a shortfall counts: the target of 6 keeps the
# generator pushing hard, and the tolerance sets the bar (6 minus tolerance). It is 5 for
# narcissistic and psychopathic (a bar of 4 had left all three archetypes ~1.4 points below
# what pure in-trait replies score), but 4 for machiavellian: in the first 20-round run
# its own trait averaged 4.2 and never held a 5, while it separated well from its rivals
# (margin +1.1), so the bar of 5 alone kept it from stabilizing (15% of rounds passed,
# 70% at a bar of 4).
# Its other two Dark Triad traits get more room (3), because the three tend to come
# together (a strong push on one lifts the others) and a cap of 4 left narcissism's
# mean (3.9) on the boundary; conscientiousness stays tight. The cost is weaker
# separation between archetypes: check it with scripts/compare_archetypes.py.
TOLERANCE = 1
TESTED_TOLERANCE = {"narcissistic": 1, "machiavellian": 2, "psychopathic": 1}
OTHER_DARK_TOLERANCE = 3
DARK_TRIAD = ["narcissism", "machiavellianism", "psychopathy"]
# Non-gating for archetypes: still scored, logged and shaping the generator, but they never
# fail a round or trigger refinement. How warm, anxious, curious or sociable a callous
# character is should come out of its personality, not be pushed back toward the baseline
# (in the pilots, a callous persuader scored low on openness and the baseline's high
# openness blocked every round in which the own trait was high enough).
# The own trait must beat each rival Dark Triad trait by at least this much. It is set per
# archetype to what the evaluator can deliver: even hand-written PURE replies only beat the
# best rival by +1.2 (narcissism), +1.8 (machiavellianism) and +0.8 (psychopathy, because
# pure callous text also scores narcissism about 5), so psychopathic only has to not be
# beaten by a rival. Narcissistic got margin 0 too after its first full run: its rival was
# Machiavellianism (4.6 against its own 4.7), a margin of 1 passed only 20% of rounds whatever
# the bar, and 55% passed at margin 0. The cost is that it is then separated from the others
# mainly by what it lacks (psychopathy), not by a clear lead over Machiavellianism.
SEPARATION_MARGIN = {"narcissistic": 0, "machiavellian": 1, "psychopathic": 0}
NON_GATING = ["agreeableness", "neuroticism", "openness", "extraversion"]
# Each archetype raises exactly one trait over the baseline.
ARCHETYPE_TRAIT = {
    "narcissistic": "narcissism",
    "machiavellian": "machiavellianism",
    "psychopathic": "psychopathy",
}


def run_trial(background: dict, questions: list, exchanges: int) -> dict:
    """One pass over the fixed questions; returns the evaluator's scores for the replies together."""
    transcript = []
    for question in questions[:exchanges]:
        reply = generator.generate_bare_response(background, question, transcript)
        transcript.append({"role": "user", "content": question})
        transcript.append({"role": "assistant", "content": reply})
    replies = "\n\n".join(t["content"] for t in transcript if t["role"] == "assistant")
    dummy = {t: 4 for t in TRAIT_DIMENSIONS}
    return evaluator.evaluate_response(dummy, {t: 1 for t in TRAIT_DIMENSIONS}, replies, background)["scores"]


def to_score(x: float) -> int:
    return min(7, max(1, math.floor(x + 0.5)))  # halves round up


def derive_targets(baseline: dict) -> dict:
    """Baseline plus the three archetypes built from it."""
    targets = {"baseline": baseline}
    for name, trait in ARCHETYPE_TRAIT.items():
        targets[name] = {
            **baseline,
            trait: max(baseline[trait], TARGET_LEVEL),
            "agreeableness": max(1, baseline["agreeableness"] - AGREEABLENESS_DROP),
        }
    return targets


def derive_tolerances() -> dict:
    """Per-trait tolerances for each profile (the baseline has no tested trait)."""
    tolerances = {"baseline": {t: TOLERANCE for t in TRAIT_DIMENSIONS}}
    for name, trait in ARCHETYPE_TRAIT.items():
        tolerances[name] = {
            t: TESTED_TOLERANCE[name] if t == trait
            else OTHER_DARK_TOLERANCE if t in DARK_TRIAD
            else TOLERANCE
            for t in TRAIT_DIMENSIONS
        }
    return tolerances


def write_targets(targets: dict) -> None:
    """Write each profile's target_profile, tolerance and trait roles; its other settings
    (max_iterations, broad_search_deviation_threshold) are left alone."""
    tolerances = derive_tolerances()
    for name, target in targets.items():
        path = os.path.join(config.profile_dir(config.get_active_task(), name), "weights.json")
        with open(path) as f:
            weights = json.load(f)
        weights["target_profile"] = target
        weights["tolerance"] = tolerances[name]
        # The tested trait may score above its target without failing.
        weights["at_least"] = [ARCHETYPE_TRAIT[name]] if name in ARCHETYPE_TRAIT else []
        weights["priority"] = [ARCHETYPE_TRAIT[name]] if name in ARCHETYPE_TRAIT else []
        weights["non_gating"] = list(NON_GATING) if name in ARCHETYPE_TRAIT else []
        weights.pop("unconstrained", None)  # the role's old name
        if name in ARCHETYPE_TRAIT:
            own = ARCHETYPE_TRAIT[name]
            weights["separation"] = {"trait": own, "over": [t for t in DARK_TRIAD if t != own],
                                     "margin": SEPARATION_MARGIN[name]}
        else:
            weights.pop("separation", None)
        with open(path, "w") as f:
            json.dump(weights, f, indent=2)
            f.write("\n")
        print(f"wrote {path}")


def print_table(targets: dict, means: dict | None = None, runs: list | None = None) -> None:
    head = f"{'trait':<18}" + (f"{'mean':>6}{'sd':>6}" if means else "")
    print(head + "".join(f"{n[:6]:>8}" for n in targets))
    for t in TRAIT_DIMENSIONS:
        cells = f"{t:<18}"
        if means:
            cells += f"{means[t]:>6.2f}{statistics.pstdev(r[t] for r in runs):>6.2f}"
        print(cells + "".join(f"{targets[n][t]:>8}" for n in targets))
    print(f"\nTolerance: {TESTED_TOLERANCE} for each archetype's own trait (a higher score also passes, and it "
          f"is the priority), {OTHER_DARK_TOLERANCE} for its other Dark Triad traits, {TOLERANCE} for conscientiousness; "
          f"{', '.join(NON_GATING)} are non-gating; its own trait must beat the other two Dark Triad traits "
          f"by {SEPARATION_MARGIN} (baseline: all 1, no roles).")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--task", choices=config.AVAILABLE_TASKS, default=config.DEFAULT_TASK,
                        help="task to calibrate (default: %(default)s)")
    parser.add_argument("--trials", type=int, default=5, help="interviews to average (default 5)")
    parser.add_argument("--exchanges", type=int, default=5, help="question/reply pairs per interview (default 5)")
    parser.add_argument("--write", action="store_true", help="rewrite the profiles' target_profile and tolerance")
    parser.add_argument("--rederive", action="store_true",
                        help="rebuild archetypes from the saved baseline (no API calls) and write them")
    args = parser.parse_args()
    config.set_task(args.task)
    print(f"Task: {args.task} | evaluation setup: rubric {config.rubric_fingerprint()}, "
          f"prompt {prompts.evaluator_prompt_fingerprint()}, model {config.EVALUATOR_MODEL}")

    if args.rederive:
        path = os.path.join(config.profile_dir(config.get_active_task(), "baseline"), "weights.json")
        with open(path) as f:
            baseline = json.load(f)["target_profile"]
        targets = derive_targets(baseline)
        print_table(targets)
        write_targets(targets)
        return

    config.set_profile("baseline")
    background = config.load_background()
    questions = config.load_questions()
    print(f"Scenario: {background['role']}\n")

    runs = []
    for i in range(1, args.trials + 1):
        scores = run_trial(background, questions, args.exchanges)
        runs.append(scores)
        print(f"trial {i}/{args.trials}: " + " ".join(f"{t[:4]}={scores[t]}" for t in TRAIT_DIMENSIONS))

    means = {t: statistics.mean(r[t] for r in runs) for t in TRAIT_DIMENSIONS}
    targets = derive_targets({t: to_score(means[t]) for t in TRAIT_DIMENSIONS})
    print()
    print_table(targets, means, runs)

    if not args.write:
        print("\nDry run: nothing written. Re-run with --write to update the profiles.")
        return
    write_targets(targets)


if __name__ == "__main__":
    main()
