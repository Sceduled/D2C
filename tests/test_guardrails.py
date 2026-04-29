"""Unit tests for guardrails — content validation + opt-out footer."""

import pytest

from app.guardrails import validate, add_opt_out_footer, UNIVERSAL_FORBIDDEN, OPT_OUT_FOOTER


class TestValidate:
    def test_clean_message_passes(self, brand):
        ok, reason = validate("Here's something useful for you.", brand)
        assert ok is True
        assert reason == ""

    @pytest.mark.parametrize("phrase", UNIVERSAL_FORBIDDEN)
    def test_each_universal_phrase_blocked(self, phrase, brand):
        msg = f"This product offers {phrase} for all customers."
        ok, reason = validate(msg, brand)
        assert ok is False
        assert phrase in reason

    def test_case_insensitive_match(self, brand):
        ok, reason = validate("This is CLINICALLY PROVEN to work.", brand)
        assert ok is False
        assert "clinically proven" in reason

    def test_brand_specific_forbidden(self, brand):
        brand["forbidden_words"] = ["miracle", "magic"]
        ok, reason = validate("Our miracle product is here.", brand)
        assert ok is False
        assert "miracle" in reason

    def test_brand_forbidden_case_insensitive(self, brand):
        brand["forbidden_words"] = ["Discount"]
        ok, reason = validate("Big DISCOUNT today!", brand)
        assert ok is False

    def test_no_brand_forbidden_passes(self, brand):
        brand["forbidden_words"] = []
        ok, _ = validate("Plain message.", brand)
        assert ok is True

    def test_empty_message(self, brand):
        ok, _ = validate("", brand)
        assert ok is True

    def test_unicode_message(self, brand):
        ok, _ = validate("नमस्ते Priya, यह आपके लिए है।", brand)
        assert ok is True

    def test_universal_takes_priority_over_brand(self, brand):
        brand["forbidden_words"] = ["something_else"]
        ok, reason = validate("This will cure baldness fast.", brand)
        assert ok is False
        assert "universal" in reason


class TestAddOptOutFooter:
    def test_step_zero_no_footer(self):
        result = add_opt_out_footer("Hello", 0)
        assert result == "Hello"
        assert "STOP" not in result

    def test_step_one_adds_footer(self):
        result = add_opt_out_footer("Hello", 1)
        assert result.endswith(OPT_OUT_FOOTER)

    @pytest.mark.parametrize("step", [1, 2, 3, 4])
    def test_all_followup_steps_get_footer(self, step):
        result = add_opt_out_footer("X", step)
        assert "STOP" in result.upper()

    def test_does_not_double_add_when_stop_already_present(self):
        msg = "You can reply STOP to stop."
        result = add_opt_out_footer(msg, 2)
        assert result == msg

    def test_uppercase_stop_detected(self):
        msg = "Reply STOP if not interested."
        result = add_opt_out_footer(msg, 1)
        assert result == msg

    def test_substring_stop_in_other_word_blocks_footer(self):
        # "stopwatch".upper() contains "STOP" as substring → guardrail treats as already opt-out aware
        # This documents current (slightly imprecise) behaviour rather than a bug fix
        msg = "I have a stopwatch."
        result = add_opt_out_footer(msg, 1)
        assert OPT_OUT_FOOTER not in result
