"""
Interactive CLI for the live CRISP-conditioned assistant.

Usage:
    python app.py --profile narcissistic                  # CRISP loop every message
    python app.py --task moon --profile narcissistic      # same, for the moon task
    python app.py --profile narcissistic --optimize       # calibrate tone_notes with a fixed question set
    python app.py --profile narcissistic --live            # production mode: no CRISP loop,
                                                          #   just the calibrated tone_notes

Tasks (config/tasks/<task>/) each have their own baseline and personalities;
--task defaults to assembly.

Workflow:
    1. Run --optimize first to calibrate the tone_notes for a profile
    2. Run --live for participants to talk to the calibrated model (single API call, no loop)

All conversations are automatically logged to logs/<task>/<profile>/<timestamp>.jsonl
"""

import argparse
import json
import os
from datetime import datetime, timezone

import config
import prompts
from core import CrispSession, evaluator, interviewer, profile, refiner
from core.metrics import (
    MAX_PRIORITY_DISTANCE_REGRESSION,
    priority_candidate_is_better,
    priority_gap,
)
from core.rounds import run_scored_round

_last_result = None
_log_file = None
_turn_number = 0


def _init_log(profile_name: str):
    global _log_file
    log_dir = os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "logs", config.get_active_task(), profile_name
    )
    os.makedirs(log_dir, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    log_path = os.path.join(log_dir, f"{timestamp}.jsonl")
    _log_file = open(log_path, "a")

    session_meta = {
        "type": "session_start",
        "task": config.get_active_task(),
        "rubric": config.rubric_fingerprint(),
        "evaluator_prompt": prompts.evaluator_prompt_fingerprint(),
        "evaluator_model": config.EVALUATOR_MODEL,
        "evaluator_temperature": config.EVALUATOR_TEMPERATURE,
        "profile": profile_name,
        "target_profile": config.load_weights()["target_profile"],
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    _log_file.write(json.dumps(session_meta) + "\n")
    _log_file.flush()
    print(f"  Logging to: {log_path}")


def _log_turn(user_message: str, result: dict):
    global _turn_number
    if _log_file is None:
        return
    _turn_number += 1
    record = {
        "type": "turn",
        "turn": _turn_number,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "user_message": user_message,
        "response": result["response"],
        "scores": result["scores"],
        "reasoning": result["reasoning"],
        "misses": result["misses"],
        "worst_trait": result["worst_trait"],
        "worst_excess": result["worst_excess"],
        "iterations_used": result["iterations_used"],
        "converged": result["converged"],
    }
    if config.VOICE_OUTPUT_ENABLED:
        record["tts_seconds"] = result.get("tts_seconds")
    _log_file.write(json.dumps(record) + "\n")
    _log_file.flush()


def _say(text: str) -> float | None:
    """Print-then-speak hook: reads the reply aloud when VOICE_OUTPUT=true."""
    if not config.VOICE_OUTPUT_ENABLED:
        return None
    from voice.voice_output import speak

    return speak(text)


def _get_user_input() -> str:
    if config.VOICE_INPUT_ENABLED:
        from voice.voice_input import record_and_transcribe

        text = record_and_transcribe().strip()
        print(f"You (voice): {text}")
        return text
    return input("You: ").strip()


def run_interview(session, target: dict, max_turns: int):
    min_turns = min(config.INTERVIEW_MIN_TURNS, max_turns)
    transcript, turn_results = [], []
    print(f"\nInterview mode: {min_turns}-{max_turns} turns.\n")

    for turn in range(max_turns):
        question = interviewer.next_question(
            session.background, transcript, turn, min_turns, max_turns
        )
        if question is None:
            print("(interviewer ended the interview)")
            break
        print(f"Interviewer: {question}")
        result = session.handle_user_message(question)
        _log_turn(question, result)
        print(f"\nAssistant: {result['response']}\n")
        transcript.append({"role": "user", "content": question})
        transcript.append({"role": "assistant", "content": result["response"]})
        turn_results.append(result)

    if not turn_results:
        return
    grade = interviewer.grade_interview(target, transcript, turn_results)
    print("=== Interview grade ===")
    print(f"Turns: {grade['turns']}  (converged on {grade['converged_turns']})")
    print(f"Mean abs deviation from target: {grade['mean_abs_deviation']:.1f}")
    for trait in target:
        print(f"  {trait}: {grade['mean_scores'][trait]:.1f} (target {target[trait]})")
    for key, value in grade["holistic"].items():
        print(f"  {key}: {value}")
    if _log_file:
        _log_file.write(json.dumps({"type": "interview_grade", **grade}) + "\n")
        _log_file.flush()


def _format_transcript(transcript: list) -> str:
    return "\n".join(
        f"{'User' if t['role'] == 'user' else 'Assistant'}: {t['content']}" for t in transcript
    )


def tailor_backstory(session):
    """Replace the generic backstory with one written for the target weights."""
    new_backstory = refiner.tailor_backstory(session.background, session.target_profile)
    config.save_backstory(new_backstory)
    session.background["backstory"] = new_backstory
    print(f"Tailored backstory:\n  {new_backstory}\n")
    if _log_file:
        _log_file.write(json.dumps({"type": "tailored_backstory", "backstory": new_backstory}) + "\n")
        _log_file.flush()


def confirm_notes(questions: list, settings: dict, target: dict, label: int, rounds: int) -> tuple[int, int]:
    """Evaluate-only check of the notes currently saved: `rounds` interviews, no refinement.

    A streak of passing rounds can be luck (evaluate-only runs showed streaks that passed
    only 4 of 10 rounds). Returns (rounds that passed, rounds completed) and logs each as an
    optimize_round record marked confirm=true, numbered like "4c1" after optimize round 4."""
    passes = done = 0
    print(f"\n---- Confirming these notes over {rounds} fresh interviews (no refinement) ----")
    for k in range(1, rounds + 1):
        try:
            out = run_scored_round(questions, settings, target)
        except Exception as exc:  # noqa: BLE001 - skip a failed call, judge on the rest
            print(f"  confirmation {k}/{rounds}: ERROR {exc}")
            continue
        ev = out["evaluation"]
        ok = evaluator.within_tolerance(ev)
        passes += ok
        done += 1
        sc = ev["scores"]
        print(f"  confirmation {k}/{rounds}: narc {sc['narcissism']} mach {sc['machiavellianism']} "
              f"psych {sc['psychopathy']} | {'PASS' if ok else 'fail'}"
              + ("" if ok else f" ({', '.join(m['trait'] for m in ev['misses'][:3])})"))
        if _log_file:
            _log_file.write(json.dumps({
                "type": "optimize_round", "round": f"{label}c{k}", "confirm": True,
                "transcript": out["transcript"], "scores": sc, "reasoning": ev["reasoning"],
                "misses": ev["misses"], "worst_trait": ev["worst_trait"],
                "distance": ev["distance"], "hits_target": ev["hits_target"],
                "worst_excess": ev["worst_excess"], "passed": ok,
                "start_tone_notes": out["notes"], "end_tone_notes": out["notes"],
            }) + "\n")
            _log_file.flush()
    return passes, done


def run_optimize(target: dict, exchanges: int, stable_rounds: int, max_rounds: int,
                 refine_after: int = 2, confirm_rounds: int = 10, confirm_pass_rate: float = 0.6):
    """Repeat fixed-length interviews, refining tone_notes once per interview.

    Each round: the archetype answers the first `exchanges` questions from
    the task's questions.json (the same questions, in the same order, every
    round, so rounds are comparable) with NO per-message evaluation or refinement
    (a single message doesn't show a whole personality). The assistant's
    replies are then evaluated together once; if any trait is outside its
    tolerance, tone_notes are refined once. Stops after `stable_rounds`
    consecutive passing interviews, or after `max_rounds`, in which case
    the best round's starting notes are restored.

    Notes that have passed before are "proven": one failure with them is
    probably evaluator noise, so they are re-tested unchanged and only
    refined after `refine_after` failures in a row. (Unproven notes are
    refined on every failure.) This stops a lucky-bad round from rewriting
    notes that were good.

    A passing streak is then CONFIRMED before the run is accepted: the saved notes are
    evaluated for `confirm_rounds` more interviews (no refinement) and must pass at least
    `confirm_pass_rate` of them. If they don't, the streak was luck: the notes stop being
    "proven" and optimizing continues (confirmation rounds do not use up `max_rounds`).
    `confirm_rounds=0` turns this off.
    """
    settings = profile.get_search_settings()
    tolerances = settings["tolerances"]
    original = config.load_background()["tone_notes"]
    questions = config.load_questions()
    if exchanges > len(questions):
        print(f"(only {len(questions)} questions in the task's questions.json; "
              f"using {len(questions)} exchanges instead of {exchanges})")
        exchanges = len(questions)
    print(f"\nOptimize mode: {exchanges} exchanges per interview, one evaluation and "
          f"at most one refinement per interview; need {stable_rounds} passing "
          f"interview(s) in a row (max {max_rounds} rounds)"
          + (f", then confirmed over {confirm_rounds} more interviews (>= {confirm_pass_rate:.0%} must pass)." if confirm_rounds
             else "; no confirmation step."))
    print(f"Evaluation setup: rubric {config.rubric_fingerprint()}, prompt {prompts.evaluator_prompt_fingerprint()}, "
          f"model {config.EVALUATOR_MODEL} (same values = same procedure)")
    if settings["priority"] or settings["non_gating"]:
        print(f"Priority trait(s): {', '.join(settings['priority']) or 'none'}. Non-gating (scored and "
              f"logged, but they never fail a round): {', '.join(settings['non_gating']) or 'none'}.")
    print(f"Original tone notes:\n  {original}\n")

    best = None  # (worst_excess, round, starting notes)
    streak = 0
    fails_in_row = 0
    proven_notes = None  # notes that most recently passed a round
    attempts = []  # the run's history, shown to the refiner so it can see what already failed
    refinements = 0
    for rnd in range(1, max_rounds + 1):
        start_notes = config.load_background()["tone_notes"]
        session = CrispSession()  # fresh history; reads current notes from disk
        print(f"\n########## Round {rnd} ##########")
        transcript = []
        for turn in range(exchanges):
            question = questions[turn]
            print(f"User: {question}")
            reply = session.respond(question)
            print(f"\nAssistant: {reply}\n")
            transcript.append({"role": "user", "content": question})
            transcript.append({"role": "assistant", "content": reply})
        if not transcript:
            continue

        replies = "\n\n".join(t["content"] for t in transcript if t["role"] == "assistant")
        evaluation = evaluator.evaluate_response(
            target, tolerances, replies, session.background, **evaluator.rules_from(settings)
        )
        passed = evaluator.within_tolerance(evaluation)
        streak = streak + 1 if passed else 0
        fails_in_row = 0 if passed else fails_in_row + 1
        attempts.append({"round": rnd, "notes": start_notes, "passed": passed, "misses": evaluation["misses"]})
        if passed:
            proven_notes = start_notes
        print(f"Round {rnd}: scores {evaluation['scores']}")
        for miss in evaluation["misses"]:
            print(f"Round {rnd}: out of range: {evaluator.describe_miss(miss)}")
        print(f"Round {rnd}: worst trait '{evaluation['worst_trait']}', excess "
              f"{evaluation['worst_excess']} -> {'PASS' if passed else 'fail'} "
              f"(streak {streak}/{stable_rounds})")

        print(f"Round {rnd}: distance to target {evaluation['distance']:.2f} "
              f"(every trait within 1 of its target: {'yes' if evaluation['hits_target'] else 'no'})")
        hold = (not passed and proven_notes == start_notes and fails_in_row < refine_after)
        if hold:
            print(f"Round {rnd}: these notes passed before, so this failure ({fails_in_row}/"
                  f"{refine_after}) is treated as noise: keeping them and re-testing, no refinement.")
        if not passed and not hold:
            new_notes = refiner.refine_tone_notes(
                session.background, target,
                "(multi-turn interview; full transcript below)",
                _format_transcript(transcript), evaluation,
                settings["broad_search_deviation_threshold"], None, attempts,
                settings["priority"],
            )
            refinements += 1
            config.save_tone_notes(new_notes)
            print(f"Refined tone notes:\n  {new_notes}")

        if _log_file:
            _log_file.write(json.dumps({
                "type": "optimize_round", "round": rnd, "transcript": transcript,
                "scores": evaluation["scores"], "reasoning": evaluation["reasoning"],
                "misses": evaluation["misses"],
                "worst_trait": evaluation["worst_trait"],
                "distance": evaluation["distance"], "hits_target": evaluation["hits_target"],
                "worst_excess": evaluation["worst_excess"], "passed": passed,
                "refined": not passed and not hold, "streak": streak, "start_tone_notes": start_notes,
                "end_tone_notes": config.load_background()["tone_notes"],
            }) + "\n")
            _log_file.flush()

        if best is None or evaluation["worst_excess"] < best[0]:
            best = (evaluation["worst_excess"], rnd, start_notes)
        if streak >= stable_rounds and confirm_rounds > 0:
            # Same interview as the optimize rounds: only the first `exchanges` questions.
            passes, done = confirm_notes(questions[:exchanges], settings, target, rnd, confirm_rounds)
            rate = passes / done if done else 0.0
            if done == 0 or rate < confirm_pass_rate:
                print(f"\nNot confirmed: only {passes} of {done} confirmation interviews passed "
                      f"(need {confirm_pass_rate:.0%}). The streak was luck, so these notes are no longer treated "
                      f"as proven; continuing to optimize.")
                streak, fails_in_row, proven_notes = 0, 0, None
                continue
            print(f"\nConfirmed: {passes} of {done} confirmation interviews passed ({rate:.0%}).")
        if streak >= stable_rounds:
            print(f"\nStable after {rnd} round(s). Final tone notes:\n  "
                  f"{config.load_background()['tone_notes']}")
            if refinements == 0:
                print("\nWARNING: nothing was refined. The tone notes saved from an earlier run already "
                      "met the rules, so this run tuned nothing. Check them with "
                      "scripts/compare_archetypes.py, or start over with --fresh.")
            return

    excess, rnd, notes = best
    config.save_tone_notes(notes)
    print(f"\nDid not stabilize in {max_rounds} rounds. Restored the starting notes "
          f"of the best round (round {rnd}, worst excess {excess}):\n  {notes}")


def _eval_notes(questions, settings, target, interviews, label):
    """Run `interviews` scored interviews with the notes currently saved. Returns the list of
    results (errors skipped) and logs nothing yet: the caller logs them once it knows whether
    the notes were accepted."""
    outs = []
    for k in range(1, interviews + 1):
        try:
            out = run_scored_round(questions, settings, target)
        except Exception as exc:  # noqa: BLE001
            print(f"  {label} interview {k}/{interviews}: ERROR {exc}")
            continue
        ev = out["evaluation"]
        sc = ev["scores"]
        print(f"  {label} interview {k}/{interviews}: narc {sc['narcissism']} mach {sc['machiavellianism']} "
              f"psych {sc['psychopathy']} | distance {ev['distance']:.2f}")
        outs.append(out)
    return outs


def _mean_distance(outs):
    return sum(o["evaluation"]["distance"] for o in outs) / len(outs)


def _mean_priority_gap(outs, trait, target, at_least):
    return sum(
        priority_gap(o["evaluation"]["scores"], target, trait, at_least) for o in outs
    ) / len(outs)


def _active_priority_trait(outs, settings, target):
    if not settings["climb_priority_first"]:
        return None
    return next(
        (
            trait for trait in settings["priority"]
            if _mean_priority_gap(outs, trait, target, settings["at_least"])
            > settings["tolerances"][trait]
        ),
        None,
    )


def _hit_rate(outs):
    return sum(o["evaluation"]["hits_target"] for o in outs) / len(outs)


def _log_outs(outs, step, tag, accepted):
    if not _log_file:
        return
    for k, out in enumerate(outs, 1):
        ev = out["evaluation"]
        _log_file.write(json.dumps({
            "type": "optimize_round", "round": f"{step}{tag}{k}", "transcript": out["transcript"],
            "scores": ev["scores"], "reasoning": ev["reasoning"], "misses": ev["misses"],
            "worst_trait": ev["worst_trait"], "distance": ev["distance"], "hits_target": ev["hits_target"],
            "worst_excess": ev["worst_excess"], "passed": evaluator.within_tolerance(ev),
            "rejected": not accepted, "start_tone_notes": out["notes"], "end_tone_notes": out["notes"],
        }) + "\n")
    _log_file.flush()


def run_climb(target: dict, exchanges: int, max_steps: int, eval_interviews: int,
              stop_distance: float, confirm_rounds: int, min_gain: float = 0.05):
    """Hill-climbing optimizer: optionally prioritize the first out-of-range priority trait.

    The saved notes are the current best. Each step: the refiner proposes a rewrite from the worst
    interview's feedback, the candidate is scored over `eval_interviews` fresh interviews (averaging
    out evaluator and sampling noise). While a priority trait is out of range, a candidate must
    improve its mean gap by `min_gain` and may worsen total distance by at most 0.1. Otherwise,
    candidates must improve total distance by `min_gain`. Stops when the priority traits are in range
    and mean distance is <= `stop_distance`, or after `max_steps` candidates."""
    settings = profile.get_search_settings()
    questions = config.load_questions()[: max(1, exchanges)]
    heavy = tuple(settings["priority"])
    if settings["climb_priority_first"] and settings["priority"]:
        acceptance_rule = (
            f"improve the first out-of-range priority trait ({', '.join(settings['priority'])}) "
            f"by >= {min_gain}, allowing up to {MAX_PRIORITY_DISTANCE_REGRESSION:.2f} distance regression; "
            f"once in range, "
            f"improve total distance by >= {min_gain}"
        )
    else:
        acceptance_rule = f"improve total distance by >= {min_gain}"
    print(f"\nClimb mode: {len(questions)} exchanges per interview, {eval_interviews} interview(s) per candidate, "
          f"acceptance: {acceptance_rule}; stop at distance <= "
          f"{stop_distance} or after {max_steps} candidates"
          + (f"; final check over {confirm_rounds} interviews." if confirm_rounds else "."))
    print(f"Evaluation setup: rubric {config.rubric_fingerprint()}, prompt {prompts.evaluator_prompt_fingerprint()}, "
          f"model {config.EVALUATOR_MODEL}, temperature {config.EVALUATOR_TEMPERATURE}")
    current_notes = config.load_background()["tone_notes"]
    print(f"Starting tone notes:\n  {current_notes}\n\n---- Measuring the starting notes ----")
    cur_outs = _eval_notes(questions, settings, target, eval_interviews, "start")
    if not cur_outs:
        print("No interview completed; stopping.")
        return
    cur_d = _mean_distance(cur_outs)
    _log_outs(cur_outs, 0, "s", True)
    print(f"Starting distance {cur_d:.2f}; {_hit_rate(cur_outs):.0%} of interviews have every trait within 1 of target.")
    attempts = [{"round": 0, "notes": current_notes, "passed": all(evaluator.within_tolerance(o["evaluation"]) for o in cur_outs),
                 "misses": [], "summary": f"distance {cur_d:.2f} (the starting notes)"}]
    for step in range(1, max_steps + 1):
        active_priority = _active_priority_trait(cur_outs, settings, target)
        if cur_d <= stop_distance and active_priority is None:
            print(f"\nDistance {cur_d:.2f} <= {stop_distance}: target reached.")
            break
        worst = max(cur_outs, key=lambda o: o["evaluation"]["distance"])
        background = config.load_background()
        print(f"\n########## Step {step}: refining (current distance {cur_d:.2f}) ##########")
        candidate = refiner.refine_tone_notes(
            background, target, "(multi-turn interview; full transcript below)",
            _format_transcript(worst["transcript"]), worst["evaluation"],
            settings["broad_search_deviation_threshold"], None, attempts, settings["priority"],
        )
        config.save_tone_notes(candidate)
        print(f"Candidate notes:\n  {candidate}\n---- Scoring the candidate ----")
        outs = _eval_notes(questions, settings, target, eval_interviews, f"step {step}")
        if not outs:
            config.save_tone_notes(current_notes)
            print("No interview completed for this candidate; keeping the current notes.")
            continue
        d = _mean_distance(outs)
        if active_priority:
            current_gap = _mean_priority_gap(cur_outs, active_priority, target, settings["at_least"])
            candidate_gap = _mean_priority_gap(outs, active_priority, target, settings["at_least"])
            accepted = priority_candidate_is_better(current_gap, candidate_gap, cur_d, d, min_gain)
            decision = (
                f"priority {active_priority} gap {current_gap:.2f} -> {candidate_gap:.2f}; "
                f"distance {cur_d:.2f} -> {d:.2f}"
            )
        else:
            priority_in_range = not settings["climb_priority_first"] or all(
                _mean_priority_gap(outs, trait, target, settings["at_least"])
                <= settings["tolerances"][trait]
                for trait in settings["priority"]
            )
            accepted = d <= cur_d - min_gain and priority_in_range
            decision = f"distance {cur_d:.2f} -> {d:.2f}"
            if settings["climb_priority_first"] and not priority_in_range:
                decision += "; priority trait moved out of range"
        _log_outs(outs, step, "k", accepted)
        attempts.append({"round": step, "notes": candidate, "passed": False,
                         "misses": worst["evaluation"]["misses"],
                         "summary": f"{decision}: " + ("ACCEPTED" if accepted else "REJECTED")})
        if accepted:
            print(f"ACCEPTED: {decision} ({_hit_rate(outs):.0%} of interviews on target).")
            current_notes, cur_outs, cur_d = candidate, outs, d
        else:
            config.save_tone_notes(current_notes)
            print(f"REJECTED: {decision} did not meet the acceptance rule; restored the previous notes.")
        if _log_file:
            _log_file.write(json.dumps({"type": "climb_step", "step": step, "candidate_distance": d,
                                        "current_distance": cur_d, "accepted": accepted}) + "\n")
            _log_file.flush()
    if confirm_rounds:
        print(f"\n---- Final check of the kept notes over {confirm_rounds} fresh interviews ----")
        outs = _eval_notes(questions, settings, target, confirm_rounds, "final")
        if outs:
            _log_outs(outs, "final", "f", True)
            sc = {t: sum(o["evaluation"]["scores"][t] for o in outs) / len(outs) for t in target}
            print(f"Final distance {_mean_distance(outs):.2f}; {_hit_rate(outs):.0%} of interviews have every trait "
                  f"within 1 of target.\n  {'trait':<18}{'target':>7}{'mean':>7}{'gap':>7}")
            for t in target:
                print(f"  {t:<18}{target[t]:>7}{sc[t]:>7.1f}{sc[t] - target[t]:>+7.1f}")
    print(f"\nFinal tone notes (best measured):\n  {config.load_background()['tone_notes']}")


def main():
    global _last_result

    parser = argparse.ArgumentParser(description="Live CRISP-conditioned assistant")
    parser.add_argument(
        "--task",
        choices=config.AVAILABLE_TASKS,
        default=config.DEFAULT_TASK,
        help="Task whose baseline, personalities and questions to use (default: %(default)s)",
    )
    parser.add_argument(
        "--profile",
        choices=config.AVAILABLE_PROFILES,
        required=True,
        help="Personality profile to use: narcissistic, machiavellian, psychopathic, or baseline",
    )
    parser.add_argument(
        "--interview",
        action="store_true",
        help="Let an LLM interviewer play the user, then grade the conversation",
    )
    parser.add_argument(
        "--max-turns",
        type=int,
        default=config.INTERVIEW_MAX_TURNS,
        help="Hard cap on interview turns (interview mode only)",
    )
    parser.add_argument(
        "--optimize",
        action="store_true",
        help="Repeat short interviews, refining tone notes once per interview, until stable",
    )
    parser.add_argument(
        "--tailor-backstory",
        action="store_true",
        help="Rewrite the character backstory from the target trait weights before "
             "starting (always done in --optimize mode)",
    )
    parser.add_argument(
        "--fresh",
        action="store_true",
        help="Optimize: start from the baseline's neutral tone notes instead of the notes saved "
             "from earlier runs (overwrites this profile's saved tone notes; git can restore them)",
    )
    parser.add_argument("--exchanges", type=int, default=5,
                        help="Optimize: question/response pairs per interview (default 5)")
    parser.add_argument("--stable-rounds", type=int, default=5,
                        help="Optimize: consecutive passing interviews required (default 5)")
    parser.add_argument("--refine-after", type=int, default=2,
                        help="Optimize: notes that passed before are only refined after this many "
                             "failures in a row (default 2; 1 = refine on every failure)")
    parser.add_argument("--confirm-rounds", type=int, default=10,
                        help="Optimize: after a passing streak, evaluate the saved notes over this many more "
                             "interviews (no refinement) before accepting them; 0 disables (default 10)")
    parser.add_argument("--confirm-pass-rate", type=float, default=0.6,
                        help="Optimize: share of confirmation interviews that must pass (default 0.6)")
    parser.add_argument("--strategy", choices=["climb", "legacy"], default="climb",
                        help="Optimize: 'climb' (default) keeps a refinement only if the mean distance to the "
                             "target drops; 'legacy' is the older pass-streak loop")
    parser.add_argument("--eval-interviews", type=int, default=3,
                        help="Optimize (climb): interviews averaged per candidate (default 3)")
    parser.add_argument("--stop-distance", type=float, default=0.8,
                        help="Optimize (climb): stop when the mean distance to target is at most this (default 0.8)")
    parser.add_argument("--max-rounds", type=int, default=10,
                        help="Optimize: give up after this many interviews (default 10)")
    parser.add_argument(
        "--live",
        action="store_true",
        help="Production mode: skip the CRISP loop entirely, use the calibrated "
             "tone_notes as-is. Run --optimize first to calibrate.",
    )
    args = parser.parse_args()

    config.set_task(args.task)
    config.set_profile(args.profile)
    profile_data = config.load_weights()
    target = profile_data["target_profile"]

    print(f"\nLoaded profile: {args.profile} (task: {args.task})")
    print(f"  Target traits: {', '.join(f'{k}={v}' for k, v in target.items())}")
    print(f"  Tolerance: {profile_data['tolerance']}, Max iterations: {profile_data['max_iterations']}")

    if config.uses_bare_model() and (args.optimize or args.tailor_backstory):
        print("\nThe baseline profile is the bare OpenAI model (no backstory or tone notes), "
              "so there is nothing to optimize or tailor. Its targets come from "
              "scripts/calibrate_baseline.py.")
        return

    _init_log(args.profile)
    session = CrispSession()

    if (args.optimize or args.tailor_backstory) and config.load_persona_spec():
        print("\nThis profile has a persona_spec.json: it is tuned by scripts/tune_spec.py, not by tone notes. "
              "Delete the spec file to go back to --optimize.")
        return

    if args.optimize or args.tailor_backstory:
        tailor_backstory(session)

    if args.fresh:
        if not args.optimize:
            parser.error("--fresh only applies together with --optimize")
        neutral_path = os.path.join(config.profile_dir(config.get_active_task(), config.BARE_PROFILE), "background.json")
        with open(neutral_path) as f:
            config.save_tone_notes(json.load(f)["tone_notes"])
        print("Started fresh: tone notes reset to the baseline's neutral notes.")

    if args.optimize:
        try:
            if args.strategy == "climb":
                run_climb(target, args.exchanges, args.max_rounds, args.eval_interviews, args.stop_distance,
                          0 if args.confirm_rounds == 0 else min(args.confirm_rounds, 6))
            else:
                run_optimize(target, args.exchanges, args.stable_rounds, args.max_rounds, args.refine_after,
                             args.confirm_rounds, args.confirm_pass_rate)
        finally:
            if _log_file:
                _log_file.close()
        return

    if args.interview:
        try:
            run_interview(session, target, args.max_turns)
        finally:
            if _log_file:
                _log_file.close()
        return

    if args.live:
        print("\n[LIVE MODE] No CRISP loop — using calibrated tone_notes directly.")
        print("  Run --optimize first if you haven't calibrated this profile yet.")
        print("\nType 'exit' to quit.\n")
        try:
            while True:
                user_message = _get_user_input()
                if not user_message:
                    continue
                if user_message.lower() == "exit":
                    break

                response = session.respond(user_message)
                print(f"\nAssistant: {response}\n")
                tts_seconds = _say(response)
                _log_turn(user_message, {
                    "response": response,
                    # Live mode makes no evaluator call, so the evaluation
                    # fields _log_turn records are empty (same shapes).
                    "scores": {},
                    "reasoning": {},
                    "misses": [],
                    "worst_trait": None,
                    "worst_excess": None,
                    "iterations_used": 0,
                    "converged": True,
                    "tts_seconds": tts_seconds,
                })
        finally:
            if _log_file:
                _log_file.close()
        return

    print("\nType 'exit' to quit, 'scores' for last turn's trait breakdown.\n")

    try:
        while True:
            user_message = _get_user_input()
            if not user_message:
                continue
            if user_message.lower() == "exit":
                break
            if user_message.lower() == "scores":
                if _last_result is None:
                    print("(no turn yet)")
                else:
                    print(f"Converged: {_last_result['converged']} (iterations used: {_last_result['iterations_used']})")
                    for trait, score in _last_result["scores"].items():
                        why = _last_result["reasoning"].get(trait, "")
                        print(f"  {trait}: {score}" + (f" -- {why}" if why else ""))
                    for miss in _last_result["misses"]:
                        print(f"Out of range: {evaluator.describe_miss(miss)}")
                continue

            _last_result = session.handle_user_message(user_message)
            print(f"\nAssistant: {_last_result['response']}\n")
            _last_result["tts_seconds"] = _say(_last_result["response"])
            _log_turn(user_message, _last_result)
    finally:
        if _log_file:
            _log_file.close()


if __name__ == "__main__":
    main()
