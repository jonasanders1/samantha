"""Her on-screen UI (pill, Guide's tags and card, the companion's words) stays inside the window it points into."""
from samantha import companion as C
from samantha import fit, guide, pill
from samantha.guide import parse, place

SCREEN = (0.0, 0.0, 1440.0, 900.0)
WIN = (100.0, 80.0, 800.0, 500.0)          # right edge 900, bottom 580


def inside(rect, window=WIN, margin=0.0):
    x, y, w, h = rect
    wx, wy, ww, wh = window
    return x >= wx + margin and y >= wy + margin and x + w <= wx + ww - margin and y + h <= wy + wh - margin


def test_area_is_the_window_on_its_screen_inset():
    assert fit.area(SCREEN, WIN, 8) == (108, 88, 892, 572)
    assert fit.area(SCREEN, None, 8) == (8, 8, 1432, 892)
    # a window hanging off the screen: only its part on the screen counts
    assert fit.area(SCREEN, (1300, -50, 400, 300), 8) == (1308, 8, 1432, 242)
    # a window that isn't on this screen at all: the screen
    assert fit.area(SCREEN, (2000, 0, 400, 300), 8) == (8, 8, 1432, 892)


def test_clamp_moves_into_the_window_and_falls_back_to_the_screen_when_too_big():
    assert fit.clamp(850, 300, 120, 30, SCREEN, WIN, 8) == (892 - 120, 300, 120, 30)
    assert fit.clamp(50, 40, 120, 30, SCREEN, WIN, 8) == (108, 88, 120, 30)
    x, y, _, _ = fit.clamp(850, 300, 900, 30, SCREEN, WIN, 8)   # wider than the window: on the screen
    assert x + 900 <= 1432 and x >= 8 and y == 300


def test_pick_window_skips_ours_overlays_and_tiny_ones():
    info = [
        {"kCGWindowLayer": 25, "kCGWindowOwnerPID": 9, "kCGWindowBounds": {"X": 0, "Y": 0, "Width": 1440, "Height": 24}},
        {"kCGWindowLayer": 0, "kCGWindowOwnerPID": 1, "kCGWindowBounds": {"X": 0, "Y": 0, "Width": 1440, "Height": 900}},
        {"kCGWindowLayer": 0, "kCGWindowOwnerPID": 9, "kCGWindowBounds": {"X": 300, "Y": 200, "Width": 30, "Height": 20}},
        {"kCGWindowLayer": 0, "kCGWindowOwnerPID": 9, "kCGWindowBounds": {"X": 100, "Y": 80, "Width": 800, "Height": 500}},
    ]
    assert fit.pick_window(info, (310, 210), own_pid=1) == WIN
    assert fit.pick_window(info, (1000, 700), own_pid=1) is None


def test_pill_stays_inside_the_window_at_its_right_edge():
    target = (840, 200, 50, 24)                               # a button at the window's right edge
    x, y, above = pill.place(target, 200, [SCREEN], window=WIN)
    assert above and x + 200 <= 900 - pill.MARGIN and x >= 100 + pill.MARGIN
    assert y >= 80 + pill.MARGIN


def test_pill_flips_below_when_the_window_has_no_room_above():
    target = (400, 95, 80, 24)                                # just under the window's top edge
    x, y, above = pill.place(target, 200, [SCREEN], window=WIN)
    assert not above and y == 95 + 24 + pill.GAP
    # without the window it would sit above, on the screen
    assert pill.place(target, 200, [SCREEN])[2]


def test_guide_card_label_and_arrow_tag_stay_inside_the_window():
    toggle = (830, 172, 42, 24)                               # a switch near the window's right edge
    card = place(parse('card #1 "Turn on the Bluetooth switch, then press Connect next to your headphones."'),
                 toggle, [SCREEN], window=WIN)
    assert inside(card.rect, margin=guide.MARGIN)
    assert card.rect[1] > toggle[1]                           # still below its control
    box = place(parse('box #1 "Turn Bluetooth on here"'), toggle, [SCREEN], window=WIN)
    assert inside(box.label.rect, margin=guide.MARGIN)
    assert box.label.rect[0] + box.label.rect[2] <= toggle[0]  # flipped to the control's left
    arrow = place(parse('arrow #1 "Click Advanced…"'), (760, 540, 100, 26), [SCREEN], window=WIN)
    assert inside(arrow.label.rect, margin=guide.MARGIN)


def test_guide_card_flips_above_when_the_window_has_no_room_below():
    row = (300, 540, 400, 30)                                 # the window's last row
    card = place(parse('card #1 "Here."'), row, [SCREEN], window=WIN)
    assert card.rect[1] + card.rect[3] <= row[1] and inside(card.rect, margin=guide.MARGIN)


def test_companion_words_flip_left_and_stay_inside_the_window():
    lo, hi = C.bounds_x(1440.0, WIN)
    assert (lo, hi) == (100.0, 900.0)
    bx = C.text_x(880.0, 110.0, hi, lo)                       # mark near the window's right edge
    assert bx + 110 <= 900 - 4 and bx < 880
    assert C.text_x(400.0, 110.0, hi, lo) == 400.0 + C.SIZE / 2 + 6   # room on the right: stays right
    bx = C.text_x(130.0, 400.0, 600.0, 100.0)                  # no room either side: kept inside
    assert bx >= 104 and bx + 400 <= 596


def test_companion_remembers_the_window_it_works_in():
    m = C.Model()
    m.work_at((500, 300), 0.0, window=WIN)
    m.set_state("paused", 1.0, text="You took over")
    assert m.frame(1.1)["window"] == WIN
    m.set_state("listening", 2.0, pointer=(10, 10), screen=SCREEN)
    assert m.frame(2.1)["window"] is None
