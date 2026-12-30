"""Reviewers are told the same approval bar the code enforces."""
import json
import unittest
from pathlib import Path
from unittest.mock import patch

import autotrader

CFG = json.loads((Path(__file__).resolve().parents[1] / "autonomy_config.json").read_text())


def prompts(cfg):
    seen = []
    def capture(cmd, prompt, *args):
        seen.append(prompt)
        return None, None
    with patch.object(autotrader, "_reviewer_attempt", side_effect=capture):
        autotrader.independent_reviews({"proposal": {"proposal_hash": "h"}}, cfg)
    return seen


class DecisionRuleTests(unittest.TestCase):
    def test_both_reviewers_are_told_the_configured_bar(self):
        for bar in (CFG["min_approval_confidence"], 0.61):
            seen = prompts({**CFG, "min_approval_confidence": bar})
            self.assertEqual(len(seen), 2)
            for prompt in seen:
                self.assertIn(f"the approval bar is {bar}. ", prompt)
                self.assertIn("never adjust a score to reach a decision", prompt)

    def test_code_still_enforces_bar_two_approvals_and_fatal_flags(self):
        rubric = "short_1_5"
        weights = autotrader.RUBRIC_WEIGHTS[rubric]
        proposal = {"proposal_hash": "h", "assigned_rubric": rubric}
        def review(score=3, decision="APPROVE", flags=()):
            return {"proposal_hash": "h", "decision": decision, "component_scores": dict.fromkeys(weights, score),
                    "fatal_flags": list(flags), "reason_codes": []}
        verdict = lambda *pair: autotrader.aggregate_proposal_reviews(proposal, list(pair), CFG)["reason"]
        self.assertEqual(verdict(review(), review()), "dual_model_agreement")
        self.assertEqual(verdict(review(), review(score=2)), "low_confidence")
        self.assertEqual(verdict(review(), review(decision="HOLD")), "model_disagreement")
        self.assertEqual(verdict(review(), review(flags=["defect"])), "reviewer_veto")
        self.assertEqual(verdict(review(), None), "reviewer_unavailable")


if __name__ == "__main__":
    unittest.main()
