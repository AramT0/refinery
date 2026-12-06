from shop.pricing import apply_discount, add_tax, clamp_rate


def test_apply_discount():
    assert apply_discount(100, 0.1) == 90


def test_no_discount():
    assert apply_discount(50, 0) == 50
    assert apply_discount(19.999, 0.0) == 20.0


def test_add_tax():
    assert add_tax(100) == 120


def test_clamp_rate():
    assert clamp_rate(0.2) == 0.2
    assert clamp_rate(0.9) == 0.5
