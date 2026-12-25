import results from "../../docs/lab-results.json";

const TITLES: Record<string, string> = {
  same_file_twice: "The same file, twice at once",
  two_people_one_payment: "Two people, one payment",
  lost_answer: "The answer gets lost",
  killed: "The process is killed",
};

export function Lab() {
  return (
    <main className="page">
      <h1>What happens when things go wrong</h1>
      <p className="lead">
        The same accident, caused many times in two programs. The usual way looks first and then
        writes. The ledger lets the database decide. Every square is one round.
      </p>
      {results.accidents.map((accident) => (
        <section key={accident.name} className="accident">
          <h2>{TITLES[accident.name] ?? accident.name}</h2>
          <p>{accident.question}</p>
          <Rounds name="Usual way" wrong={accident.usual_wrong} of={accident.rounds} />
          <Rounds name="Ledger" wrong={accident.ledger_wrong} of={accident.rounds} />
        </section>
      ))}
      <p className="quiet">
        Measured on {results.measured_on} with PostgreSQL {results.postgres}. Run it yourself with{" "}
        <code>payout-ledger lab</code>.
      </p>
    </main>
  );
}

function Rounds({ name, wrong, of }: { name: string; wrong: number; of: number }) {
  return (
    <div className="rounds">
      <p>
        <strong>{name}</strong>{" "}
        {wrong === 0 ? `never wrong in ${of} rounds` : `wrong in ${wrong} of ${of} rounds`}
      </p>
      <div aria-hidden="true">
        {Array.from({ length: of }, (_, index) => (
          <i key={index} className={index < wrong ? "wrong" : ""} />
        ))}
      </div>
    </div>
  );
}
