"""The owner's folder: layout 2 (me/, contexts/, people/, rules/...) and the migration from layout 1."""
import subprocess

import yaml

from samantha import profile, routing


def old_home(tmp_path, monkeypatch):
    monkeypatch.setenv("SAMANTHA_HOME", str(tmp_path))
    (tmp_path / "agent").mkdir()
    (tmp_path / "agent" / "memory.md").write_text("- Likes tea\n")
    (tmp_path / "agent" / "routing.md").write_text("# r\n## Chrome profiles\n- acme: alex@acme.example\n")
    (tmp_path / "agent" / "learned.md").write_text("- Use Linear for Globex\n")
    (tmp_path / "config.yaml").write_text("agent: {learn: true}\n")
    (tmp_path / "private-words.txt").write_text("secretword\n")
    (tmp_path / "profile.yaml").write_text(yaml.safe_dump({
        "name": "Alex", "projects": {"acme": {"aliases": ["akme"], "tools": ["github-acme"]}},
        "mail": {"label": "Acme", "project": "acme"}}))
    logs = tmp_path / "logs"
    (logs / "task-reports").mkdir(parents=True)
    (logs / "task-reports" / "a.json").write_text("{}")
    (logs / "eval-x.csv").write_text("x")
    (logs / "guard.csv.before-cleanup-20261213").write_text("x")
    (logs / "guard.csv").write_text("time\n")
    return tmp_path


def test_migration_moves_everything_and_deletes_nothing(tmp_path, monkeypatch):
    h = old_home(tmp_path, monkeypatch)
    profile.ensure()
    assert profile.layout_version() == 2
    assert profile.path("memory").read_text() == "- Likes tea\n"
    assert profile.path("learned").read_text() == "- Use Linear for Globex\n"
    assert profile.path("config").exists() and profile.path("private_words").exists()
    assert (profile.path("task_reports") / "a.json").exists()
    assert yaml.safe_load(profile.path("profile").read_text()) == {"name": "Alex"}
    assert profile.projects()["acme"]["aliases"] == ["akme"]
    assert profile.mail()["label"] == "Acme"
    assert (h / "logs" / "evals" / "eval-x.csv").exists() and (h / "logs" / "old").is_dir()
    assert (h / "logs" / "guard.csv").exists()  # live logs stay put
    kept = next((h / "_migrated").iterdir())
    assert (kept / "agent" / "memory.md").exists() and (kept / "profile.yaml").exists()
    assert not (h / "agent").exists() and not (h / "profile.yaml").exists()
    assert routing.area_emails()["acme"] == "alex@acme.example"
    log = subprocess.run(["git", "-C", str(h), "log", "--oneline"], capture_output=True, text=True).stdout
    assert "layout 2" in log
    tracked = subprocess.run(["git", "-C", str(h), "ls-files"], capture_output=True, text=True).stdout
    assert "me/memory.md" in tracked and "logs/" not in tracked and "_migrated" not in tracked


def test_migration_runs_once_and_keeps_later_edits(tmp_path, monkeypatch):
    old_home(tmp_path, monkeypatch)
    profile.ensure()
    profile.path("memory").write_text("- Likes coffee now\n")
    profile.ensure()
    assert profile.path("memory").read_text() == "- Likes coffee now\n"


def test_contexts_people_and_notes_reach_the_prompt(tmp_path, monkeypatch):
    monkeypatch.setenv("SAMANTHA_HOME", str(tmp_path))
    profile.ensure()  # a fresh install: templates, including the sample contexts
    assert set(profile.projects()) == {"acme", "globex"}  # personal is a context but not a work area
    assert "personal" in profile.contexts()
    assert profile.people() == []  # the template's sample people are never copied in
    profile.path("people").write_text((profile.TEMPLATES / "people" / "people.yaml").read_text())
    (profile.path("memory").parent / "work-style.md").write_text("# How Alex works\n- Small commits\n")
    block = routing.prompt_block()
    assert "<contexts>" in block and "## globex (work)" in block and "tracker: Linear" in block
    assert "Kari Nordmann (also: Kari): colleague; globex; Globex Slack" in block
    assert "Small commits" in block and "Likes" not in block.split("<about_user>")[1]
    assert routing.detect_project("open the akme repo") == "acme"
