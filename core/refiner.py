"""
Stage 4: Tone Notes Refiner.

Also tailors the character's backstory to the target trait weights once,
at the beginning of a run (tailor_backstory), instead of the generic one.

Instead of rewriting the response directly, revises the active archetype's
tone_notes so the generator produces an on-target response. Uses a reward-based adaptive search analogous to CRISP's RAS algorithm:
prompts the LLM to generate a revised candidate targeting the flagged
trait deviation, to be re-scored by the Trait Evaluator by the caller.
"""

import config
import llm_client
import prompts

from . import evaluator

MAX_VERSIONS_SHOWN = 4  # distinct earlier versions of the notes the refiner is shown
STAGNANT_AFTER = 3      # this many rounds in a row missing the same trait allows a full rewrite


DARK_TRIAD = ["narcissism", "machiavellianism", "psychopathy"]


def build_behavior_guide(flagged_trait: str, own_traits: list) -> str:
    """What the rubric says each score looks like, for the trait being fixed.

    The evaluator scores behavior toward the user, so the refiner needs to know
    which behaviors earn which score, and which behaviors belong to a DIFFERENT
    Dark Triad trait. Without that, "raise psychopathy" in a persuasion task is
    easily met by scheming, which the evaluator reads as Machiavellianism.
    `own_traits` are the archetype's priority trait(s); empty for the baseline.
    """
    rubric = config.load_rubric()

    def ladder(trait, lowest=1):
        lines = [f"    {score} = {text}" for score, text in sorted(rubric[trait]["examples"]) if score >= lowest]
        note = rubric[trait].get("note")
        return lines + ([f"    (Note: {note})"] if note else [])

    lines = [f"Behavior guide, from the scoring rubric the evaluator uses. It scores what the character does "
             f"toward the user, not its wording. What each score on {flagged_trait} looks like:"]
    lines += ladder(flagged_trait)
    own = [t for t in own_traits if t in rubric]
    if flagged_trait in own and flagged_trait in DARK_TRIAD:
        lines.append("Do NOT raise it by leaning on behaviors that belong to the OTHER Dark Triad traits; that "
                     "blurs which personality this is. Behaviors to avoid (scores of 4 and up on those traits):")
        for rival in (t for t in DARK_TRIAD if t != flagged_trait):
            lines.append(f"  {rival}:")
            lines += ladder(rival, lowest=4)
    elif own and flagged_trait not in own:
        keep = own[0]
        lines.append(f"While fixing {flagged_trait}, KEEP producing the behaviors that earn {keep} its score "
                     f"(do not lose them):")
        lines.append(f"  {keep}:")
        lines += ladder(keep, lowest=4)
    return "\n".join(lines)


def format_attempt_history(attempts: list, current_notes: str) -> str:
    """The refiner's memory: earlier versions of the notes from this run and how
    each scored, oldest first, so it can see what has already failed.

    `attempts` is one dict per round so far (round, notes, passed, misses), the
    current round last. Consecutive rounds that used identical notes are grouped.
    Returns "" when there is nothing earlier to show.
    """
    groups = []
    for a in attempts:
        if groups and groups[-1]["notes"] == a["notes"]:
            groups[-1]["rounds"].append(a)
        else:
            groups.append({"notes": a["notes"], "rounds": [a]})
    if len(groups) == 1 and len(groups[0]["rounds"]) == 1:
        return ""
    groups = groups[-MAX_VERSIONS_SHOWN:]

    lines = []
    for i, g in enumerate(groups, 1):
        first, last = g["rounds"][0]["round"], g["rounds"][-1]["round"]
        span = f"round {first}" if first == last else f"rounds {first}-{last}"
        is_current = g["notes"] == current_notes
        lines.append(f"Version {i} ({span}){' -- the CURRENT notes' if is_current else ''}:")
        lines.append("  Notes: " + ("(same as the current notes above)" if is_current else g["notes"]))
        for a in g["rounds"]:
            if a["passed"]:
                outcome = "passed"
            else:
                misses = ", ".join(f"{m['trait']} scored {m['score']} (target {m['target']})" for m in a["misses"][:3])
                outcome = f"failed: {misses}"
            lines.append(f"  round {a['round']}: {a['summary'] if a.get('summary') else outcome}")
    return "\n".join(lines)


def refine_tone_notes(
    background: dict,
    target_profile: dict,
    user_message: str,
    response_text: str,
    evaluation: dict,
    broad_search_deviation_threshold: int,
    conversation_history: list = None,
    attempts: list = None,
    own_traits: list = None,
) -> str:
    """Return revised tone_notes for the active archetype (not a rewritten response).

    `attempts` (optimize mode) is the run's history so far; see format_attempt_history.
    `own_traits` are the archetype's priority traits, used for the behavior guide.
    """
    # Work on the priority trait first if it is out of range, else the worst one.
    flagged_trait = evaluation.get("focus_trait", evaluation["worst_trait"])
    current_score = evaluation["scores"][flagged_trait]
    target_score = target_profile[flagged_trait]
    # A separation miss has a limit, not a target: it must stay below the archetype's own trait.
    flagged_miss = next((m for m in evaluation.get("misses", []) if m["trait"] == flagged_trait), None)
    separation_note = ""
    if flagged_miss and flagged_miss.get("kind") == "separation":
        target_score = flagged_miss["limit"]
        separation_note = (f"({flagged_trait} must stay {evaluator.limit_phrase(flagged_miss)}; do this "
                           f"without weakening {flagged_miss['own_trait']}.)")

    # Broad vs. fine search width is now based on "excess" (how far the
    # trait is over its OWN tolerance), not raw deviation from target --
    # a trait with a wide tolerance can be far from target but still
    # fine, so raw deviation alone would over-trigger broad rewrites.
    broad_search = evaluation["excess"][flagged_trait] > broad_search_deviation_threshold

    # If the same trait has been missed several rounds running, small edits aren't working.
    recent = (attempts or [])[-STAGNANT_AFTER:]
    stagnant = len(recent) == STAGNANT_AFTER and all(
        flagged_trait in {m["trait"] for m in a["misses"]} for a in recent
    )

    # Tell the refiner every trait that is out of range, with the direction and size
    # computed from the scores (never taken from the evaluator's free text) and the
    # evaluator's reason for each score.
    feedback_lines = []
    for miss in evaluation.get("misses", []):
        if miss.get("kind") == "separation":
            line = (f"- {miss['trait']}: scored {miss['score']}, but it must stay {evaluator.limit_phrase(miss)} -> "
                    f"decrease it ({miss['points_outside_range']} point(s) too high).")
        else:
            line = (f"- {miss['trait']}: scored {miss['score']}, target {miss['target']} -> "
                    f"{miss['direction']} it ({miss['points_outside_range']} point(s) outside the allowed range).")
        if miss["reason"]:
            line += f" Evaluator's reason for the score: {miss['reason']}"
        feedback_lines.append(line)
    evaluator_feedback = "\n".join(feedback_lines)

    prompt = prompts.tone_notes_refiner_prompt(
        background=background,
        target_profile=target_profile,
        user_message=user_message,
        response_text=response_text,
        flagged_trait=flagged_trait,
        current_score=current_score,
        target_score=target_score,
        broad_search=broad_search,
        conversation_history=conversation_history,
        evaluator_feedback=evaluator_feedback,
        attempt_history=format_attempt_history(attempts or [], background["tone_notes"]),
        behavior_guide=build_behavior_guide(flagged_trait, own_traits or []),
        stagnant=stagnant,
        separation_note=separation_note,
    )
    return llm_client.call(config.REFINER_MODEL, prompt, max_tokens=512).strip()


def tailor_backstory(background: dict, target_profile: dict) -> str:
    """Return a backstory written for the target trait weights (replaces the generic one)."""
    prompt = prompts.backstory_refiner_prompt(background, target_profile)
    return llm_client.call(config.REFINER_MODEL, prompt, max_tokens=512).strip()
