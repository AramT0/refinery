from shop.pricing import apply_discount, add_tax


def test_apply_discount():
    assert apply_discount(100, 0.1) == 90


def test_no_discount():
    assert apply_discount(50, 0) == 50


def test_add_tax():
    assert add_tax(100) == 120
