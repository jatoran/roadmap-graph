# Architecture

## Runtime

- One command-line program, `roadmap` (`roadmap_graph.cli:main`), installed with `uv tool install --editable`; `python -m roadmap_graph` is the same program.
- Python 3.10 or newer, standard library only; `tzdata` supplies zone data on Windows, and `clock.py` still knows the main US zones without it.
- Each invocation is a short-lived process: it loads the roadmap from disk, computes what it needs, writes, logs one activity record and exits.
  There is no server, cache or lock; several sessions may run commands on the same roadmap at once.
- Projects that predate the package may keep a wrapper script that runs `roadmap --at <its folder>`.

## Storage

| Location | Owner | Contents |
|---|---|---|
| `<roadmap>/registry.json` | the project | `schema`, settings (`title`, `timezone`, `refs_root`) and vocabulary (prefixes, lanes, families, tags, parties) |
| `<roadmap>/nodes/<ID>.json` | the project | one node each, canonical JSON |
| `<roadmap>/notes/` | the project | optional Markdown per node, family, lane, and `roadmap.md` |
| `<roadmap>/views/` | generated | `INDEX.md` and `roadmap.html` |
| `<roadmap>/.logs/roadmap.jsonl` | local, ignored by Git | the activity log of commands on that roadmap |
| `~/.agent-shared/roadmaps/catalog.json` | the machine | registered roadmaps: name, folder, title, owner, purpose, status, registration date (`ROADMAP_CATALOG` overrides the path) |
| `~/.agent-shared/roadmaps/.logs/roadmap.jsonl` | local | the activity log of catalog commands |

- Writes go through `model.write_text_atomic`: a temporary sibling, then `os.replace`, retried briefly because Windows refuses a rename while an indexer holds the target.
- `rename` moves a replaced node file to `<roadmap>/.trash/`; nothing is ever deleted.
- The schema is versioned (`roadmap-graph:1` for a registry, `roadmap-graph-catalog:1` for the catalog); a breaking change bumps the version and ships a migration command.

## Logging

- `activity.record` appends one JSON line per command: UTC timestamp, level, component, process id, a run id, the command and its arguments, the roadmap, the date used, the outcome (`ok`, `invalid`, `usage`, `refused`, `crashed`, `output-closed`), files written, error text and duration.
- Commands on a roadmap log to that roadmap's `.logs/`; catalog commands log beside the catalog.
- Each file rolls over at 2 MB, keeping five older generations; a rollover Windows refuses because another process holds the file is retried by the next command.
- A log that cannot be written never fails the command; it says so on stderr.

## Boundaries

- The package never runs Git, never reaches the network, and never reads another system's status.
- It reads other roadmaps only through the catalog, only for links (`links.py`) and the cross-roadmap views (`portfolio.py`), and never writes them.
- A project's own tooling may read a roadmap through `roadmap --json ...` output (`list --all`, `show`, `states`); importing the package's modules from project code couples that code to internals and is avoided.
