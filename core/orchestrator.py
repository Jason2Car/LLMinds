"""
Orchestrator: runs the full live CRISP loop for a conversation.

CrispSession holds the target profile, background, search settings, and
conversation history for one ongoing conversation. Call
session.handle_user_message(text) once per turn; it remembers everything
said before within that session, so multi-turn conversations don't lose
context between messages.

Each turn still runs the same per-message loop with no model weight
updates: generate -> evaluate -> (if outside tolerance) refine tone notes ->
regenerate -> re-evaluate -> repeat until within tolerance or max_iterations reached.
"""

import logging

import config

from . import evaluator, generator, profile, refiner

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)


class CrispSession:
    def __init__(self):
        self.target_profile = profile.get_target_profile()
        self.background = profile.get_background()
        self.settings = profile.get_search_settings()
        self.history = []  # list of {"role": "user"/"assistant", "content": str}

    def respond(self, user_message: str) -> str:
        """Generate one reply with NO evaluation or refinement, and record the
        turn in history. Used by optimize mode, which judges a whole
        conversation at once instead of every message."""
        response_text = generator.generate_response(
            self.background, self.target_profile, user_message, self.history
        )
        self.history.append({"role": "user", "content": user_message})
        self.history.append({"role": "assistant", "content": response_text})
        return response_text

    def handle_user_message(self, user_message: str, verbose: bool = True) -> dict:
        """Run the live CRISP loop on one user message, with the full
        conversation so far as context.

        Returns a dict with the final response text, the final trait
        scores/excess, the number of refinement iterations used, and
        whether it converged within tolerance (vs. hit the iteration cap
        and returned its best attempt). Also appends this turn (user
        message + final response) to self.history for future turns.
        """
        tolerances = self.settings["tolerances"]

        response_text = generator.generate_response(
            self.background, self.target_profile, user_message, self.history
        )
        evaluation = evaluator.evaluate_response(
            self.target_profile, tolerances, response_text, self.background,
            **evaluator.rules_from(self.settings),
        )

        best_response, best_evaluation = response_text, evaluation
        converged = evaluator.within_tolerance(evaluation)

        iteration = 0
        # The bare baseline has no tone notes to refine; one evaluation is just a readout.
        while not converged and not config.uses_bare_model() and iteration < self.settings["max_iterations"]:
            if verbose:
                log.info(
                    f"Iteration {iteration}: worst trait '{evaluation['worst_trait']}' "
                    f"exceeds its tolerance by {evaluation['worst_excess']} points -- refining."
                )

            new_tone_notes = refiner.refine_tone_notes(
                self.background,
                self.target_profile,
                user_message,
                response_text,
                evaluation,
                self.settings["broad_search_deviation_threshold"],
                self.history,
                own_traits=self.settings["priority"],
            )
            # Persist to the active archetype's background.json, then
            # regenerate the response under the updated tone notes.
            config.save_tone_notes(new_tone_notes)
            self.background["tone_notes"] = new_tone_notes
            response_text = generator.generate_response(
                self.background, self.target_profile, user_message, self.history
            )
            evaluation = evaluator.evaluate_response(
                self.target_profile, tolerances, response_text, self.background,
                **evaluator.rules_from(self.settings),
            )

            # Keep the best-so-far in case we hit max_iterations without converging.
            if evaluation["worst_excess"] < best_evaluation["worst_excess"]:
                best_response, best_evaluation = response_text, evaluation

            converged = evaluator.within_tolerance(evaluation)
            iteration += 1

        if verbose and not converged:
            log.info(
                f"Reached max_iterations ({self.settings['max_iterations']}) without full "
                f"convergence; returning best attempt (worst excess="
                f"{best_evaluation['worst_excess']})."
            )

        self.history.append({"role": "user", "content": user_message})
        self.history.append({"role": "assistant", "content": best_response})

        return {
            "response": best_response,
            "scores": best_evaluation["scores"],
            "reasoning": best_evaluation["reasoning"],
            "misses": best_evaluation["misses"],
            "excess": best_evaluation["excess"],
            "worst_trait": best_evaluation["worst_trait"],
            "worst_excess": best_evaluation["worst_excess"],
            "iterations_used": iteration,
            "converged": converged,
        }
