# Decisions

Each one says what was chosen, what the alternative was and what the choice costs.

## 1. Rules about money live in the database

An invoice row has `paid_cents` with `check (paid_cents between 0 and cents)`, and only a trigger on the allocation table changes it. Two transactions that pay the same invoice wait for the same row, and the second one sees the first.

*Alternative:* sum the allocations in Python before writing. That is the version in the lab that goes wrong in every round, unless every caller remembers to lock.

*Cost:* the counter repeats what the allocations already say. [audit.py](../src/payout_ledger/audit.py) recomputes it, and the random histories compare it after every step. Triggers are also easier to overlook than code, so the comments in the migrations explain them.

## 2. Row locks in a fixed order instead of serializable transactions

A transaction locks the payment first, then invoices by id, then payouts by id. `in_transaction` repeats the work if PostgreSQL still finds a deadlock.

*Alternative:* `serializable` isolation, where PostgreSQL finds the conflicts. That is simpler to reason about, but every caller must expect to be sent back, and matching with several workers would be sent back often.

*Cost:* a new kind of booking has to follow the order. The test with two payments in opposite order guards it.

## 3. Only a reference books by itself

If a payment has the same amount as one open invoice, it is probably that invoice. The program still asks. A wrong automatic match hides two mistakes, one on each invoice, and nobody looks for them.

*Alternative:* a score with a threshold. That needs labelled examples to choose the threshold, and there are none here.

*Cost:* more work for the person who reviews. Suggestions show the facts (named in the text, same amount, same customer), so a clear case takes two clicks.

## 4. A corrected report replaces the whole old one

The old entry is reversed, its sales are withdrawn, its bank money goes back in the queue and the new version is matched from the start.

*Alternative:* book only the difference. That gives fewer entries, but the reason for a balance is then spread over all versions.

*Cost:* a correction of one fee makes many entries. If the old version arrives again later, it is recognised and ignored.

## 5. Events are sent at least once

An event is stored with the booking. A worker takes it for 30 seconds, sends it and marks it as delivered.

*Alternative:* send right after the commit. In the lab, 9 paid invoices in 40 kills were never announced that way.

*Cost:* a crash between sending and marking sends the event twice. Sending exactly once is impossible without help from the receiver, so every event has an id.

## 6. A refused request does not use up its key

If a request is refused, everything is rolled back, including the key. The same request can succeed later, for example when the missing invoice has been added.

*Alternative:* store refusals too, so that a repeat always gets the same answer.

*Cost:* a client can not assume that a refusal is final.
