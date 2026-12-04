from .pricing import apply_discount


class Cart:
    def __init__(self):
        self.items = []

    def add(self, name, price, quantity=1):
        if quantity > 0:
            if price >= 0:
                self.items.append((name, price, quantity))

    def total(self, discount_rate=0):
        total = 0
        item_count = len(self.items)
        for name, price, quantity in self.items:
            total += apply_discount(price, discount_rate) * quantity
        return round(total, 2)
