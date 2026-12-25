import { useEffect, useMemo, useState, type FormEvent } from "react";
import { connect } from "./api";
import { Books } from "./books";
import { Lab } from "./lab";
import { Queue } from "./queue";

const PAGES = { payments: "Payments", books: "Books", lab: "Failure lab" };
type Page = keyof typeof PAGES;

/** The demonstration puts its token behind the #, which a browser never sends to a server. */
function firstToken(): string {
  const given = new URLSearchParams(location.hash.slice(1)).get("token");
  if (given) {
    sessionStorage.setItem("token", given);
    history.replaceState(null, "", location.pathname);
  }
  return sessionStorage.getItem("token") ?? "";
}

function currentPage(): Page {
  const name = location.hash.slice(2);
  return name in PAGES ? (name as Page) : "payments";
}

export function App() {
  const [token, setToken] = useState(firstToken);
  const [page, setPage] = useState(currentPage);
  const api = useMemo(() => connect(token), [token]);

  useEffect(() => {
    const follow = () => setPage(currentPage());
    addEventListener("hashchange", follow);
    return () => removeEventListener("hashchange", follow);
  }, []);

  function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const value = String(new FormData(event.currentTarget).get("token")).trim();
    sessionStorage.setItem("token", value);
    setToken(value);
  }

  return (
    <>
      <header className="top">
        <strong>Payout ledger</strong>
        <nav aria-label="Pages">
          {Object.entries(PAGES).map(([name, title]) => (
            <a key={name} href={`#/${name}`} aria-current={page === name ? "page" : undefined}>
              {title}
            </a>
          ))}
        </nav>
      </header>
      {page === "lab" ? (
        <Lab />
      ) : !token ? (
        <main className="page narrow">
          <h1>Sign in</h1>
          <form onSubmit={signIn} className="sign-in">
            <label htmlFor="token">Your token</label>
            <input id="token" name="token" type="password" required autoComplete="off" />
            <button className="primary">Sign in</button>
          </form>
        </main>
      ) : page === "books" ? (
        <Books api={api} />
      ) : (
        <Queue api={api} />
      )}
    </>
  );
}
