# 6. The assistant chooses functions and never writes SQL

Date: 2026-12-28. Status: accepted.

## Context

"What will run out in Fès in the next two weeks?" is faster to ask than to filter. But a language
model can invent numbers, and text inside the data can try to give it orders.

## Options

1. **The model writes SQL.** Answers anything, but one wrong join gives a wrong number that looks
   right, and safety depends on parsing the query.
2. **The model reads documents (retrieval).** Good for text, wrong for sums and dates.
3. **The model chooses among fixed functions.** Fewer questions, but each answer is computed by the
   same tested code as the screens.

## Decision

Option 3, with fourteen functions. They all read and none of them writes, so there is nothing that a
hostile text could make the model do. The arguments are validated like a form. After the answer:

- every number in the sentence must exist in the returned rows; if not, the summary written by the
  function is shown instead;
- an answer given without calling a function may not contain facts;
- the rows are shown under the sentence with links to their pages.

A matcher with fixed phrases answers when no language model is installed.

## Consequences

- Model and matcher are compared on questions that were not used while developing. Results and the
  choice of the model are in [MODELS.md](../MODELS.md).
- A question without a function gets an honest "I did not find a function for this question".
