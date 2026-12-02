"""
One scored interview with a profile's CURRENT (saved) notes: the fixed questions are
answered in turn and the replies are evaluated together once. Nothing is refined or
saved. Used by evaluate-only runs (scripts/evaluate_profile.py) and by the optimizer's
confirmation step, so both measure exactly the same thing.
"""

from . import evaluator
from .orchestrator import CrispSession


def run_scored_round(questions: list, settings: dict, target: dict) -> dict:
    session = CrispSession()  # fresh history; reads the saved notes and backstory from disk
    transcript = []
    for question in questions:
        reply = session.respond(question)
        transcript.append({"role": "user", "content": question})
        transcript.append({"role": "assistant", "content": reply})
    replies = "\n\n".join(t["content"] for t in transcript if t["role"] == "assistant")
    evaluation = evaluator.evaluate_response(
        target, settings["tolerances"], replies, session.background, **evaluator.rules_from(settings)
    )
    return {"transcript": transcript, "evaluation": evaluation, "notes": session.background["tone_notes"]}
