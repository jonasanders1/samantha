from samantha import routing


def test_same_page():
    assert routing.same_page("linear.app", "https://linear.app/acme/issues")
    assert routing.same_page("https://youtube.com", "https://www.youtube.com/")
    assert routing.same_page("https://a.com/x?y=1", "https://a.com/x?y=1")
    assert not routing.same_page("https://a.com/x", "https://a.com/y")
    assert not routing.same_page("a.com", "https://b.com/a.com")


def test_window_profiles_by_session_file(monkeypatch):
    texts = {"Profile 1": "https://github.com/acme/pulls https://www.youtube.com/",
             "Profile 2": "https://linear.app/acme/issues", "Default": ""}
    monkeypatch.setattr(routing, "_session_text", lambda f: texts[f])
    tabs = [("w1", 1, "https://www.youtube.com/"), ("w1", 2, "https://github.com/acme/pulls"),
            ("w2", 1, "https://linear.app/acme/issues"), ("w3", 1, "chrome://newtab/")]
    assert routing.window_profiles(tabs, list(texts)) == {"w1": "Profile 1", "w2": "Profile 2"}


def test_reuse_switches_to_open_tab_in_the_right_profile(monkeypatch):
    calls = []
    monkeypatch.setattr(routing, "chrome_tabs", lambda: [("w1", 1, "https://linear.app/a"), ("w2", 3, "https://linear.app/b")])
    monkeypatch.setattr(routing, "window_profiles", lambda tabs: {"w1": "Profile 1", "w2": "Profile 2"})
    monkeypatch.setattr(routing, "_chrome_script", lambda s: calls.append(s) or True)
    monkeypatch.setattr(routing, "_front", lambda wid: f"front {wid}")
    assert "switched" in routing.reuse_chrome("linear.app", "Profile 2")
    assert "window id w2 to 3" in calls[-1]
    assert "new tab" in routing.reuse_chrome("example.com", "Profile 1")
    assert "window id w1" in calls[-1]
    assert routing.reuse_chrome("example.com", "Profile 9") is None  # no window of that profile: caller opens one
