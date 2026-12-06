from shop.inventory import Inventory


def test_add_and_available():
    inventory = Inventory()
    inventory.add_stock("book", 3)
    inventory.add_stock("book", 2)
    assert inventory.available("book") == 5
    assert inventory.available("pen") == 0


def test_reserve():
    inventory = Inventory()
    inventory.add_stock("book", 3)
    assert inventory.reserve("book", 2) is True
    assert inventory.available("book") == 1
    assert inventory.reserve("book", 2) is False
    assert inventory.available("book") == 1
