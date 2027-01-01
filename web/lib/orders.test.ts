import assert from "node:assert/strict";
import { test } from "node:test";

import {
  addToCart,
  billOf,
  type CartLine,
  minutesLeft,
  money,
  nextStep,
  type Order,
  stepBefore,
  totals,
  waitsForMoney,
} from "./orders.ts";

const order = (changes: Partial<Order>): Order => ({
  id: 1,
  code: "123456",
  branch: "kandy",
  kind: "pickup",
  status: "new",
  table_name: null,
  guest_name: "Nimal",
  phone: null,
  address: "",
  notes: "",
  subtotal: 100,
  delivery_fee: 0,
  service_charge: 0,
  total: 100,
  ready_at: "2027-01-01T19:30:00+05:30",
  payment: null,
  paid_at: null,
  source: "phone",
  created_at: "2027-01-01T19:00:00+05:30",
  lines: [],
  ...changes,
});

test("the button names the next step of each kind of order", () => {
  assert.equal(nextStep(order({}))?.label, "Accept");
  assert.equal(nextStep(order({ status: "ready" }))?.label, "Collected");
  assert.equal(nextStep(order({ status: "ready", kind: "delivery" }))?.label, "Send out");
  assert.equal(nextStep(order({ status: "ready", kind: "table" }))?.label, "Served");
  assert.equal(nextStep(order({ status: "done" })), null);
  assert.equal(nextStep(order({ status: "cancelled" })), null);
  assert.equal(stepBefore(order({})), null);
  assert.equal(stepBefore(order({ status: "on_the_way", kind: "delivery" })), "ready");
});

test("only the last step waits for the money", () => {
  assert.equal(waitsForMoney(order({ status: "preparing" })), false);
  assert.equal(waitsForMoney(order({ status: "ready" })), true);
  assert.equal(waitsForMoney(order({ status: "ready", paid_at: "x" })), false);
  assert.equal(waitsForMoney(order({ status: "ready", kind: "delivery" })), false);
});

test("a table pays all its open orders together", () => {
  const table = { kind: "table", table_name: "T3" } as const;
  const all = [
    order({ id: 1, ...table }),
    order({ id: 2, ...table, paid_at: "x" }),
    order({ id: 3, ...table, status: "cancelled" }),
    order({ id: 4, ...table, status: "served" }),
    order({ id: 5, kind: "table", table_name: "T4" }),
  ];
  assert.deepEqual(billOf(all[0]!, all).map(({ id }) => id), [1, 4]);
  assert.deepEqual(billOf(order({ id: 9 }), all).map(({ id }) => id), [9]);
});

test("the same dish is counted up, and another wish is another line", () => {
  const tea = { item_id: "tea", name: "Tea", size: "", unit_price: 30_000, note: "" };
  let cart: CartLine[] = addToCart([], tea);
  cart = addToCart(cart, tea);
  cart = addToCart(cart, { ...tea, note: "no sugar" });
  assert.deepEqual(cart.map(({ quantity, note }) => [quantity, note]), [[2, ""], [1, "no sugar"]]);
  const prices = { service_percent: 10, delivery_fee: 35_000, free_delivery_from: 600_000 };
  assert.equal(totals(cart, "pickup", prices).total, 90_000);
  assert.equal(totals(cart, "table", prices).total, 99_000);
  assert.equal(totals(cart, "delivery", prices).total, 125_000);
  const large = cart.map((line) => ({ ...line, quantity: 10 }));
  assert.equal(totals(large, "delivery", prices).delivery, 0);
});

test("money and time", () => {
  assert.equal(money(145_000), "1,450");
  assert.equal(money(1_405), "14.05");
  assert.equal(minutesLeft(order({}), Date.parse("2027-01-01T14:10:00Z")), -10);
});
