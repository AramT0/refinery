import { expect, test } from "vitest";
import { receiptLine } from "../src/receipt.js";

test("shows the quantity only when there is more than one", () => {
    expect(receiptLine({ name: "Pen", quantity: 1 })).toBe("Pen");
    expect(receiptLine({ name: "Pen", quantity: 3 })).toBe("Pen x3");
});
