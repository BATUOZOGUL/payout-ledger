export const REASONS: Record<string, { short: string; long: string }> = {
  no_reference: {
    short: "No reference",
    long: "The payment names no invoice or payout. An equal amount alone is not proof.",
  },
  unknown_reference: {
    short: "Unknown number",
    long: "The payment names a number that is not in the books.",
  },
  mixed_references: {
    short: "Mixed references",
    long: "The payment names both an invoice and a card payout.",
  },
  several_payouts: {
    short: "Several payouts",
    long: "The payment names more than one card payout.",
  },
  amount_differs: {
    short: "Amount differs",
    long: "The number is known, but the amount is not what is open.",
  },
  already_paid: {
    short: "Already paid",
    long: "The payment names something that is already fully paid. It may be a double payment.",
  },
  money_out: {
    short: "Money out",
    long: "Money left the account and names an invoice. It may be a refund.",
  },
  remainder: {
    short: "Part left over",
    long: "Part of this payment is assigned. The rest still needs an explanation.",
  },
  reversed: { short: "Undone", long: "Someone undid an earlier assignment of this payment." },
};
