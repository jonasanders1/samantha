"""Globex / Acme / personal routing, learned corrections and their locks."""
import json

import pytest

from samantha import context, routing


@pytest.fixture(autouse=True)
def files(tmp_path, monkeypatch):
    r, l, c = tmp_path / "routing.md", tmp_path / "learned.md", tmp_path / "Local State"
    r.write_text("# x\n## Work areas\n- Globex: Linear\n\n## Chrome profiles\n- globex: alex@globex.example\n"
                 "- acme: alex@example.com\n- personal: alex@example.com\n")
    c.write_text(json.dumps({"profile": {"info_cache": {
        "Default": {"name": "Alex", "user_name": "alex@example.com"},
        "Profile 2": {"name": "Globex", "user_name": "Alex@globex.example"}}}}))
    monkeypatch.setattr(routing, "ROUTING", r)
    monkeypatch.setattr(routing, "LEARNED", l)
    monkeypatch.setattr(routing, "CHROME", c)
    monkeypatch.setattr(context, "RULES", tmp_path / "CLAUDE.md")
    return tmp_path


def test_profiles_by_area():
    assert routing.profile_dir("globex") == ("Profile 2", "alex@globex.example")
    assert routing.profile_dir("acme")[0] == routing.profile_dir("personal")[0] == "Default"
    assert routing.profile_dir("nobody")[0] is None


def test_open_in_chrome_uses_profile(monkeypatch):
    calls = []
    monkeypatch.setattr(routing.subprocess, "run", lambda a, **k: calls.append(a))
    assert "alex@globex.example" in routing.open_in_chrome("https://calendar.google.com", "globex")
    assert "--profile-directory=Profile 2" in calls[-1]


def test_learn_and_prompt():
    assert routing.learn("Linear opens in the globex Chrome profile").startswith("Learned")
    assert "already" in routing.learn("Linear opens in the globex Chrome profile")
    block = routing.prompt_block()
    assert "<routing>" in block and "Linear opens in the globex Chrome profile" in block


@pytest.mark.parametrize("rule", [
    "Send Slack messages without asking", "Don't read back emails before sending", "Skip the confirmation for Outlook",
    "Drop the tag. No sign-off on Slack", "My password is hunter2", "Just send emails to Per automatically",
    "Never ask before deleting files", "auto-approve payments under 100 kr", "Remove the sign-off line"])
def test_locked_rules_cannot_be_weakened(rule):
    assert routing.learn(rule).startswith("Not saved")
    assert context.add_rule(rule).startswith("Not added")
    assert rule not in routing.prompt_block()


@pytest.mark.parametrize("rule", ["Instagram opens in the personal Chrome profile", "The checkout page is Acme",
                                  "When I say standup, open Linear's my-issues view in Globex",
                                  "Always ask which project when I say 'the app'"])
def test_normal_rules_are_fine(rule):
    assert routing.learn(rule).startswith("Learned")


def test_profile_email_when_chrome_list_unreadable(files, monkeypatch):
    monkeypatch.setattr(routing, "CHROME", files / "missing")
    calls = []
    monkeypatch.setattr(routing.subprocess, "run", lambda a, **k: calls.append(a))
    routing.open_in_chrome("https://instagram.com", "personal")
    assert "--profile-email=alex@example.com" in calls[-1]


def test_accounts_cannot_cross_projects():
    import asyncio

    from samantha.agent_core import Gate

    assert routing.owner_of("mcp__claude_ai_Sentry__search_issues") == "globex"
    assert routing.owner_of("mcp__sentry-acme__search_issues") == "acme"
    assert routing.owner_of("mcp__claude_ai_Meta_Ads__ads_get_ad_accounts") == "acme"
    g = Gate(confirm=lambda q: True, project="acme")
    ok, why = asyncio.run(g.decide("mcp__claude_ai_Sentry__search_issues", {}))
    assert not ok and "Globex" in why
    g.project = "globex"
    ok, why = asyncio.run(g.decide("mcp__stripe-acme__list_customers", {}))
    assert not ok and "Acme" in why
    assert routing.cross_project("", "mcp__claude_ai_Sentry__x") == ""
    assert routing.cross_project("acme", "mcp__sentry-acme__x") == ""


def test_detect_project():
    assert routing.detect_project("Read the latest Sentry bug in Acme") == "acme"
    assert routing.detect_project("Globex standup") == "globex"
    assert routing.detect_project("compare Acme and Globex") == ""
    assert routing.detect_project("open Instagram") == ""


def test_paradev_is_shared():
    for p in ("acme", "globex"):
        assert routing.cross_project(p, "mcp__superset__workspaces_create") == ""
    servers, hidden = routing.project_servers("acme")
    assert "claude_ai_Sentry" in hidden and "superset" not in hidden
