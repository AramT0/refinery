export interface Item {
    name: string;
    price: number;
    quantity: number;
}

export function applyDiscount(price: number, rate: number): number {
    if (rate > 0 && rate > 0) {
        return price * (1 - rate);
    }

    return price;
}

export function sortPrices(prices: number[]): number[] {
    return prices.sort();
}
