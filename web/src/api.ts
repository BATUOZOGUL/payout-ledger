export type Kind = "invoice" | "settlement";

export type Movement = {
  id: number;
  kind: "bank" | "card_sale";
  booked_on: string;
  cents: number;
  allocated_cents: number;
  counterparty: string;
  reference: string;
  review_reason: string | null;
};

export type Payable = {
  kind: Kind;
  id: number;
  number: string;
  party: string;
  open_cents: number;
  total_cents: number;
};

export type Suggestion = Payable & { named: boolean; same_amount: boolean; same_party: boolean };

export type Allocation = {
  id: number;
  kind: Kind;
  number: string;
  cents: number;
  actor: string;
  reverses: number | null;
  closed: boolean;
};

export type Entry = {
  id: number;
  source: string;
  actor: string;
  occurred_on: string;
  reverses: number | null;
  lines: { account: string; name: string; cents: number }[];
};

export type Detail = {
  movement: Movement;
  allocations: Allocation[];
  trail: Entry[];
  suggestions: Suggestion[];
};

export type Overview = {
  accounts: { code: string; name: string; kind: string; cents: number }[];
  counts: { review: number; waiting: number; explained: number };
  checks: { name: string; expected: number; actual: number; ok: boolean }[];
};

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

export type Api = ReturnType<typeof connect>;

export function connect(token: string) {
  async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
    let response: Response;
    try {
      response = await fetch(`/api${path}`, {
        ...init,
        headers: { Authorization: `Bearer ${token}`, ...init.headers },
      });
    } catch (error) {
      if (init.signal?.aborted) throw error;
      throw new ApiError(0, "The server did not answer.");
    }
    const body = (await response.json().catch(() => null)) as { detail?: unknown } | null;
    if (!response.ok) {
      const detail = typeof body?.detail === "string" ? body.detail : "The server had a problem.";
      throw new ApiError(response.status, detail);
    }
    return body as T;
  }

  const get = <T>(path: string, signal?: AbortSignal) => call<T>(path, { signal });
  const post = (path: string, key: string, body?: unknown) =>
    call<unknown>(path, {
      method: "POST",
      headers: { "Idempotency-Key": key, "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });

  return {
    queue: (state: string, signal?: AbortSignal) =>
      get<{ items: Movement[]; next: number | null }>(
        `/movements?state=${state}&limit=200`,
        signal,
      ),
    movement: (id: number, signal?: AbortSignal) => get<Detail>(`/movements/${id}`, signal),
    invoices: (q: string, signal?: AbortSignal) =>
      get<{ items: Payable[] }>(`/invoices?q=${encodeURIComponent(q)}`, signal),
    overview: (signal?: AbortSignal) => get<Overview>("/overview", signal),
    allocate: (id: number, key: string, targets: { kind: Kind; id: number; cents: number }[]) =>
      post(`/movements/${id}/allocations`, key, { targets }),
    reverse: (id: number, key: string) => post(`/allocations/${id}/reversal`, key),
  };
}
