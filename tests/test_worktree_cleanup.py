"""Worktree cleanup: archives only merged + live + clean work, and it's the one delete that doesn't ask."""
from samantha import worktree_cleanup as wc


def test_gate_lets_only_this_delete_through():
    from samantha.agent_core import Gate

    asked = []
    g = Gate(confirm=lambda q: asked.append(q) or False)
    assert g.auto("mcp__samantha__archive_merged_worktree", {"workspace": "w"})
    import asyncio

    ok, _ = asyncio.run(g.decide("mcp__samantha__archive_merged_worktree", {"workspace": "w"}))
    assert ok and not asked


def _setup(monkeypatch, dirty="", head="abc", prs=None, live=(True, "deployed")):
    archived = []
    monkeypatch.setattr(wc, "_paradev", lambda *a, **k: archived.append(a) if a[1] == "archive" else
                        {"worktreePath": "/w", "branch": "b", "name": "Fix"})
    monkeypatch.setattr(wc, "_sh", lambda host, path, *g: {"status": dirty, "rev-parse": head,
                                                            "remote": "https://github.com/acme/app.git"}[g[0]])
    monkeypatch.setattr(wc, "_gh", lambda *a: prs if prs is not None else
                        [{"number": 5, "headRefOid": "abc", "mergeCommit": {"oid": "m"}, "baseRefName": "main"}])
    monkeypatch.setattr(wc, "is_live", lambda r, s, b: live)
    monkeypatch.setattr(wc, "_log_cleanup", lambda e: None)
    return archived


def test_archives_when_merged_and_live(monkeypatch):
    archived = _setup(monkeypatch)
    assert wc.archive_if_done("w").startswith("Archived Fix")
    assert archived


def test_keeps_dirty_unmerged_or_not_live(monkeypatch):
    for kw, why in (({"dirty": " M x"}, "uncommitted"), ({"head": "zzz"}, "unmerged"),
                    ({"live": (False, "not deployed")}, "not deployed")):
        archived = _setup(monkeypatch, **kw)
        out = wc.archive_if_done("w")
        assert out.startswith("Kept") and why in out and not archived
