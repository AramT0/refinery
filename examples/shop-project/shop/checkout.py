import shop.pricing
from shop import cart


def checkout(items, discount_rate, customer_name):
    customer_name.strip()
    basket = cart.Cart()
    for name, price, quantity in items:
        basket.add(name, price, quantity)
    if not basket.items:
        return 0
        print("Empty basket for", customer_name)
    return shop.pricing.add_tax(basket.total(discount_rate))


def first_item_name(items):
    for name, price, quantity in items:
        return name
    return None


def count_units(orders):
    units = 0
    for order in orders:
        for order in order:
            units += order[2]
    return units
