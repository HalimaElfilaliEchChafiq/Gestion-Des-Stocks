# 2. Stock is the sum of an append-only ledger

Date: 2026-12-28. Status: accepted.

## Context

A stock number is useful only when people trust it. They must be able to ask where it comes from,
and two people must be able to sell the last piece at the same second without a wrong result.

## Options

1. **A number on the product.** Simple, but nobody knows who changed it, and two updates at the same
   time can overwrite each other.
2. **Compute the stock from the movements each time.** Always right, but every table has to add up
   thousands of lines, and "is there enough?" still needs a lock.
3. **A ledger plus a derived level.** Movements are the truth. A `StockLevel` row per product and
   warehouse holds the current sum and is the row that gets locked.

## Decision

Option 3. `inventory/services/stock.py` is the only module that writes stock. Each function opens a
transaction, locks the level with `SELECT ... FOR UPDATE`, checks it, adds the ledger line and saves
the level. Transfers lock both warehouses in a fixed order, so two opposite transfers cannot block
each other.

Three protections do not depend on the application code:

- a trigger refuses `UPDATE` and `DELETE` on the ledger;
- a check constraint refuses a negative level;
- each line stores the balance after it, so a gap is visible.

A mistake is corrected with a new line, never by editing an old one.

## Consequences

- `manage.py verify_ledger` compares every level with the sum of its lines. A test does the same
  after 10,000 random movements.
- SQLite has no row locks, so its transactions start with a write lock and wait for each other. That
  is safe, but slower with many people. PostgreSQL is the database of the Docker stack.
- A form that is sent twice carries the same request key and records one movement.
