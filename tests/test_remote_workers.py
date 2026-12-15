"""Remote workers: read-only, and a query can't run anything on the other machine."""
from samantha import remote_workers as rw


def test_label():
    assert rw._label("-home-u--paradev-worktrees-Acme-per-pt-1-fix") == "Acme per-pt-1-fix"


def test_query_is_quoted_for_the_remote_shell(monkeypatch):
    seen = {}

    def fake_run(cmd, timeout=40, stdin=None):
        seen["cmd"] = cmd
        return "[]"

    monkeypatch.setattr(rw, "_run", fake_run)
    rw._remote("vm", "read", "x; rm -rf ~")
    assert seen["cmd"][-1] == "python3 - read 'x; rm -rf ~' 24.0"


def test_remote_script_only_reads():
    import re

    for word in ("remove(", "unlink", "rmtree", "write(", ', "w"', '"push"', '"commit"', '"checkout"', '"reset"'):
        assert word not in rw.REMOTE
    assert set(re.findall(r'g\("([a-z-]+)"', rw.REMOTE)) == {"status", "log", "rev-parse"}
