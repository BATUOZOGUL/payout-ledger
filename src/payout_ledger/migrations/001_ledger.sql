-- The journal. Positive cents are debits, negative cents are credits.

create table account (
    code text primary key,
    name text not null,
    kind text not null check (kind in ('asset', 'liability', 'equity', 'income', 'expense'))
);

insert into account (code, name, kind) values
    ('0500', 'Opening balance', 'equity'),
    ('1000', 'Bank', 'asset'),
    ('1100', 'Accounts receivable', 'asset'),
    ('1200', 'Owed by card provider', 'asset'),
    ('2100', 'Bank money to identify', 'liability'),
    ('2150', 'Card sales to assign', 'liability'),
    ('4100', 'Card fees', 'expense'),
    ('8000', 'Revenue', 'income'),
    ('8050', 'Refunds', 'income');

create table journal_entry (
    id bigint generated always as identity primary key,
    -- What caused the entry. Unique, so one cause can never be booked twice.
    source text not null unique,
    occurred_on date not null,
    actor text not null,
    reverses bigint unique references journal_entry,
    transaction_id xid8 not null default pg_current_xact_id(),
    created_at timestamptz not null default now()
);

create table journal_line (
    id bigint generated always as identity primary key,
    entry_id bigint not null references journal_entry,
    account text not null references account,
    cents bigint not null check (cents <> 0)
);

create index on journal_line (entry_id);
create index on journal_line (account);

create function refuse_change() returns trigger language plpgsql as $$
begin
    raise exception '% is append-only: correct it with a reversal', tg_table_name
        using errcode = 'restrict_violation';
end $$;

create trigger append_only before update or delete on journal_entry
    for each row execute function refuse_change();
create trigger append_only before update or delete on journal_line
    for each row execute function refuse_change();
create trigger no_truncate before truncate on journal_entry
    for each statement execute function refuse_change();
create trigger no_truncate before truncate on journal_line
    for each statement execute function refuse_change();

-- A line may only join an entry that is being written by the same transaction.
create function refuse_late_line() returns trigger language plpgsql as $$
begin
    if not exists (
        select from journal_entry
        where id = new.entry_id and transaction_id = pg_current_xact_id()
    ) then
        raise exception 'entry % is closed', new.entry_id using errcode = 'restrict_violation';
    end if;
    return new;
end $$;

create trigger same_transaction before insert on journal_line
    for each row execute function refuse_late_line();

-- Checked at commit, when every line of the entry is known.
create function check_balance() returns trigger language plpgsql as $$
declare
    entry bigint := (to_jsonb(new) ->> tg_argv[0])::bigint;
    total numeric;
    lines int;
begin
    select coalesce(sum(cents), 0), count(*) into total, lines
    from journal_line where entry_id = entry;
    if total <> 0 or lines < 2 then
        raise exception 'entry % does not balance: % lines, difference % cents', entry, lines, total
            using errcode = 'check_violation';
    end if;
    return null;
end $$;

create constraint trigger balanced after insert on journal_entry
    deferrable initially deferred for each row execute function check_balance('id');
create constraint trigger balanced after insert on journal_line
    deferrable initially deferred for each row execute function check_balance('entry_id');
