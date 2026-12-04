from .pricing import add_tax


def format_line(name, price, quantity):
    line_total = price * quantity
    unused_width = 20
    return f"{name} x{quantity}: {line_total:.2f}"


def build_receipt(cart):
    lines = []
    for name, price, quantity in cart.items:
        lines.append(format_line(name, price, quantity))
    subtotal = cart.total()
    if subtotal == None:
        subtotal = 0
    total = add_tax(subtotal)
    lines.append(f"Total: {total:.2f}")
    return "\n".join(lines)


def receipt_summary(cart):
    text = build_receipt(cart)
    line_count = len(text.splitlines())
    if line_count > 0:
        return text.splitlines()[-1]
    else:
        return text.splitlines()[-1] if line_count > 0 else ""
