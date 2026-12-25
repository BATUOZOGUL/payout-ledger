-- Answers to requests that changed something, kept with the change itself.
create table request (
    key text primary key,
    fingerprint text not null,
    status int,
    body jsonb,
    created_at timestamptz not null default now()
);

-- Events for other systems, written in the transaction that caused them.
create table outbox (
    id bigint generated always as identity primary key,
    topic text not null,
    payload jsonb not null,
    attempts int not null default 0,
    next_attempt_at timestamptz not null default now(),
    delivered_at timestamptz,
    failed_at timestamptz,
    last_error text
);

create index to_deliver on outbox (next_attempt_at) where delivered_at is null and failed_at is null;
