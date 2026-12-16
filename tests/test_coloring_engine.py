"""The pattern engine: repeatable, varied, inside the page, and made of shapes big enough to color."""

from __future__ import annotations

import random

import numpy as np
import pytest
from scipy import ndimage

from kdp_autopilot.coloring.patterns import ENGINE_VERSION, LEVELS, STYLE_KEYS, draw_design, get_level, get_style, new_seed
from kdp_autopilot.coloring.scene import Circle, Clip, Path, bounds, count_items, render_image

W, H = 7.0 * 72, 9.5 * 72  # the design area of an 8.5" x 11" page
LEVEL_KEYS = [lv.key for lv in LEVELS]


def _signature(scene) -> list:
    out = []
    for item in scene.items:
        if isinstance(item, Clip):
            out.append(("clip", round(len(item.items))))
        elif isinstance(item, Circle):
            out.append(("c", round(item.cx, 3), round(item.cy, 3), round(item.r, 3)))
        else:
            out.append(("p", len(item.points), round(item.points[0][0], 3), round(item.points[0][1], 3)))
    return out


def test_engine_has_four_styles_and_three_levels():
    assert set(STYLE_KEYS) == {"mandala", "geometric", "doodle", "quilt"}
    assert LEVEL_KEYS == ["easy", "medium", "detailed"]
    assert ENGINE_VERSION >= 1
    widths = [get_level(k).line_width for k in LEVEL_KEYS]
    assert widths == sorted(widths, reverse=True)  # easier pages have bolder lines


@pytest.mark.parametrize("style", ["mandala", "geometric", "doodle", "quilt"])
def test_same_seed_draws_the_same_design_and_new_seeds_differ(style):
    a = draw_design(style, 42, "medium", W, H)
    b = draw_design(style, 42, "medium", W, H)
    assert _signature(a) == _signature(b)
    others = {tuple(map(str, _signature(draw_design(style, seed, "medium", W, H)))) for seed in range(1, 7)}
    assert len(others) >= 5


@pytest.mark.parametrize("level", LEVEL_KEYS)
@pytest.mark.parametrize("style", ["mandala", "geometric", "doodle", "quilt"])
def test_designs_stay_inside_their_area(style, level):
    for seed in (1, 2, 3):
        scene = draw_design(style, seed, level, W, H)
        assert count_items(scene.items) > 10
        x0, y0, x1, y1 = bounds(scene.items)
        assert x0 >= -0.01 and y0 >= -0.01 and x1 <= W + 0.01 and y1 <= H + 0.01
        assert all(isinstance(i, (Path, Circle, Clip)) for i in scene.items)


@pytest.mark.parametrize("level", LEVEL_KEYS)
@pytest.mark.parametrize("style", ["mandala", "geometric", "doodle", "quilt"])
def test_designs_are_line_art_with_shapes_big_enough_to_color(style, level):
    lv = get_level(level)
    for seed in (5, 11):
        image = np.asarray(render_image(draw_design(style, seed, level, W, H), int(W * 2), lv.line_width))
        white = image > 128
        black_share = 1 - white.mean()
        assert 0.02 < black_share < 0.35  # line art, not solid fills or an empty page
        labels, count = ndimage.label(white)
        sizes = np.bincount(labels.ravel())[1:] / 4.0  # square points (2 px per point)
        assert count >= 8
        tiny = sizes[sizes < 40].sum() / sizes.sum()  # areas smaller than about a fingertip
        assert tiny < 0.05, f"{style}/{level} seed {seed}: {tiny:.1%} of the paper is in tiny areas"


def test_levels_change_the_amount_of_detail():
    regions = [ndimage.label(np.asarray(render_image(draw_design("mandala", 9, k, W, H), 500,
                                                     get_level(k).line_width)) > 128)[1] for k in LEVEL_KEYS]
    assert regions[0] < regions[1] < regions[2]


def test_bad_requests_are_refused():
    with pytest.raises((KeyError, ValueError)):
        get_style("photo")
    with pytest.raises((KeyError, ValueError)):
        get_level("expert")
    with pytest.raises(ValueError):
        draw_design("mandala", 1, "easy", 40, 40)


def test_new_seeds_are_positive_and_repeatable_with_a_given_rng():
    assert new_seed(random.Random(3)) == new_seed(random.Random(3))
    assert all(1 <= new_seed() <= 2_000_000_000 for _ in range(20))
