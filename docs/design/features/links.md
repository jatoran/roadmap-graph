# Links between roadmaps

Code: `links.py` (`Resolver`, `attach`), `graph.External`, `graph.Evaluator.evaluate`, `check._check_links`.

## Contract

- A need may be `<name>:<ID>` (`model.EXTERNAL_RE`), naming a node in the roadmap registered as `<name>`.
- The linked node's state, evaluated on the same date in its own roadmap, decides the need:
  - `done` or `decided` meets it;
  - `dropped` or `not-taken` strands the dependent (covering never applies across roadmaps), with the reason from the other roadmap;
  - anything else, an unresolvable link included, leaves the dependent `waiting`, like an ask.
- A malformed link is an error; every other link problem is a warning: no catalog entry, a folder that is not a roadmap, a missing node, a link to the roadmap itself, a link to a recurring item, a done node whose link is open, and a loop of links between roadmaps.
- Links are deliberately rare: one per real cross-project dependency, never a mirror of another roadmap.

## Resolution

- The CLI attaches a `Resolver` to the roadmap (`links.attach`) with the catalog and the date; edit sessions and trial computations reuse it (`graph.scratch`).
- The resolver loads each named roadmap once and evaluates only the linked node and what it depends on (`graph.Evaluator.info`), sharing itself so the other roadmap's own links resolve too.
- A link requested again while it is being resolved is a loop: the inner request comes back unresolved and the resolver records the link in `loops`, which `check` reports.
- Results are cached for the life of the command.

## Effects elsewhere

- Ranking, depth, cycles and dependents consider local edges only; another roadmap's node never inherits priority from this one.
- `show`, `path` and the lines of the text views print the linked node's title and state; `path` does not descend into another roadmap.
- The HTML page lists every linked node's title and state and links to its node on the other roadmap's page (`external` in the payload).
- Views include linked states, so a change in another roadmap can make this roadmap's views stale until `render`, like a date passing.
- `rename` does not rewrite links in other roadmaps.
