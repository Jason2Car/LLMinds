import unittest

from core.metrics import priority_candidate_is_better, priority_gap


class PriorityMetricTests(unittest.TestCase):
    def test_at_least_trait_has_no_gap_above_target(self):
        self.assertEqual(priority_gap({"psychopathy": 7}, {"psychopathy": 6}, "psychopathy",
                                      at_least=["psychopathy"]), 0)
        self.assertEqual(priority_gap({"psychopathy": 3}, {"psychopathy": 6}, "psychopathy",
                                      at_least=["psychopathy"]), 3)

    def test_priority_gain_can_outweigh_small_total_regression(self):
        self.assertTrue(priority_candidate_is_better(2, 1, 0.89, 1.22))

    def test_rejects_large_total_regression(self):
        self.assertFalse(priority_candidate_is_better(2, 1, 0.89, 1.40))

    def test_rejects_candidate_without_priority_gain(self):
        self.assertFalse(priority_candidate_is_better(3, 3, 1.11, 1.00))


if __name__ == "__main__":
    unittest.main()
