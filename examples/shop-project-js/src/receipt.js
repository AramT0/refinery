export function receiptLine(item) {
    var label = item.name;

    if (item.quantity > 1) {
        label = label + " x" + item.quantity;
    } else {
        label = label;
    }

    return label;
}
