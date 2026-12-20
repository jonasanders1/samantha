"""The eval must never leave its model in memory (it once held 2.9 GB for three days)."""

import pytest

from orbit import eval as eval_mod
from orbit import llm


class FakeClient:
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def chat(self, **kw):
        self.calls.append(("chat", kw["keep_alive"]))
        if self.fail:
            raise RuntimeError("stopped")
        return iter(())

    def generate(self, **kw):
        self.calls.append(("generate", kw["keep_alive"]))


@pytest.mark.parametrize("fail", [False, True])
def test_eval_unloads_the_model(monkeypatch, tmp_path, fail):
    client = FakeClient(fail)
    real = llm.Brain
    monkeypatch.setattr(llm, "Brain", lambda cfg, enabled_tools=None: real(cfg, client, enabled_tools))
    monkeypatch.setattr(eval_mod.macos, "DRY_RUN", True)
    monkeypatch.setenv("ORBIT_LOG_DIR", str(tmp_path))
    cases = tmp_path / "cases.yaml"
    cases.write_text("- {say: hello, expect: {tool: none}}\n")
    if fail:
        with pytest.raises(RuntimeError):
            eval_mod.main(["--file", str(cases)])
    else:
        eval_mod.main(["--file", str(cases)])
    assert client.calls[-1] == ("generate", 0)
    assert all(k == "2m" for name, k in client.calls if name == "chat")
