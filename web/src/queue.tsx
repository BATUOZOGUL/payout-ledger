import { useState } from "react";
import type { Api, Movement } from "./api";
import { MovementDetail } from "./detail";
import { euros } from "./money";
import { REASONS } from "./reasons";
import { useLoad } from "./use-load";

const STATES = { review: "To review", explained: "Explained" };

export function Queue({ api }: { api: Api }) {
  const [state, setState] = useState<keyof typeof STATES>("review");
  const [chosen, setChosen] = useState<number>();
  const [version, setVersion] = useState(0);
  const { data, error } = useLoad((signal) => api.queue(state, signal), [api, state, version]);
  const items = data?.items ?? [];
  const selected = chosen ?? items[0]?.id;

  return (
    <main className="desk">
      <section className="list" aria-label="Payments">
        <div className="switch" role="group" aria-label="Show">
          {Object.entries(STATES).map(([name, title]) => (
            <button
              key={name}
              aria-pressed={state === name}
              onClick={() => {
                setState(name as keyof typeof STATES);
                setChosen(undefined);
              }}
            >
              {title}
            </button>
          ))}
        </div>
        {error && <p className="problem">{error}</p>}
        {data && !items.length && (
          <p className="empty">
            {state === "review"
              ? "Every payment is explained. New bank lines appear here when a rule is not sure."
              : "No payment is explained yet."}
          </p>
        )}
        <ul>
          {items.map((item) => (
            <li key={item.id}>
              <Row item={item} current={item.id === selected} choose={() => setChosen(item.id)} />
            </li>
          ))}
        </ul>
      </section>
      {selected ? (
        <MovementDetail
          key={selected}
          api={api}
          id={selected}
          changed={() => {
            // Keep showing this payment, also when it leaves the list.
            setChosen(selected);
            setVersion((v) => v + 1);
          }}
        />
      ) : (
        <div />
      )}
    </main>
  );
}

function Row(props: { item: Movement; current: boolean; choose: () => void }) {
  const { item } = props;
  return (
    <button className="row" aria-current={props.current || undefined} onClick={props.choose}>
      <span className="who">{item.counterparty || "Unknown sender"}</span>
      <span className="amount">{euros(item.cents)}</span>
      <span className="what">{item.reference || "No text"}</span>
      {item.review_reason && (
        <span className="why">{REASONS[item.review_reason]?.short ?? item.review_reason}</span>
      )}
    </button>
  );
}
