-- AquaCompta — table des écritures comptables (micro-entreprise : livre de recettes + registre des achats).
-- À exécuter dans : Dashboard Supabase > SQL Editor.

create table if not exists public.transactions (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id) on delete cascade,
  date date not null default current_date,
  label text not null,
  kind text not null check (kind in ('recette', 'depense')),
  amount numeric(12,2) not null check (amount >= 0),   -- toujours positif, le sens vient de "kind"
  vat_amount numeric(12,2) not null default 0,
  category text not null default 'Non classé',
  counterparty text,                                    -- client ou fournisseur
  source text not null default 'manuel',                -- manuel | agent | import
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index if not exists transactions_user_date_idx on public.transactions (user_id, date desc);

alter table public.transactions enable row level security;

drop policy if exists "Users manage their own transactions" on public.transactions;
create policy "Users manage their own transactions"
  on public.transactions for all
  using (auth.uid() = user_id)
  with check (auth.uid() = user_id);

drop trigger if exists transactions_set_updated_at on public.transactions;
create trigger transactions_set_updated_at
  before update on public.transactions
  for each row execute function public.set_updated_at();
