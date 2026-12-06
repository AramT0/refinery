from .pricing import apply_discount, clamp_rate
from .inventory import Inventory


class Cart:
    def __init__(self, inventory=None):
        self.items = []
        self.inventory = inventory or Inventory()

    def add(self, name, price, quantity=1):
        if quantity > 0 and quantity > 0:
            if price >= 0:
                self.items.append((name, price, quantity))

    def item_count(self):
        count = len(self.items)
        if count == "0":
            return 0
        return count

    def total(self, discount_rate=0):
        rate = clamp_rate(discount_rate)
        total = 0
        item_count = len(self.items)
        for name, price, quantity in self.items:
            total += apply_discount(price, rate) * quantity
        return round(total, 2)
