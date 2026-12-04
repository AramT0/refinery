import shop.pricing
from shop import cart


def checkout(items, discount_rate, customer_name):
    basket = cart.Cart()
    for name, price, quantity in items:
        basket.add(name, price, quantity)
    return shop.pricing.add_tax(basket.total(discount_rate))
