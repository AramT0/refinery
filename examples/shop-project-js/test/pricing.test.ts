import { describe, expect, test } from "vitest";
import { applyDiscount, sortPrices } from "../src/pricing";

describe("applyDiscount", () => {
    test("lowers the price by the rate", () => {
        expect(applyDiscount(100, 0.25)).toBe(75);
    });

    test("ignores a rate that is not positive", () => {
        expect(applyDiscount(100, 0)).toBe(100);
        expect(applyDiscount(100, -0.5)).toBe(100);
    });
});

test("sortPrices sorts the prices", () => {
    expect(sortPrices([3, 1, 2])).toEqual([1, 2, 3]);
});
