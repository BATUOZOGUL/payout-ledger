# Payout ledger

Matches bank transfers and card payouts to invoices, and keeps the books right when requests repeat, collide or stop halfway.

![A payment of €785 for an invoice of €780: €780 is assigned and €5 still needs an explanation](docs/screenshots/review.png)

A customer pays €120 and another €80 by card. One of them gets €20 back, the card provider keeps €3, and a single transfer of €177 arrives at the bank. This program explains that transfer to the cent. What it can not prove goes to a person, together with the reason.

All data is invented. The bank account numbers have check digits that can not exist.

## What happens when things go wrong

The failure lab causes the same accident in two programs: the [usual way](src/payout_ledger/lab/usual.py), which looks first and then writes, and this ledger.

| Accident | Usual way | Ledger |
| --- | --- | --- |
| The same bank line is uploaded twice at the same moment | wrong in 200 of 200 | 0 of 200 |
| Two people use one payment for two invoices | wrong in 200 of 200 | 0 of 200 |
| The answer to a request gets lost and the client tries again | wrong in 200 of 200 | 0 of 200 |
| The process is killed at a random moment | wrong in 22 of 40 | 0 of 40 |

Both requests start at the same moment here. In daily use that is rare, which is why the usual way passes its tests and fails later. The kills are real: the operating system ends the process while it works. After a kill the ledger sent 4 events twice in 40 rounds. That is by design, and receivers have to ignore an event id they know.

One worker matches about 800 payments per second and four about 1,250. The measurements, with versions, are in [lab-results.json](docs/lab-results.json). `payout-ledger lab` measures again on your computer.

## How it stays right

- **The database has the last word.** Entries that do not add up to zero, invoices paid twice and changes to old entries are refused by PostgreSQL itself, also when the Python code has a bug.
- **Mistakes are corrected by adding.** Nothing in the journal is changed or deleted. A corrected provider report reverses the old one and puts the bank money back in the queue.
- **An equal amount is not proof.** Only an explicit invoice or payout number books by itself. The rest is a suggestion for a person.
- **Repeating is safe.** The answer to a request is stored in the same transaction as the work. The same key gets the same answer.
- **Events can not get lost.** They are written with the booking and sent afterwards.

The reasons, and what each choice costs, are in [docs/decisions.md](docs/decisions.md).

## How it is tested

- Random histories: [Hypothesis](https://hypothesis.readthedocs.io) invents imports, corrections, assignments and undos in any order. After every step all balances are recomputed from the rows and compared.
- Races on real connections, for example a corrected report that arrives while its payout is being matched.
- [Sabotage](tools/sabotage.py): a script breaks the program in 13 places, one at a time, and the tests have to notice each one. Two went unnoticed at first, which led to a new test and an extra check in the lab.

All of it runs against a real PostgreSQL, also in GitHub Actions.

## Try it

With Docker:

```sh
docker compose up --build
```

Open the address that it prints. Good payments to start with: `Kade 12` paid €5 too much, `L Prins` fits two invoices, and the `Cardco Payments` payout is one cent short.

Without Docker you need Python 3.12+, Node 24 and an empty PostgreSQL database:

```sh
pip install -e ".[dev]"
npm --prefix web ci && npm --prefix web run build
export DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:5432/payout_ledger
payout-ledger demo
pytest    # uses TEST_SERVER, by default postgresql://postgres:postgres@127.0.0.1:5432
```

## Where to look

| Part | File |
| --- | --- |
| Rules inside the database | [migrations](src/payout_ledger/migrations) |
| Which invoice a payment belongs to | [matching.py](src/payout_ledger/matching.py) |
| Corrected provider reports | [settlements.py](src/payout_ledger/settlements.py) |
| Repeated requests | [requests.py](src/payout_ledger/requests.py) |
| The review screen | [web/src](web/src) |

## Limits

- Euros only, and one amount per bank line. A bank line that bundles several payments goes to review as a whole.
- Outgoing payments such as rent are imported and stay in review. There are no supplier invoices, credit notes or VAT.
- Everyone with a token can do everything. There are names in the journal, but no roles.
- The card report is a simple CSV format of my own. A real provider needs its own reader.
- It has not been used with real money.
