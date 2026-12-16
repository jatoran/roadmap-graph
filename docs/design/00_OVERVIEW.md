# roadmap-graph overview

roadmap-graph keeps project plans as typed dependency graphs that agents can read at any level of detail and change safely, and that people can browse as a page.
It is one command, `roadmap`, over plain files: each roadmap is a folder owned by its project, and a catalog on the machine lists them all.
`src/roadmap_graph/guide.md` (printed by `roadmap guide`) is the user reference; these documents describe how the system works and what it must keep true.

## Global invariants

- A node's state is computed, never stored: only its lifecycle `status` and its dated records live in its file.
- No edit writes anything that would add a verifier error; errors that already existed never block an unrelated edit.
- Every write is atomic (a temporary sibling renamed over the target), so parallel sessions and indexers never see half a file.
- Node files are canonical JSON (fixed key order, sorted id lists), so diffs and merges stay one-file-per-node and minimal.
- Generated views (`views/INDEX.md`, `views/roadmap.html`) are a pure function of the roadmap, its linked roadmaps and the date; `check` fails when they are stale.
- Nothing reads Git, the network or any other system's status; a roadmap points at other systems (`project`, `refs`) and never copies their state.
- A roadmap belongs to its project; the catalog stores where each roadmap is and never its contents.
- Problems in another roadmap never block an edit here: a link that cannot be resolved is a warning.

## Module map

| Module | Responsibility |
|---|---|
| `model.py` | node schema, settings, loading, canonical form, atomic writes |
| `clock.py` | today's date in a roadmap's time zone |
| `graph.py` | computed states (`Evaluator`, `compute`), dead routes, ranking, traversal |
| `recurrence.py` | cadences, windows and next due dates of recurring items |
| `check.py` | the verifier: every rule, as errors and warnings |
| `edit.py` | verified edits (`Session`), date stamping, the warnings an edit prints |
| `views.py` | text views and `INDEX.md` |
| `html_view.py`, `markdown.py` | the self-contained HTML page and its notes rendering |
| `render.py` | writes the generated views |
| `catalog.py` | the catalog of registered roadmaps |
| `links.py` | needs on nodes in other roadmaps (`Resolver`) |
| `portfolio.py` | the catalog listing, the portfolio and `check --all` |
| `scaffold.py` | `roadmap init` |
| `activity.py` | the JSON-lines activity log |
| `cli.py` | the `roadmap` command: argument parsing, locating the roadmap, dispatch |

## Documents

| Document | Covers |
|---|---|
| [architecture.md](architecture.md) | runtime, process model, storage layout, logging, boundaries |
| [features/graph-model.md](features/graph-model.md) | kinds, states, dead routes and ranking |
| [features/edits.md](features/edits.md) | how an edit is verified, written and stamped |
| [features/recurring.md](features/recurring.md) | recurring items |
| [features/catalog.md](features/catalog.md) | the catalog, finding a roadmap, `init`, `portfolio`, `check --all` |
| [features/links.md](features/links.md) | needs on other roadmaps |
| [features/views.md](features/views.md) | the text views, `INDEX.md` and the HTML page |
