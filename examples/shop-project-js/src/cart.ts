import { applyDiscount, Item } from "./pricing";

export function cartTotal(items: Item[], rate: number): number {
    let total = 0;

    for (const item of items) {
        total += item.price * item.quantity;
    }

    return applyDiscount(total, rate);
}
