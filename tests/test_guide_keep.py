"""A drawing kept on screen (ui_guide keep) still goes away by itself."""
def test_a_kept_drawing_is_cleared_after_keep_s(monkeypatch):
    import time

    from orbit import guide, guide_overlay, ui_bridge

    sent = []
    monkeypatch.setattr(ui_bridge, "active", lambda: True)
    monkeypatch.setattr(ui_bridge, "send", lambda m: sent.append(m["t"]))
    monkeypatch.setattr(guide, "KEEP_S", 0.05)

    class P:
        keep = True
    monkeypatch.setattr(guide_overlay, "_as_dict", lambda p: {"keep": True})
    guide_overlay.show([P()])
    time.sleep(0.2)
    assert sent == ["guide", "guide_clear"]
    sent.clear()
    guide_overlay.show([P()])
    guide_overlay.show([P()])  # a newer drawing: only its own timer clears
    time.sleep(0.2)
    assert sent == ["guide", "guide", "guide_clear"]
