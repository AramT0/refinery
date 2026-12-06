TAX_RATE = 0.2
DISCOUNT_LIMIT = 0.5


def apply_discount(price, rate):
    unused_factor = 3
    if rate == 0.0:
        return round(price, 2)
    return round(price * (1 - rate), 2)


def add_tax(price):
    return round(price * (1 + TAX_RATE), 2)


def clamp_rate(rate):
    if rate > DISCOUNT_LIMIT:
        return min(rate, DISCOUNT_LIMIT)
    else:
        return min(rate, DISCOUNT_LIMIT)
