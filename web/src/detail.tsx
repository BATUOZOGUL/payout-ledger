import { useState, type FormEvent } from "react";
import type { Allocation, Api, Entry, Kind, Movement, Payable, Suggestion } from "./api";
import { useIntent } from "./intent";
import { euros, readCents } from "./money";
import { REASONS } from "./reasons";
import { useLoad } from "./use-load";

type Choice = Payable & { text: string };
const name = (item: { kind: Kind; id: number }) => `${item.kind}-${item.id}`;

export function MovementDetail(props: { api: Api; id: number; changed: () => void }) {
  const { api, id } = props;
  const [version, setVersion] = useState(0);
  const { data, error } = useLoad((signal) => api.movement(id, signal), [api, id, version]);
  if (!data)
    return <section className="detail">{error && <p className="problem">{error}</p>}</section>;

  const { movement, allocations, suggestions, trail } = data;
  const left = movement.cents - movement.allocated_cents;
  const refresh = () => {
    setVersion((v) => v + 1);
    props.changed();
  };
  return (
    <section className="detail" aria-label="Payment">
      <header>
        <h1>{movement.counterparty || "Unknown sender"}</h1>
        <p className="total">{euros(movement.cents)}</p>
        <p className="quiet">
          {movement.kind === "bank" ? "Bank line" : "Card sale"} of {movement.booked_on}
          {movement.reference && `, “${movement.reference}”`}
        </p>
      </header>
      {movement.review_reason && left !== 0 && (
        <p className="reason">{REASONS[movement.review_reason]?.long ?? movement.review_reason}</p>
      )}
      {left === 0 ? (
        <Split total={movement.cents} parts={allocations.filter((a) => !a.closed)} />
      ) : (
        <Assign
          key={`${left}-${version}`}
          api={api}
          movement={movement}
          left={left}
          done={allocations.filter((a) => !a.closed)}
          suggestions={suggestions}
          refresh={refresh}
        />
      )}
      <Assigned api={api} allocations={allocations} refresh={refresh} />
      <Trail entries={trail} />
    </section>
  );
}

/** The payment as a bar that has to be filled: every cent belongs to something. */
function Split({ total, parts }: { total: number; parts: { number: string; cents: number }[] }) {
  const used = parts.reduce((sum, part) => sum + part.cents, 0);
  const left = total - used;
  const over = Math.sign(left) === -Math.sign(total);
  const share = (cents: number) => ({ flexGrow: Math.max(0, cents / total) });
  return (
    <div className="split">
      <div className="bar" aria-hidden="true">
        {parts.map((part) => (
          <span key={part.number} style={share(part.cents)} title={part.number} />
        ))}
        {!over && left !== 0 && <i style={share(left)} />}
      </div>
      <p className={over ? "sum over" : "sum"} role="status">
        <span>{euros(used)} assigned</span>
        <span>
          {over
            ? `${euros(Math.abs(left))} too much`
            : left === 0
              ? "Nothing left"
              : `${euros(left)} left`}
        </span>
      </p>
    </div>
  );
}

function Assign(props: {
  api: Api;
  movement: Movement;
  left: number;
  done: Allocation[];
  suggestions: Suggestion[];
  refresh: () => void;
}) {
  const { api, movement, left, suggestions } = props;
  const [choices, setChoices] = useState<Choice[]>([]);
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string>();
  const intent = useIntent();
  const search = query.trim();
  const { data: found } = useLoad<{ items: Payable[] }>(
    (signal) => (search.length < 2 ? Promise.resolve({ items: [] }) : api.invoices(search, signal)),
    [api, search],
  );

  const parts = choices.map((c) => ({ number: c.number, cents: readCents(c.text) ?? 0 }));
  const used = parts.reduce((sum, part) => sum + part.cents, 0);
  const unreadable = choices.some((choice) => !readCents(choice.text));
  const fits = Math.abs(used) <= Math.abs(left) && Math.sign(used) === Math.sign(left);

  function toggle(item: Payable) {
    setProblem(undefined);
    setChoices((now) => {
      if (now.some((c) => name(c) === name(item))) {
        return now.filter((c) => name(c) !== name(item));
      }
      const rest = left - now.reduce((sum, c) => sum + (readCents(c.text) ?? 0), 0);
      const cents = Math.abs(item.open_cents) < Math.abs(rest) ? item.open_cents : rest;
      return [...now, { ...item, text: (cents / 100).toFixed(2) }];
    });
  }

  async function book(event: FormEvent) {
    event.preventDefault();
    const targets = choices.map((c) => ({ kind: c.kind, id: c.id, cents: readCents(c.text)! }));
    setBusy(true);
    setProblem(undefined);
    try {
      await api.allocate(movement.id, intent.key(targets), targets);
      intent.done();
      props.refresh();
    } catch (error) {
      setProblem((error as Error).message);
      setBusy(false);
    }
  }

  const listed = new Map<string, Payable & Partial<Suggestion>>();
  for (const item of [...suggestions, ...(found?.items ?? []), ...choices]) {
    if (!listed.has(name(item))) listed.set(name(item), item);
  }
  return (
    <form onSubmit={book} className="assign">
      <Split total={movement.cents} parts={[...props.done, ...parts]} />
      <h2>What is this for?</h2>
      <ul className="options">
        {[...listed.values()].map((item) => {
          const choice = choices.find((c) => name(c) === name(item));
          return (
            <li key={name(item)}>
              <label>
                <input
                  type="checkbox"
                  checked={!!choice}
                  disabled={item.open_cents === 0}
                  onChange={() => toggle(item)}
                />
                <span className="who">
                  {item.number} <span className="quiet">{item.party}</span>
                </span>
                <span className="facts">
                  {item.named && <span>Named in the text</span>}
                  {item.same_amount && <span>Same amount</span>}
                  {item.same_party && <span>Same customer</span>}
                </span>
              </label>
              {choice ? (
                <input
                  className="cents"
                  inputMode="decimal"
                  aria-label={`Amount for ${item.number}`}
                  aria-invalid={!readCents(choice.text)}
                  value={choice.text}
                  onChange={(event) => {
                    const text = event.target.value;
                    setChoices((now) =>
                      now.map((c) => (name(c) === name(item) ? { ...c, text } : c)),
                    );
                  }}
                />
              ) : (
                <span className="amount">
                  {item.open_cents === 0 ? "Paid" : `${euros(item.open_cents)} open`}
                </span>
              )}
            </li>
          );
        })}
      </ul>
      {!listed.size && <p className="quiet">Nothing in the books looks like this payment.</p>}
      {left > 0 && (
        <p className="search">
          <label htmlFor="search">Find another invoice</label>
          <input
            id="search"
            type="search"
            placeholder="Number or customer"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
        </p>
      )}
      {problem && (
        <p className="problem" role="alert">
          {problem}
        </p>
      )}
      <button className="primary" disabled={busy || !choices.length || unreadable || !fits}>
        {choices.length && !unreadable ? `Book ${euros(used)}` : "Book"}
      </button>
    </form>
  );
}

function Assigned(props: { api: Api; allocations: Allocation[]; refresh: () => void }) {
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string>();
  const intent = useIntent();
  const live = props.allocations.filter((allocation) => !allocation.closed);
  if (!live.length) return null;

  async function undo(id: number) {
    setBusy(true);
    setProblem(undefined);
    try {
      await props.api.reverse(id, intent.key(id));
      intent.done();
      props.refresh();
    } catch (error) {
      setProblem((error as Error).message);
    }
    setBusy(false);
  }

  return (
    <>
      <h2>Assigned to</h2>
      <ul className="options">
        {live.map((allocation) => (
          <li key={allocation.id}>
            <span className="who">
              {allocation.number} <span className="quiet">by {allocation.actor}</span>
            </span>
            <span className="amount">{euros(allocation.cents)}</span>
            <button
              type="button"
              disabled={busy}
              onClick={() => undo(allocation.id)}
              aria-label={`Undo ${allocation.number}`}
            >
              Undo
            </button>
          </li>
        ))}
      </ul>
      {problem && (
        <p className="problem" role="alert">
          {problem}
        </p>
      )}
    </>
  );
}

function Trail({ entries }: { entries: Entry[] }) {
  return (
    <>
      <h2>In the journal</h2>
      <p className="quiet">Nothing here is ever changed or removed. An undo adds the opposite.</p>
      <div className="scroll" tabIndex={0} role="region" aria-label="Journal entries">
        <table>
          <thead>
            <tr>
              <th scope="col">Entry</th>
              <th scope="col">Account</th>
              <th scope="col">Debit</th>
              <th scope="col">Credit</th>
            </tr>
          </thead>
          {entries.map((entry) => (
            <tbody key={entry.id}>
              {entry.lines.map((line, index) => (
                <tr key={line.account}>
                  {index === 0 && (
                    <th scope="rowgroup" rowSpan={entry.lines.length}>
                      {entry.id}
                      <span className="quiet">
                        {entry.reverses ? `Undoes ${entry.reverses}, ` : ""}by {entry.actor}
                      </span>
                    </th>
                  )}
                  <td>{line.name}</td>
                  <td>{line.cents > 0 && euros(line.cents)}</td>
                  <td>{line.cents < 0 && euros(-line.cents)}</td>
                </tr>
              ))}
            </tbody>
          ))}
        </table>
      </div>
    </>
  );
}
