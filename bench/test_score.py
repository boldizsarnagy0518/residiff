"""Checks the scorer by hand-made cases. Run with: python -m pytest bench"""

from score import matches, score_column, score_commas, wilson

ROUNDING = {"rule": "rounding", "params": {"decimals": 2, "applied_to": "new"}}


def reading(rule, params, **more):
    return {"rule": rule, "params": params, **more}


def explanation(*readings):
    return {"readings": list(readings)}


def test_wilson_matches_published_values():
    # Reference: 95% Wilson interval for 8 of 10 is 0.490 to 0.943.
    low, high = wilson(8, 10)
    assert abs(low - 0.490) < 0.001 and abs(high - 0.943) < 0.001
    assert wilson(0, 0) == (0.0, 1.0)


def test_one_matching_reading_is_correct():
    found = [explanation(reading("rounding", {"decimals": 2, "applied_to": "new"}))]
    assert score_column({"planted": [ROUNDING]}, found) == (["correct"], [])


def test_two_readings_are_ambiguous_even_if_one_is_right():
    found = [explanation(
        reading("truncation", {"kind": "number", "decimals": 2, "applied_to": "new"}),
        reading("rounding", {"decimals": 2, "applied_to": "new"}),
    )]
    assert score_column({"planted": [ROUNDING]}, found) == (["ambiguous"], [])


def test_wrong_number_is_both_missed_and_wrong():
    found = [explanation(reading("rounding", {"decimals": 1, "applied_to": "new"}))]
    assert score_column({"planted": [ROUNDING]}, found) == (["missed"], ["rounding"])


def test_two_causes_need_two_explanations():
    label = {"planted": [
        {"rule": "scaling", "params": {"factor": 1.1}},
        {"rule": "scaling", "params": {"factor": 100}},
    ]}
    one = explanation(reading("scaling", {"factor": 1.1000001}))
    other = explanation(reading("scaling", {"factor": 100}))
    assert score_column(label, [one]) == (["correct", "missed"], [])
    assert score_column(label, [other, one]) == (["correct", "correct"], [])


def test_unknown_value_is_accepted_only_next_to_an_alternative():
    planted = {"rule": "time_shift", "params": {
        "type": "daylight_saving", "standard_seconds": 0, "dst_seconds": 3600}}
    open_reading = reading("time_shift", {
        "type": "daylight_saving", "standard_seconds": None, "dst_seconds": 3600})
    assert matches(open_reading, planted, several_readings=True)
    assert not matches(open_reading, planted, several_readings=False)


def test_composed_old_text_is_the_same_as_decomposed_new_text():
    planted = {"rule": "unicode", "params": {"kind": "nfc", "applied_to": "old"}}
    assert matches(reading("unicode", {"kind": "nfd", "applied_to": "new"}), planted, False)
    assert not matches(reading("unicode", {"kind": "nfc", "applied_to": "new"}), planted, False)
    without_accents = {"rule": "unicode", "params": {"kind": "accents_removed", "applied_to": "old"}}
    found = reading("unicode", {"kind": "accents_removed", "applied_to": "new"})
    assert not matches(found, without_accents, False)


def test_encoding_may_be_in_the_variants():
    planted = {"rule": "wrong_encoding", "params": {"encoding": "iso-8859-1", "applied_to": "new"}}
    found = reading("wrong_encoding", {"encoding": "windows-1252", "applied_to": "new"},
                    variants=["windows-1252", "iso-8859-1"])
    assert matches(found, planted, several_readings=False)


def test_explanation_on_noise_is_wrong():
    found = [explanation(reading("scaling", {"factor": 2}))]
    assert score_column({"planted": []}, found) == ([], ["scaling"])


def comma_label(case: str, old: str, new: str, planted=()) -> dict:
    return {"case": case, "separable": None, "planted": list(planted), "decimal_comma": {"old": old, "new": new}}


def test_a_right_comma_answer_also_needs_the_right_changes():
    label = comma_label("comma_clear", "yes", "no")
    right = {"old": "yes", "new": "no"}
    assert score_commas(label, None, right)["right"]
    # The numbers are the same in both files, so a reported change is an error.
    assert not score_commas(label, {"explanations": []}, right)["right"]
    assert not score_commas(label, None, {"old": "no", "new": "no"})["right"]


def test_a_flipped_sign_must_be_found_in_a_column_with_commas():
    label = comma_label("comma_clear", "yes", "yes", [{"rule": "sign_flip", "params": {}}])
    answer = {"old": "yes", "new": "yes"}
    found = {"explanations": [{"readings": [{"rule": "sign_flip", "params": {}}]}]}
    assert score_commas(label, found, answer)["right"]
    assert not score_commas(label, {"explanations": []}, answer)["right"]


def test_a_yes_for_the_wrong_file_is_wrong():
    label = comma_label("comma_no", "no", "no")
    judged = score_commas(label, None, {"old": "yes", "new": "no"})
    assert judged == {"right": False, "says_yes": True, "yes_is_right": False}
