from shop.checkout import checkout, first_item_name, count_units


def test_checkout_total_with_tax():
    items = [("book", 20, 2), ("pen", 5, 1)]
    assert checkout(items, 0.1, " Ada ") == 48.6


def test_empty_checkout():
    assert checkout([], 0, "Ada") == 0


def test_first_item_name():
    assert first_item_name([("book", 20, 1), ("pen", 5, 1)]) == "book"
    assert first_item_name([]) is None


def test_count_units():
    orders = [[("book", 20, 2), ("pen", 5, 1)], [("bag", 30, 4)]]
    assert count_units(orders) == 7
    assert count_units([]) == 0
