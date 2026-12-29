# Security

## Report a problem

Open a [private security advisory](https://github.com/HalimaElfilaliEchChafiq/stockpilot/security/advisories/new)
on GitHub. Please do not open a public issue for a vulnerability.

## What is protected

1. **The ledger.** A stock number is worth something only if nobody can change its history.
2. **Rights.** Operators work in their own warehouses; viewers read.
3. **Accounts and tokens.**

The application is made for the network of one company. The Docker stack listens on this computer only
(`127.0.0.1`). Before you open it to others, set `SECRET_KEY`, `POSTGRES_PASSWORD`, `ALLOWED_HOSTS` and
`HTTPS=true` in `.env`, put an HTTPS proxy in front of it, and remove the demo accounts, whose password
is public.

## Threats and controls

| Threat | Example | Control | Test |
|---|---|---|---|
| Spoofing | Guessing a password | Django password hashing, eight failures lock a name and address for five minutes, the message does not say what was wrong | `test_access.py` |
| Spoofing | A stolen API token | 32 random bytes, stored as a hash, shown once, revocable, revoked when the password changes | `test_api.py` |
| Tampering | Editing an old movement | No code path writes it, and a database trigger refuses `UPDATE` and `DELETE` | `test_stock.py` |
| Tampering | Two sales of the last piece | Row lock and a check constraint | `test_concurrency.py` |
| Tampering | Forged request from another site | CSRF token, `SameSite` cookies | Django, `test_access.py` |
| Repudiation | "I did not order that" | Person and time on each movement; audit log for products, orders, people and sign-ins | `test_catalogue_pages.py` |
| Information disclosure | Script in a product name | Escaped templates, `json_script` for chart data, a content security policy without inline scripts | `test_catalogue_pages.py` |
| Information disclosure | Formula in an exported file | Cells that start a formula are written as text | `test_importing.py` |
| Denial of service | A huge import | 5,000 rows and 5 MB at most, and an Excel file may not unpack to more than 50 MB | `test_robustness.py` |
| Denial of service | Too many API requests | Limit per token | `test_api.py` |
| Elevation of privilege | A viewer posts to the address of a form | Every view and API route names the right it needs, checked on the server | `test_access.py` |

### The assistant

A language model can be wrong, and a product name can contain text that tries to give it orders. That is
why the assistant has no function that writes. The arguments it chooses are validated, the number of
steps is limited, and a sentence with a number that is not in the data is replaced by the summary of the
function. The model runs on the same computer unless you configure a cloud provider; in that case the
question and the rows of the answer are sent to it.

### Containers

The images run as a user without rights, without Linux capabilities and without the right to gain new
ones. Base images are pinned by digest.

## Automatic checks

Each push runs Ruff with its security rules, `pip-audit`, `pnpm audit`, gitleaks on the whole history,
Trivy on the image, Hadolint and `manage.py check --deploy`.

Two advisories are ignored because no fixed release exists and the affected code is not used here:

| Advisory | Package | Why it does not apply |
|---|---|---|
| CVE-2026-92786 | LightGBM | It concerns loading a model file from an untrusted source. StockPilot trains its model in memory and never loads one. |
| CVE-2026-137940 | Pillow | It concerns `ImageMath` expressions, which are never used. |

## History audit

The whole history was scanned with gitleaks on 28 December 2026: no secret was found. The passwords in
the repository belong to the demo company and are meant to be public.
