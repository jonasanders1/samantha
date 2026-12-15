import asyncio

from samantha import hidden as H


def test_keys_codes_passwords_cards_become_placeholders():
    out = H.hide("Your verification code is 482913. password: Hunter2!x token ghp_" + "a" * 36 +
                 " card 4111 1111 1111 1111")
    assert "482913" not in out and "Hunter2!x" not in out and "ghp_" not in out and "4111" not in out
    assert out.count("[SECRET_") == 4


def test_ordinary_numbers_stay():
    text = "Meeting at 10:30 in room 4012, call 12345678, order 20261215, card 1234 5678 9012 3456"
    assert H.hide(text) == text  # no code word before them; the card fails the Luhn check


def test_same_value_keeps_its_placeholder_and_is_masked_later():
    first = H.hide("engangskode: 551234")
    assert H.hide("you typed 551234 earlier") == f"you typed {first.split(': ')[1]} earlier"


def test_copied_password_is_hidden_whole():
    assert H.hide_clipboard("x7$Kp2!mQz9vL").startswith("[SECRET_")
    assert H.hide_clipboard("hello world") == "hello world"
    assert H.hide_clipboard("https://example.com/Abc123!x") == "https://example.com/Abc123!x"


def test_codes_are_spoken_other_secrets_named():
    code = H.hide("your code is 908172").split()[-1]
    pw = H.hide("password: Tr0ub4dor&3").split()[-1]
    assert H.for_speech(f"It's {code}. And {pw}.") == "It's 908172. And a hidden password."


def test_typing_a_placeholder_is_refused():
    assert H.refuse_typing('["[SECRET_3]"]') and H.refuse_typing("hello") is None


def test_hook_rewrites_mcp_and_bash_output_only_when_needed():
    hook = lambda name, resp: asyncio.run(H.post_tool_hook({"tool_name": name, "tool_response": resp}, None, None))
    out = hook("mcp__gmail__get_message", [{"type": "text", "text": "Your login code is 123456"}])
    new = out["hookSpecificOutput"]["updatedMCPToolOutput"]
    assert new[0]["type"] == "text" and "123456" not in new[0]["text"]
    bash = hook("Bash", {"stdout": "API_KEY=sk-" + "b" * 30, "stderr": "", "interrupted": False})
    assert "sk-" not in bash["hookSpecificOutput"]["updatedToolOutput"]["stdout"]
    assert hook("mcp__x__y", [{"type": "text", "text": "nothing secret"}]) == {}


def test_off_switch():
    H.ENABLED[0] = False
    try:
        assert H.hide("password: Hunter2!x") == "password: Hunter2!x"
    finally:
        H.ENABLED[0] = True
