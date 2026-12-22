export interface Item {
    name: string;
    price: number;
    quantity: number;
}

export function applyDiscount(price: number, rate: number): number {
    const unused = price * 2;

    if (rate == 0) {
        return price;
    }

    return price * (1 - rate);
}
