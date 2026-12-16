# roadmap-graph

roadmap-graph is a command-line tool that keeps a project's plan as a dependency graph in plain files.
Coding agents like Claude Code and Codex read and edit the plan through one command, `roadmap`, and it generates a page for people to look at.

![An example plan: three lanes of work, with a decision that opens one branch or the other](docs/images/flow.png)

I built it to give agents a clean, future-proof way to track tasks, blockers and the decisions they need from me, without using up their context, and to give me a good overview of all of it.

## What it does

A plan is a folder with one small JSON file for each piece of work, request to someone else, decision, milestone or recurring chore.
You or your agent say what needs what, and the tool works out the rest.

**What can start now.** Whether something is ready, blocked or waiting is worked out from the graph each time, never typed in, so it cannot go stale.

```
$ roadmap ready
## In progress (2)
W02    active           Shopping list  [app] | P1 via M01 | unblocks 3
A01    active           Sam: a logo and an app icon  [launch] | P1 via M01 | unblocks 2 | asks sam

## Can start now (1), ranked by priority (its own, or inherited from open work that waits on it), then by how many open nodes wait on it
Q01    open             Where does it run?  [infra] | P1 via M01 | unblocks 6
```

**What a decision changes.** Work can belong to one answer of a decision, and you see what each answer opens and closes before you choose.

```
$ roadmap decisions
Q01    open             Where does it run?  [infra] | P1 via M01
       question: Rent a server, or use a managed platform?
       - server: Rent a server  -> turns on W04, W05; closes W06
       - managed: Use a managed platform  -> turns on W06; closes W04, W05
```

**Edits that would break the plan are refused.** Every change is checked against the whole plan first, and nothing is written if it would add an error.

```
$ roadmap needs W01 +M01
refused, nothing written:
ERROR   M01: dependency cycle: M01 -> W07 -> W02 -> W01 -> M01
```

Those are from [`examples/web-app-launch`](examples/web-app-launch), which you can try from a clone: `roadmap --at examples/web-app-launch`.

## Install

```bash
uv tool install git+https://github.com/jatoran/roadmap-graph
```

`pipx install git+https://github.com/jatoran/roadmap-graph` works too.
It needs Python 3.10 or newer and nothing outside the standard library (plus `tzdata` on Windows).

To teach Claude Code and Codex to use it, clone this repository and run `python scripts/install_skill.py`, which copies the skill in `skill/` to where each of them looks.

## Start a plan

```bash
cd my-project
roadmap init roadmap --name my-project --title "My project"
roadmap add --prefix W --lane main --title "First step" --summary "What it delivers." --done-when "How we know it is finished."
roadmap            # the overview
roadmap ready      # what to do next
roadmap guide      # every concept and command
```

The plan lives in your project and is committed with it.
Open `roadmap/views/roadmap.html` in a browser for the page in the picture; every edit regenerates it.

If you keep plans in several projects, `roadmap catalog` lists them all, `roadmap portfolio` shows what is in progress and next in each, and an item in one plan can wait on an item in another.

## What it isn't

It is a command over local files.
There is no server, no syncing between machines beyond what Git does, and no comments, notifications or team features.
It suits a project with parallel tracks of work, real dependencies and open decisions; for a short to-do list it is too much.

## Working on it

| Path | What it is |
|---|---|
| `src/roadmap_graph/` | the package; [docs/design/00_OVERVIEW.md](docs/design/00_OVERVIEW.md) maps its modules |
| `src/roadmap_graph/guide.md` | what `roadmap guide` prints: the reference for anyone using a roadmap |
| `docs/design/` | how it works and why |
| `skill/` | the agent skill (`SKILL.md`, and `agents/openai.yaml` for Codex) |
| `examples/` | an example plan |
| `tests/` | `uv run python -m unittest discover -s tests` |

- `uv tool install --editable <path-to-clone>` runs your checkout, so a change there reaches every roadmap at once.
- The tests use temporary roadmaps and a temporary catalog (`ROADMAP_CATALOG`), never a real one.
- After a change that alters the generated views, `roadmap check --all` reports every registered roadmap whose views are out of date until `roadmap render` runs there.
- A change to the file format bumps the schema version (`model.SCHEMA`) and ships with a migration command.
- Rules that belong to one machine, such as how its owner answers decisions, go in `~/.agent-shared/roadmaps/skill-local.md` (or the file `ROADMAP_SKILL_LOCAL` names), and the skill installer appends them to the installed skill.

## License

[MIT](LICENSE)
