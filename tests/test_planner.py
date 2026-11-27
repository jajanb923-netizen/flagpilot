"""Unit tests for the rule-based planner (deterministic, no network, no key).

Run:  python3 -m unittest discover -s tests -v
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from flagpilot.planner import parse_prompt, parse_rule_based, ExperimentSpec


class TestRuleParser(unittest.TestCase):
    def test_demo_prompt(self):
        spec = parse_rule_based(
            "Test two checkout button texts, measure purchases, 50/50")
        self.assertEqual(spec.flag_name, "checkout_button")
        self.assertEqual(spec.control_value, "Buy now")
        self.assertEqual(spec.variant_value, "Get yours today")
        self.assertEqual(spec.metric_event, "purchase")
        self.assertEqual(spec.control_allocation, 50.0)
        self.assertEqual(spec.variant_allocation, 50.0)
        self.assertEqual(spec.experiment_name, "checkout_button-test")
        self.assertTrue(spec.assumptions)  # variant texts were defaulted

    def test_quoted_variants(self):
        spec = parse_rule_based(
            'Test "Join free" vs "Start now" on the signup button, '
            "measure signups, 70/30")
        self.assertEqual(spec.flag_name, "signup_button")
        self.assertEqual(spec.control_value, "Join free")
        self.assertEqual(spec.variant_value, "Start now")
        self.assertEqual(spec.metric_event, "signup")
        self.assertEqual(spec.control_allocation, 70.0)
        self.assertEqual(spec.variant_allocation, 30.0)
        self.assertFalse(any("variant texts" in a for a in spec.assumptions))

    def test_pricing_prompt(self):
        spec = parse_rule_based("Compare pricing page CTAs, measure clicks")
        self.assertEqual(spec.flag_name, "pricing_cta")
        self.assertEqual(spec.metric_event, "click")
        self.assertEqual(spec.control_allocation, 50.0)

    def test_generic_prompt_falls_back_cleanly(self):
        spec = parse_rule_based("Try something new on the homepage")
        # No known noun: the fallback slugifies the noun phrase after "try".
        self.assertEqual(spec.flag_name, "something_new_on_the_homepage")
        self.assertEqual(spec.metric_event, "conversion")
        self.assertTrue(len(spec.assumptions) >= 2)

    def test_split_percent_form(self):
        spec = parse_rule_based("Test headline, measure purchases, 80% control")
        self.assertEqual(spec.control_allocation, 80.0)
        self.assertEqual(spec.variant_allocation, 20.0)

    def test_spec_round_trip(self):
        spec = parse_rule_based(
            "Test two checkout button texts, measure purchases, 50/50")
        restored = ExperimentSpec.from_dict(spec.to_dict())
        self.assertEqual(restored.flag_name, spec.flag_name)
        self.assertEqual(restored.variant_value, spec.variant_value)
        self.assertEqual(restored.hypothesis, spec.hypothesis)
        self.assertEqual(restored.assumptions, spec.assumptions)

    def test_groq_falls_back_without_key(self):
        # No GROQ_API_KEY in this environment: Groq path must degrade to rules.
        os.environ.pop("GROQ_API_KEY", None)
        spec = parse_prompt(
            "Test two checkout button texts, measure purchases, 50/50",
            llm="groq")
        self.assertEqual(spec.flag_name, "checkout_button")
        self.assertTrue(any("Groq failed" in a for a in spec.assumptions))


if __name__ == "__main__":
    unittest.main()
