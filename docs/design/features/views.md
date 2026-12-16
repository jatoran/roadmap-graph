# Views

Code: `views.py`, `html_view.py`, `markdown.py`, `render.py`.

## Levels of detail

Agents read from coarse to fine, each level a bounded amount of text:

| Level | Source |
|---|---|
| One screen | `overview`: lanes with counts and the first startable ids, what settled in the last 7 days, the ranked next eight, recurring items due, open decisions, asks by party |
| Every node, one line | `views/INDEX.md` (generated): stranded, next fifteen, recurring, decisions, asks, then each lane's open nodes and closed ids |
| A slice | `lane`, `family`, `list` with filters, `ready`, `decisions`, `waiting`, `dead`, `search` |
| One chain | `path` (unmet needs, upward), `impact` (open dependents, downward) |
| One node | `show`: every field, needs and dependents with states, rank, dates, notes |

`--json` gives the same data for programs: each node with its computed state, unmet needs, effective priority, unblocked count, finish date and recurring window.
`views.Context` holds the computed states and ranks every view shares.

## Settled recently

The overview's "Settled in the last 7 days" (`views.settled_recently`, `SETTLED_DAYS`) is how a session starting in a project learns what changed since the last one, including answers written into the roadmap from outside a session (another tool may apply the owner's answers and commit them).

- Entries: decisions made (`decided_on`; the chosen option's key and label, or "none of the options", the `answer`, `decided_by`), work and asks done (`done.on`, `evidence`), nodes dropped (`dropped.on`, `reason`), recurring occurrences recorded (`last_done.on`, `evidence`).
- The window is the last 7 days, today included, by each node's own recorded date; a milestone has no date of its own and never appears.
- Newest first; the overview shows the first 15 with outcomes shortened to one line, and `--json overview` carries all of them under `settled_recently` (`days`, `nodes` with `id`, `kind`, `what`, `on`, `title`, `outcome`, `by`, `state`).
- INDEX.md leaves it out, so time passing does not make the generated view stale.

## The HTML page

- One self-contained file (`views/roadmap.html`) with the data embedded as JSON and no external requests.
- Three layouts of the same lanes: Board (rows are stages from `graph.steps`, with Done above), Flow (rows are dependency depth from `graph.depth`, decision branches drawn), and List.
- Every page opens in Flow with the link mode "every link"; a different view or link mode lasts while the page is open, and Reset returns the link mode to every link.
- Kinds are shapes and states are colors; filters dim instead of hiding; details open in a drawer.
- Hovering or selecting an item traces its needs and dependents: the chain's items and links are drawn strongly and on top, and every other item and every link the link mode shows stays, faded, so the graph keeps its shape.
- Closed items carry their dates: `done.on`, `decided_on`, `dropped.on`, and a recurring item's `last_done.on`; the drawer, `show` and `--json` show them.
- Notes render through `markdown.to_html`, which escapes raw HTML.
- Browser storage holds only which lanes are open (per roadmap) and the theme (shared by every roadmap page); the lane key derives from the roadmap's title, never its catalog name, so registering a roadmap never makes its views stale.

## Staleness

- `render` writes only files whose text changed; every edit renders.
- `check` renders in memory and reports any view that differs from disk as an error, because agents read `INDEX.md` without running anything.
- Views depend on the date and on linked roadmaps, so time passing or another roadmap's edit can make them stale; `render` brings them current.
