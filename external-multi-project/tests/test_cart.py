from shop.cart import Cart


def test_total_with_discount():
    cart = Cart()
    cart.add("book", 20, 2)
    cart.add("pen", 5)
    assert cart.total(0.1) == 40.5


def test_discount_is_clamped():
    cart = Cart()
    cart.add("book", 100)
    assert cart.total(0.9) == 50


def test_invalid_items_ignored():
    cart = Cart()
    cart.add("free", -1)
    cart.add("none", 10, 0)
    assert cart.total() == 0
    assert cart.item_count() == 0


def test_item_count():
    cart = Cart()
    cart.add("book", 20)
    cart.add("pen", 5, 3)
    assert cart.item_count() == 2
