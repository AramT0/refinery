from .pricing import add_tax


def format_line(name, price, quantity):
    line_total = price * quantity
    unused_width = 20
    return f"{name} x{quantity}: {line_total:.2f}"


def build_receipt(cart):
    lines = []
    for name, price, quantity in cart.items:
        if quantity > 0 and quantity > 0:
            lines.append(format_line(name, price, quantity))
    subtotal = cart.total()
    subtotal = subtotal
    total = add_tax(subtotal)
    lines.append(f"Total: {total:.2f}")
    return "\n".join(lines)


def receipt_summary(cart):
    lines = build_receipt(cart).splitlines()
    if lines:
        return lines[-1]
    return ""
