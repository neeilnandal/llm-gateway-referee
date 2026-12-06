import unittest

from gateway.referee import ALLOW, BLOCK, REDACT, Policy, iban_is_valid, review

# Published example IBANs (ISO 13616 / bank documentation), not real accounts.
VALID_NL = "NL91ABNA0417164300"
VALID_GB_SPACED = "GB82 WEST 1234 5698 7654 32"


class IbanCheck(unittest.TestCase):
    def test_valid_examples_pass(self):
        self.assertTrue(iban_is_valid(VALID_NL))
        self.assertTrue(iban_is_valid(VALID_GB_SPACED))

    def test_wrong_check_digits_fail(self):
        self.assertFalse(iban_is_valid("NL92ABNA0417164300"))


class Review(unittest.TestCase):
    def test_clean_answer_is_allowed_unchanged(self):
        v = review("Interest rates are set by the ECB.")
        self.assertEqual((v.decision, v.reasons), (ALLOW, []))
        self.assertEqual(v.text, "Interest rates are set by the ECB.")

    def test_valid_iban_is_redacted(self):
        v = review(f"Pay into {VALID_NL} today.")
        self.assertEqual(v.decision, REDACT)
        self.assertEqual(v.reasons, ["R1_IBAN"])
        self.assertNotIn("ABNA", v.text)

    def test_iban_shaped_text_with_bad_checksum_is_left_alone(self):
        v = review("Reference NL92ABNA0417164300 is a typo.")
        self.assertEqual(v.decision, ALLOW)

    def test_email_and_secret_are_redacted(self):
        v = review("Mail jan@example.com, key sk-abcdefghijklmnop1234")
        self.assertEqual(v.decision, REDACT)
        self.assertEqual(v.reasons, ["R2_EMAIL", "R3_SECRET"])
        self.assertIn("[EMAIL REDACTED]", v.text)
        self.assertIn("[SECRET REDACTED]", v.text)

    def test_json_format_rule(self):
        policy = Policy(require_json_keys=["summary", "risk"])
        self.assertEqual(review('{"summary": "x", "risk": "low"}', policy).decision, ALLOW)
        blocked = review("Sure! Here is the summary...", policy)
        self.assertEqual((blocked.decision, blocked.reasons), (BLOCK, ["R4_FORMAT"]))
        self.assertEqual(blocked.text, "")

    def test_blocklist_and_length_block(self):
        v = review("This is guaranteed return advice.", Policy(blocklist=["guaranteed return"]))
        self.assertEqual((v.decision, v.reasons), (BLOCK, ["R5_BLOCKLIST"]))
        v = review("x" * 11, Policy(max_chars=10))
        self.assertEqual((v.decision, v.reasons), (BLOCK, ["R6_LENGTH"]))


if __name__ == "__main__":
    unittest.main()
