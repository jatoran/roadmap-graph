# Verified edits

Code: `edit.py` (`Session`), `cli.py` (`_edit`), `check.py`.

## Contract

- Every edit command builds a `Session` over a deep copy of the nodes and registry, applies the change, and calls `commit`.
- `commit` verifies the whole trial roadmap and compares its errors with those of the roadmap as loaded: any error the edit would add refuses it with exit code 1, and nothing is written.
  Errors that already existed never block an edit, so a broken roadmap can be repaired one edit at a time.
- On success it writes the registry (if changed), the changed node files in canonical form, note files and moves, then regenerates the views; when errors that predate the edit remain, the views are left alone and the command says so.
- After writing, the command prints the verifier's warnings about the nodes and notes it touched, the nodes it newly stranded, and a note when new work has no `done_when`.

## Dates

- Every node records `created_on` and `updated_on`; `add` sets `created_on` to today unless `--created-on` gives an earlier date.
- `commit` stamps `updated_on` with today's date on every node the edit really changed, except nodes changed only by an id rewrite (`rename`) and nodes whose `updated_on` the edit set itself (backdating).
- Records carry their own dates (`done.on`, `dropped.on`, `decided_on`, `sent_on`, `last_done.on`); commands take `--on` and `set` corrects them.
- "Today" is the date in the roadmap's time zone (`clock.today`), or `--today`.

## Notable edits

- `decide` replaces any earlier choice and answer; `decide <ID> --other --answer "..."` records a decision with options as none of them, with the answer saying what was decided, and refuses without an answer, with an option, or on a decision without options.
- `drop --replaced-by X` rewires every live dependent to need `X` instead, with a dated note on each, so a supersession strands nothing.
- `rename` rewrites every reference inside the roadmap and moves the old file to `.trash/`; references elsewhere, including other roadmaps' links, need a search.
- `done` on a recurring item records the occurrence and moves `due` on ([recurring.md](recurring.md)); `reopen` undoes it.
- `configure` sets `title`, `timezone` or `refs_root`; `define` adds vocabulary; both go through the same verification.
