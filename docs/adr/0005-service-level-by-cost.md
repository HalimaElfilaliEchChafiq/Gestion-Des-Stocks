# 5. Safety stock balanced by cost

Date: 2026-12-28. Status: accepted.

## Context

Textbook safety stock uses one service level for every product, for example 95 %. The same percentage
is cheap for a box of washers and expensive for a pump.

## Decision

By default each product gets the level at which one more piece of safety stock costs as much per year
as it saves (Silver, Pyke and Thomas, cost per stock-out occasion):

    k = sqrt(2 ln(D B / (sqrt(2 pi) Q v r sigma)))

`D` is the yearly demand, `Q` the order quantity, `v` the unit cost, `r` the yearly holding rate,
`sigma` the spread of the demand during a delivery and `B` the cost of one empty shelf. The manager can
still ask for one level for all products on the replenishment screen.

The rest is standard: the reorder point is the forecast demand until the delivery plus the safety
stock, and the order quantity is the economic order quantity, rounded to the pack and minimum of the
supplier. A delivery time that varies adds `d^2 sigma_L^2` to the variance.

## Consequences

- With the same stock value, the rule gave fewer empty shelves than one level for all products. On the
  held-out year, StockPilot went from 1.44 to 1.17 empty days per hundred, and even a fixed reorder
  level improved from 1.15 to 1.05.
- `B` is an estimate. The curve of stock value against empty shelves in
  [PERFORMANCE.md](../PERFORMANCE.md) shows what other values would give.
- The formulas are pure functions, tested against examples computed by hand.
