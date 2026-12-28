# 1. Django with server-rendered pages

Date: 2026-12-28. Status: accepted.

## Context

StockPilot is used by a small team, often on an old computer in a warehouse and sometimes without
internet. Most screens are tables and forms that show data from one database.

## Options

| Option | For | Against |
|---|---|---|
| Django pages, HTMX and Alpine.js | One codebase, forms and permissions in one place, 39 KB of compressed script on most pages | Rich client state needs care |
| Django API with a React application | Very interactive screens | Two applications, permissions written twice, more to download |
| Django admin with a theme | Fast to build | Shows tables of the database, not the work of the warehouse |

## Decision

Django 5.2, which has long-term support, renders the pages. HTMX replaces parts of a page and Alpine.js holds the small
state of a form. Tailwind CSS, Apache ECharts, the fonts and the icons are bundled at build time, so
no page asks another host for anything.

## Consequences

- The content security policy allows scripts from the application only, without `unsafe-inline` or
  `unsafe-eval`. Alpine.js runs in its CSP build, so logic lives in TypeScript files and never in
  attributes.
- Charts and the camera scanner are separate files, loaded only where they are needed.
- There is no Storybook. `/components/` shows every building block in every state in development,
  and the browser tests scan the real pages with axe.
