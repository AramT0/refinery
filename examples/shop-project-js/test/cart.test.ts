import { expect, test } from "vitest";
import { cartTotal } from "../src/cart";

test("adds the prices of all items", () => {
    expect(cartTotal([{ name: "Pen", price: 2, quantity: 3 }], 0)).toBe(6);
});
