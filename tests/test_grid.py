import pytest

from tpo_engine import PriceGrid


def test_to_level_handles_float_noise():
    grid = PriceGrid(0.05)
    # 23.15 / 0.05 = 462.99999... must not floor to 462.
    assert grid.to_level(23.15) == 463
    assert grid.to_price(463) == 23.15


def test_nearby_floats_land_on_same_level():
    # The original program kept float labels: 10.0666 and 10.0667 became two
    # distinct price levels after a merge. On the grid they are one bucket.
    grid = PriceGrid(0.0333)
    assert grid.to_level(10.0666) == grid.to_level(10.0667)


def test_negative_prices():
    grid = PriceGrid(0.05)
    assert grid.to_level(-0.10) == -2
    assert grid.to_price(-2) == -0.10


def test_roundtrip_on_aligned_prices():
    grid = PriceGrid(0.25)
    for level in [-10, 0, 1, 400, 12345]:
        assert grid.to_level(grid.to_price(level)) == level


def test_decimals():
    assert PriceGrid(0.05).decimals == 2
    assert PriceGrid(0.0001).decimals == 4
    assert PriceGrid(1.0).decimals == 0


def test_invalid_tick_rejected():
    with pytest.raises(ValueError):
        PriceGrid(0.0)
    with pytest.raises(ValueError):
        PriceGrid(-0.01)
