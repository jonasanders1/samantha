"""Speech clean-up: removes hesitations and stutters, never changes meaning (cases from real dictations)."""
from samantha.cleanup import clean


def test_fillers_and_stutters():
    assert clean("Just uh open FaceTime.") == "Just open FaceTime."
    assert clean("Why do I need why do I need an app in the first place?") == "Why do I need an app in the first place?"
    assert clean("What can you actually read from the gar garmin?") == "What can you actually read from the garmin?"
    assert clean("Currently everything is handled in the same mo model.") == "Currently everything is handled in the same model."
    assert clean("The The reset button is broken.") == "The reset button is broken."
    assert clean("Can you, um, check it?") == "Can you check it?"


def test_spelled_letters():
    assert clean("What is my V O two metric?") == "What is my VO2 metric?"
    assert clean("Let's push this work, no P R yet.") == "Let's push this work, no PR yet."


def test_meaning_is_kept():
    for t in ["Mm-hmm.", "Yes.", "No, no, no, no. This is awful.", "I have exported the accounts from twenty twenty four.",
              "Many many people think so.", "Ha ha, very funny.", "Bye bye.", "Okay.", "Is it on online now?",
              "We need to add the English dictionary.", "Can we make it better?"]:
        assert clean(t) == t, t


def test_capitals_and_spaces():
    assert clean("hello there . how are you ?") == "Hello there. How are you?"
    assert clean("") == ""
