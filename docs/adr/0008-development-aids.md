# 8. Review checklists used during development

Date: 2026-12-28. Status: accepted.

## Context

Reviews are more even when they follow a written checklist.

## Decision

| Checklist | Source | Used for |
|---|---|---|
| Web interface guidelines | `vercel-labs/agent-skills`, MIT | Every screen: focus, labels, forms, motion, long text |
| Writing guidelines | `vercel-labs/agent-skills`, MIT | README and documentation |
| axe-core | Deque, MPL 2.0 | Automatic accessibility scan in the browser tests |

The two guideline packages were read completely before use. They hold text only, are installed for
the developer and are not part of the repository. The React packages of the same collection were not
used, because the application has no React.

## Consequences

Findings are fixed in the code. Rules that a program can check are checked by a program: contrast,
colours outside the tokens, wording, accessibility and external requests.
