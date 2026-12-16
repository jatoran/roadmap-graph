# The catalog

Code: `catalog.py`, `cli.locate`, `scaffold.py`, `portfolio.py`.

## Purpose

The catalog is the central registry of the roadmaps on one machine.
It makes every roadmap findable by name, reachable by links, and visible in one portfolio, while each roadmap stays in, and is owned and committed by, its own project.

## File

`~/.agent-shared/roadmaps/catalog.json` (or `ROADMAP_CATALOG`):

```json
{
  "schema": "roadmap-graph-catalog:1",
  "roadmaps": {
    "home-renovation": {
      "path": "/work/home-renovation/roadmap",
      "title": "Home renovation",
      "owner": "the home-renovation repository",
      "purpose": "The kitchen, the roof and the permits they wait on",
      "status": "active",
      "registered_on": "2026-10-31"
    }
  }
}
```

- Names are kebab-case and unique; a folder is registered under one name at most.
- It holds no roadmap content: counts and states are read live, so it cannot go stale.
- `status: archived` keeps an entry but leaves it out of `portfolio` and `check --all`.
- An unreadable catalog is reported on stderr and never overwritten; roadmap commands still work without it (links then stay unresolved).
- `catalog.save` writes a `README.md` beside the file the first time, so the folder explains itself.

## Finding a roadmap

`cli.locate` picks the roadmap a command acts on:

1. `--at <name>`: the catalog entry's folder; `--at <folder>`: that folder, or its `roadmap/` subfolder.
2. `ROADMAP_DIR`.
3. The working folder or its nearest parent that is a roadmap folder (`registry.json` and `nodes/`) or holds one named `roadmap`.

Without one, the command exits 2 and names the commands that list, read or create roadmaps.

## Commands

- `init <folder> --name --title [...]`: refuses a non-empty folder or a taken name before writing; writes the registry (default prefixes W, A, Q, M, R; one lane; one party), `nodes/.gitkeep`, `.gitignore` and the views; registers it unless `--no-register`.
- `register <folder> --name [...]`, `--update`, `--status`; `unregister <name>` removes the entry and leaves the folder.
- `catalog`: every entry with live counts; `portfolio`: per active roadmap, what is in progress, recurring and due, and the ranked next five, with open decisions and asks by party; `check --all`: the verifier on every active roadmap, exit 1 on any error.
- Each roadmap in these views is evaluated on its own date (its time zone) unless `--today` fixes one.
