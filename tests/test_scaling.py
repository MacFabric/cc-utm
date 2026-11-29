import pytest

from utm.scaling import MAX_EDGE, fit, to_capture


def test_max_edge_value():
    assert MAX_EDGE == 1568


def test_fit_downscales_long_edge():
    f = fit(2256, 1760)
    assert (f.shown_w, f.shown_h) == (1568, 1223)
    assert f.scale == pytest.approx(1568 / 2256)


def test_fit_portrait():
    f = fit(1760, 2256)
    assert (f.shown_w, f.shown_h) == (1223, 1568)


def test_fit_no_upscale():
    f = fit(1280, 800)
    assert (f.shown_w, f.shown_h) == (1280, 800) and f.scale == 1.0


def test_to_capture_round_trip():
    f = fit(2256, 1760)
    assert to_capture(f, 0, 0) == (0, 0)
    assert to_capture(f, 784, 611) == (1128, 879)
    assert to_capture(f, 1567, 1222) == (2255, 1758)


def test_to_capture_never_exceeds_capture_bounds():
    f = fit(3840, 2400)
    x, y = to_capture(f, f.shown_w - 1, f.shown_h - 1)
    assert x <= 3839 and y <= 2399


@pytest.mark.parametrize("xy", [(-1, 0), (0, -1), (1568, 0), (0, 1223)])
def test_out_of_bounds(xy):
    with pytest.raises(ValueError, match=r"0\.\.1567"):
        to_capture(fit(2256, 1760), *xy)
