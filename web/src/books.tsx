import type { Api } from "./api";
import { euros } from "./money";
import { useLoad } from "./use-load";

export function Books({ api }: { api: Api }) {
  const { data, error } = useLoad((signal) => api.overview(signal), [api]);
  if (!data) return <main className="page">{error && <p className="problem">{error}</p>}</main>;
  const wrong = data.checks.filter((check) => !check.ok).length;
  return (
    <main className="page two">
      <section>
        <h1>Balances</h1>
        <div className="scroll" tabIndex={0} role="region" aria-label="Balances">
          <table>
            <thead>
              <tr>
                <th scope="col">Account</th>
                <th scope="col">Debit</th>
                <th scope="col">Credit</th>
              </tr>
            </thead>
            <tbody>
              {data.accounts.map((account) => (
                <tr key={account.code}>
                  <th scope="row">{account.name}</th>
                  <td>{account.cents > 0 && euros(account.cents)}</td>
                  <td>{account.cents < 0 && euros(-account.cents)}</td>
                </tr>
              ))}
            </tbody>
            <tfoot>
              <tr>
                <th scope="row">Total</th>
                <td>{euros(data.accounts.reduce((sum, a) => sum + Math.max(0, a.cents), 0))}</td>
                <td>{euros(data.accounts.reduce((sum, a) => sum + Math.max(0, -a.cents), 0))}</td>
              </tr>
            </tfoot>
          </table>
        </div>
      </section>
      <section>
        <h1>{wrong ? `${wrong} checks failed` : "All checks agree"}</h1>
        <p>
          Every balance is added up again from the rows underneath, separately from the code that
          books.
        </p>
        <ul className="checks">
          {data.checks.map((check) => (
            <li key={check.name} className={check.ok ? "ok" : "bad"}>
              {check.name}
              {!check.ok && ` (expected ${check.expected}, found ${check.actual})`}
            </li>
          ))}
        </ul>
      </section>
    </main>
  );
}
