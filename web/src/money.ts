const format = new Intl.NumberFormat("en-IE", { style: "currency", currency: "EUR" });

export const euros = (cents: number) => format.format(cents / 100);

/** Reads what a person types: 12, 12.5, 12,50 or 1.234,56. Undefined when it is not clear. */
export function readCents(text: string): number | undefined {
  const clean = text.replace(/[€\s]/g, "");
  const match = /^(-?)(\d+|\d{1,3}(?:[.,]\d{3})+)(?:([.,])(\d{1,2}))?$/.exec(clean);
  if (!match) return undefined;
  const [, sign, whole = "", mark, fraction = ""] = match;
  // The thousands mark and the decimal mark have to differ, else 1.234.56 would be readable.
  if (mark && whole.includes(mark)) return undefined;
  const cents = Number(whole.replace(/[.,]/g, "")) * 100 + Number(fraction.padEnd(2, "0"));
  if (!Number.isSafeInteger(cents)) return undefined;
  return sign ? -cents : cents;
}
