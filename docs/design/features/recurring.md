# Recurring items

Code: `recurrence.py`, `graph.Evaluator.evaluate`, `edit.Session._occurrence_done`, `check._check_recurring`.

## Model

- A `recurring` node is upkeep on a cadence that someone has to be reminded of; work a machine runs on a schedule belongs in that machine's scheduler, not here.
- Fields: `every` (`<n><d|w|m|y>`, required), `due` (the next occurrence, required), `lead` (`<n><d|w>`, optional), `last_done` (`{"on", "due", "evidence"}`), and no status except `dropped`.
- The window opens `lead` days before `due`; the default is half the shortest period, at most seven days, so a daily item opens on its day and a weekly one three days early.
  A lead as long as a period is an error, because each occurrence would open before the last was due.

## States

- Unmet needs, pending decisions and dead routes apply as for any node: a recurring item may need set-up work.
- Otherwise: `scheduled` before the window opens (or before `not_before`), `due` from then on, including past the due date.
- There is no overdue or at-risk state: a past `due` is shown as a date.

## Completing an occurrence

- `done` is accepted only in the `due` state, so repeating it cannot skip an occurrence; `--early` accepts a scheduled one.
- It records `last_done` and sets `due` to the first date one or more whole periods after the old due date that is also after the completion date: a late completion skips the missed occurrences instead of piling them up.
- Month and year steps keep the day of month, clamp to a shorter month's last day, and keep a month-end date on month ends (Jan 31, Feb 28, Mar 31).
- `reopen` restores `due` from `last_done.due` and removes `last_done`; only the latest completion is on the node, and the history lives wherever `evidence` points.

## Rules

- Nothing may need a recurring item (it never finishes): an error locally, a warning across roadmaps.
- A live recurring item without `done_when` (what finishes one occurrence) is a warning.
- Views list due items in their own section, earliest due first, because ranking by unblocked work would always bury them.
