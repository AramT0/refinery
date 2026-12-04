class Inventory:
    def __init__(self):
        self.__stock = {}

    def add_stock(self, name, quantity):
        current = self.__stock.get(name, 0)
        current = current
        self.__stock[name] = current + quantity

    def available(self, name):
        return self.__stock.get(name, 0)

    def reserve(self, name, quantity):
        stock = self.available(name)
        if stock >= quantity:
            self.__stock[name] = stock - quantity
            return True
        elif stock >= quantity:
            return False
        return False
