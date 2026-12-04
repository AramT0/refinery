from shop.cart import Cart


def test_total_with_discount():
    cart = Cart()
    cart.add("book", 20, 2)
    cart.add("pen", 5)
    assert cart.total(0.1) == 40.5


def test_invalid_items_ignored():
    cart = Cart()
    cart.add("free", -1)
    cart.add("none", 10, 0)
    assert cart.total() == 0
