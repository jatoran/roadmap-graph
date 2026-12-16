---
name: roadmap
description: Plan, track and update project roadmaps kept as dependency graphs with the `roadmap` command (roadmap-graph). Use to see what is next, blocked, waiting on someone or undecided in a project that has a roadmap; to record progress, decisions and recurring upkeep in it; to start a roadmap for a project with parallel lanes, dependencies, decisions or asks of other people; or to list and read every registered roadmap ("my roadmaps", "portfolio", "what's next across my projects", "add this to the roadmap").
---

# Roadmaps as dependency graphs

A roadmap is a folder of JSON nodes (work, asks of other people, decisions, milestones, recurring items) with typed dependencies; the `roadmap` command computes every node's state, verifies every edit against the whole graph, and regenerates the views.
Each roadmap lives in, and is committed with, its own project; the catalog (`~/.agent-shared/roadmaps/catalog.json`) knows where every one is.
`roadmap guide` prints the full reference: read it the first time you change a roadmap in a session.

```bash
roadmap                      # overview of the roadmap here (nearest one at or above the working folder)
roadmap --at <name> ready    # any registered roadmap, from anywhere; --at also takes a folder
roadmap catalog              # every registered roadmap, with live counts
roadmap portfolio            # in progress, recurring due and next up, across all of them
roadmap guide                # every concept, command and rule
```

If `roadmap` is missing: `uv tool install git+https://github.com/jatoran/roadmap-graph` (or `uv tool install --editable <clone>` to run a local checkout).

## Starting a session in a project with a roadmap

Run `roadmap` before doing anything else in the project, whatever the task.
Its "Settled in the last 7 days" lists what closed since the last session: decisions with the option chosen (or "none of the options") and the owner's words, work and asks done with their evidence, nodes dropped.
Answers often arrive while no session is running here (the owner may answer through another tool that writes them into this roadmap and commits them), so this block is how a new session learns of them.
Read each one before planning, and act on its answer, not on what the node said before; when an answer contradicts the option recorded, follow the answer and raise it with the owner.

## Reading: coarse to fine

1. `roadmap` (one screen, with what settled this week) or `views/INDEX.md` (one line per node, without running anything).
2. `roadmap ready`: work in progress, recurring items due, then what can start, ranked by priority and by how much each unblocks.
3. `roadmap lane <lane>`, `family <family>`, `decisions`, `waiting --who <party>`, `dead`.
4. `roadmap show <ID>` for one node with its notes; `path <ID>` for what blocks it; `impact <ID>` for what waits on it.

Add `--json` before the command for structured output.
Read only as deep as the task needs; never load every node file.

## Changing: always through the command

- Every edit (`add`, `set`, `needs`, `when`, `start`, `done`, `drop`, `reopen`, `decide`, `option`, `rename`, `note`, `define`, `configure`) is verified first and writes nothing if it would add an error; on success it rewrites the node files and the views.
- Read the warnings an edit prints about the nodes it touched, and fix what you can: a missing `done_when`, oversized notes, a stranded dependent.
- Never edit `views/`; never delete a node (drop it with `--reason`, and `--replaced-by` when something supersedes it).
- `done` needs `--evidence` naming where the result can be checked: a commit, a file, a report, a URL.
- Give new work a `done_when` that says what finished means.
- Notes (`roadmap note <ID> "..."`) hold current state, decisions and constraints; logs, receipts and measurements go in the owning project, linked from the notes.
- After changing a roadmap, run `roadmap check`, then commit the node files, notes and regenerated views in that roadmap's repository, following its Git rules.

## Rules that keep it useful

- **Priority:** set `P2` to `P4` freely; `P1` is the owner's call.
  Propose a `P1` in a note and say so in your reply.
- **Asks and decisions:** an ask names who must act (`--who`); a decision names its options, and `decide` is recorded only from the owner's (or the named decider's) actual answer.
  When that answer is none of the options, record it as such (`decide <ID> --other --answer "<their words>"`); never pick the nearest option for them.
  A question for the owner lives in the roadmap once, as an ask or a decision; do not repeat it in other places.
- **What is not a node:** an owner to-do outside any roadmap's work (an errand, a loose follow-up, an idea) belongs in the owner's own task list, not in a roadmap; never copy the same item into both.
- **Recurring items** (`--kind recurring --every 1w --due <date>`) are for upkeep someone must be reminded of; `done` records one occurrence and schedules the next.
  Anything a machine runs on a schedule belongs in that system, not the roadmap.
- **Links between roadmaps** (`needs +<name>:<ID>`) are for real cross-project dependencies only, and stay rare.
- **One source of truth:** a node points at the system doing the work (`project`, `refs`) and never copies its status; do not mirror tickets, jobs or campaign steps as nodes.

## Starting a roadmap

Start one when a project has parallel lanes, real dependencies, decisions that open or close branches, or steps that wait on other people; a short linear list does not need one.

```bash
roadmap init <project>/roadmap --name <kebab-name> --title "..." --owner "..." --purpose "..." [--timezone Europe/London]
roadmap define lane <key> --title "..." --summary "..."      # one per parallel branch of the work
roadmap add --prefix W --lane <key> --title "..." --summary "..." --done-when "..." [--needs W01]
```

`init` registers it in the catalog; `roadmap register <folder> --name <name>` adds a roadmap that already exists.
Prefixes: `W` work, `A` asks, `Q` decisions, `M` milestones, `R` recurring items.
