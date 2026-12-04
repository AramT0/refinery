TAX_RATE = 0.2


def apply_discount(price, rate):
    unused_factor = 3
    return round(price * (1 - rate), 2)


def add_tax(price):
    return round(price * (1 + TAX_RATE), 2)
