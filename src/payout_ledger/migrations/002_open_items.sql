create table invoice (
    id bigint generated always as identity primary key,
    number text not null unique check (number ~ '^F\d{4}-\d{4}$'),
    customer text not null,
    cents bigint not null check (cents > 0),
    issued_on date not null,
    -- Kept by the trigger on allocation. The check is what stops an invoice being paid twice.
    paid_cents bigint not null default 0 check (paid_cents between 0 and cents)
);

create table settlement (
    id bigint generated always as identity primary key,
    provider text not null,
    batch text not null check (batch ~ '^PO-[A-Z0-9]{8}$'),
    version int not null check (version > 0),
    sha256 text not null,
    paid_out_on date not null,
    payout_cents bigint not null,
    received_cents bigint not null default 0
        check (received_cents between least(0, payout_cents) and greatest(0, payout_cents)),
    entry_id bigint not null references journal_entry,
    superseded_at timestamptz,
    unique (provider, batch, version),
    check (superseded_at is null or received_cents = 0)
);

create unique index one_current_version on settlement (provider, batch) where superseded_at is null;
create unique index one_current_batch on settlement (batch) where superseded_at is null;

create table bank_statement (
    id bigint generated always as identity primary key,
    iban text not null,
    statement_id text not null,
    sha256 text not null,
    opening_cents bigint not null,
    closing_cents bigint not null,
    unique (iban, statement_id)
);

-- Money that was seen somewhere and has to be explained: a line on the bank statement or a card sale.
create table movement (
    id bigint generated always as identity primary key,
    kind text not null check (kind in ('bank', 'card_sale')),
    source text not null,
    booked_on date not null,
    cents bigint not null check (cents <> 0),
    counterparty text not null default '',
    reference text not null default '',
    statement_id bigint references bank_statement,
    settlement_id bigint references settlement,
    allocated_cents bigint not null default 0
        check (allocated_cents between least(0, cents) and greatest(0, cents)),
    examined_at timestamptz,
    review_reason text,
    void boolean not null default false,
    check ((kind = 'bank') = (statement_id is not null)),
    check ((kind = 'card_sale') = (settlement_id is not null)),
    check (not void or allocated_cents = 0)
);

create unique index one_live_source on movement (source) where not void;
create index waiting on movement (id) where examined_at is null and not void;
create index in_review on movement (booked_on, id) where review_reason is not null and not void;
create index on movement (settlement_id);

create table allocation (
    id bigint generated always as identity primary key,
    movement_id bigint not null references movement,
    invoice_id bigint references invoice,
    settlement_id bigint references settlement,
    cents bigint not null check (cents <> 0),
    entry_id bigint not null references journal_entry,
    reverses bigint unique references allocation,
    check (num_nonnulls(invoice_id, settlement_id) = 1)
);

create index on allocation (movement_id);
create index on allocation (invoice_id);
create index on allocation (settlement_id);

create trigger append_only before update or delete on allocation
    for each row execute function refuse_change();

-- Both sides move in one statement. The updates take the row locks and the checks on the counters
-- decide who wins, also when a client forgets to lock first.
create function apply_allocation() returns trigger language plpgsql as $$
begin
    update movement set allocated_cents = allocated_cents + new.cents
    where id = new.movement_id and not void;
    if not found then
        raise exception 'movement % is void', new.movement_id using errcode = 'check_violation';
    end if;
    if new.invoice_id is not null then
        update invoice set paid_cents = paid_cents + new.cents where id = new.invoice_id;
    else
        update settlement set received_cents = received_cents + new.cents
        where id = new.settlement_id and superseded_at is null;
        if not found then
            raise exception 'settlement % was replaced', new.settlement_id
                using errcode = 'check_violation';
        end if;
    end if;
    return null;
end $$;

create trigger apply after insert on allocation
    for each row execute function apply_allocation();
