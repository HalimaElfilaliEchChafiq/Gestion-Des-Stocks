# Changelog

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## 1.0.0 - 2026-12-29

### Stock

- Append-only ledger for receipts, sales, internal use, returns, transfers and counts, protected by a
  database trigger.
- Safe simultaneous sales with row locks, and one movement per request key.
- Several warehouses, with rights per warehouse for operators.
- Receiving and selling by scanning a barcode or QR code with the camera, and printable labels.

### Planning

- Nightly forecast per product and warehouse with an uncertainty band and a measured error.
- Safety stock balanced by cost, reorder point and economic order quantity.
- Replenishment board by supplier, purchase orders with partial deliveries.
- ABC/XYZ matrix, forecast quality and unusual movements.

### Work with the data

- Assistant with fourteen read-only functions, with or without a local language model.
- Import with a check of every row; the correct rows are saved together, in one transaction. Excel and CSV export.
- REST API with OpenAPI documentation and personal tokens.
- Four roles and an audit log.

### Operations

- Docker Compose for one-command start, with an optional file for NVIDIA graphics cards.
- Health and Prometheus endpoints, structured logs.
- No request to any other host: fonts, icons, charts and scanner are bundled.
