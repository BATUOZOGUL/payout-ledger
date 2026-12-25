import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, test, vi } from "vitest";
import { connect, type Detail } from "./api";
import { MovementDetail } from "./detail";
import { readCents } from "./money";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

test.each([
  ["12", 1200],
  ["12,5", 1250],
  ["12.50", 1250],
  ["1.234,56", 123456],
  ["1,234.56", 123456],
  ["€ 0,29", 29],
  ["-4", -400],
  ["1.234.56", undefined],
  ["12.345,6,7", undefined],
  ["", undefined],
  ["ten", undefined],
])("reads %s", (text, cents) => expect(readCents(text)).toBe(cents));

const detail: Detail = {
  movement: {
    id: 7,
    kind: "bank",
    booked_on: "2026-03-13",
    cents: 1500,
    allocated_cents: 0,
    counterparty: "Ada",
    reference: "bike",
    review_reason: "no_reference",
  },
  allocations: [],
  trail: [],
  suggestions: [
    {
      kind: "invoice",
      id: 3,
      number: "F2026-0003",
      party: "Ada",
      open_cents: 1000,
      total_cents: 1000,
      named: false,
      same_amount: false,
      same_party: true,
    },
  ],
};

function server(answers: (() => Response | Promise<Response>)[]) {
  const sent: { key: string; body: unknown }[] = [];
  vi.stubGlobal("fetch", async (_: string, init: RequestInit) => {
    if (init.method !== "POST") return Response.json(detail);
    const headers = init.headers as Record<string, string>;
    sent.push({ key: headers["Idempotency-Key"]!, body: JSON.parse(String(init.body)) });
    return answers.shift()!();
  });
  return sent;
}

test("trying again after a lost answer sends the same key, a changed amount a new one", async () => {
  const lost = () => Promise.reject(new TypeError("network"));
  const sent = server([lost, lost, () => Response.json({ ids: [1] }, { status: 201 })]);
  const changed = vi.fn();
  render(<MovementDetail api={connect("t")} id={7} changed={changed} />);
  const user = userEvent.setup();

  await user.click(await screen.findByRole("checkbox"));
  await user.click(screen.getByRole("button", { name: "Book €10.00" }));
  await screen.findByText("The server did not answer.");
  await user.click(screen.getByRole("button", { name: "Book €10.00" }));
  await waitFor(() => expect(sent).toHaveLength(2));
  expect(sent[1]).toEqual(sent[0]);

  const amount = screen.getByRole("textbox", { name: "Amount for F2026-0003" });
  await user.clear(amount);
  await user.type(amount, "4,00");
  await user.click(screen.getByRole("button", { name: "Book €4.00" }));
  await waitFor(() => expect(changed).toHaveBeenCalledOnce());
  expect(sent[2]!.key).not.toBe(sent[0]!.key);
  expect(sent[2]!.body).toEqual({ targets: [{ kind: "invoice", id: 3, cents: 400 }] });
});

test("more than the payment can not be booked", async () => {
  server([]);
  render(<MovementDetail api={connect("t")} id={7} changed={() => {}} />);
  const user = userEvent.setup();
  await user.click(await screen.findByRole("checkbox"));
  const amount = screen.getByRole("textbox", { name: "Amount for F2026-0003" });
  await user.clear(amount);
  await user.type(amount, "15.01");
  expect(screen.getByRole("status").textContent).toContain("€0.01 too much");
  expect(screen.getByRole("button", { name: "Book €15.01" }).hasAttribute("disabled")).toBe(true);
});
