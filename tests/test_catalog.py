"""Tests across roadmaps: settings, init, the catalog, finding a roadmap, links between roadmaps, portfolio, check --all.

Run from the repository root: uv run python -m unittest discover -s tests
"""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from support import REGISTRY, TODAY, Workspace, node, recurring

from roadmap_graph import graph
from roadmap_graph.catalog import Catalog, CatalogError
from roadmap_graph.cli import LocateError, locate
from roadmap_graph.model import load


def registry(title: str, **extra) -> dict:
    return {**REGISTRY, "title": title, **extra}


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.ws = Workspace()
        self.fx = self.ws.roadmap("proj", [node("OS1", done_when="Done.")], registry("Project plan"))

    def tearDown(self):
        self.ws.close()

    def test_title_shows_in_every_view(self):
        _, out, _ = self.fx.cli("overview")
        self.assertTrue(out.startswith("Project plan: 1 nodes in 2 lanes; states as of 2026-10-24 (America/New_York)"), out)
        self.fx.render()
        self.assertTrue((self.fx.base / "views" / "INDEX.md").read_text(encoding="utf-8").startswith("# Project plan index"))
        page = (self.fx.base / "views" / "roadmap.html").read_text(encoding="utf-8")
        self.assertIn("<title>Project plan</title>", page)
        self.assertIn('"store":"roadmap-graph:project-plan:"', page)

    def test_settings_are_validated_and_configurable(self):
        self.fx.base.joinpath("registry.json").write_text(json.dumps(registry("X", timezone="Mars/Olympus", schema="old:1")),
                                                          encoding="utf-8")
        messages = [i.message for i in self.fx.errors()]
        self.assertIn('schema must be "roadmap-graph:1"', messages)
        self.assertTrue(any("timezone 'Mars/Olympus' is not a known time zone" in m for m in messages))
        self.fx.base.joinpath("registry.json").write_text(json.dumps(registry("X")), encoding="utf-8")
        code, out, err = self.fx.cli("configure", "title=Renamed plan", "timezone=Europe/Berlin")
        self.assertEqual(code, 0, err)
        rm = self.fx.load()
        self.assertEqual((rm.title, rm.timezone), ("Renamed plan", "Europe/Berlin"))
        code, _, err = self.fx.cli("configure", "timezone=Nowhere/Land")
        self.assertEqual(code, 1)
        self.assertIn("not a known time zone", err)
        self.assertEqual(self.fx.cli("configure", "colour=red")[0], 1)

    def test_refs_are_relative_to_refs_root(self):
        self.fx.write(node("OS1", done_when="Done.", refs=["docs/guide.md"]))
        self.assertFalse([i for i in self.fx.issues() if "does not exist" in i.message])
        self.fx.base.joinpath("registry.json").write_text(json.dumps(registry("X", refs_root=".")), encoding="utf-8")
        self.assertTrue([i for i in self.fx.issues() if "docs/guide.md does not exist" in i.message])


class InitAndCatalogTests(unittest.TestCase):
    def setUp(self):
        self.ws = Workspace()

    def tearDown(self):
        self.ws.close()

    def test_init_creates_a_clean_registered_roadmap(self):
        folder = self.ws.root / "home" / "roadmap"
        code, out, err = self.ws.cli("init", str(folder), "--name", "home", "--title", "Home projects",
                                     "--owner", "Alex", "--purpose", "House and garden", "--timezone", "America/New_York")
        self.assertEqual(code, 0, err)
        self.assertTrue((folder / "nodes" / ".gitkeep").exists())
        self.assertIn(".logs/", (folder / ".gitignore").read_text(encoding="utf-8"))
        entry = self.ws.catalog().get("home")
        self.assertEqual((entry["title"], entry["owner"], entry["purpose"], entry["status"]),
                         ("Home projects", "Alex", "House and garden", "active"))
        self.assertEqual(Path(entry["path"]), folder.resolve())
        code, out, err = self.ws.cli("--at", "home", "check")
        self.assertEqual(code, 0, out + err)
        code, out, err = self.ws.cli("--at", "home", "add", "--prefix", "R", "--lane", "main", "--title", "Change the filter",
                                     "--summary", "The furnace filter.", "--every", "3m", "--due", "2026-11-01",
                                     "--done-when", "A new filter is in.")
        self.assertEqual(code, 0, err)
        self.assertIn("added R01", out)
        self.assertEqual(self.ws.cli("init", str(folder), "--name", "home2", "--title", "Again")[0], 1)   # already a roadmap
        self.assertEqual(self.ws.cli("init", str(self.ws.root / "other"), "--name", "home", "--title", "Dup")[0], 1)
        self.assertFalse((self.ws.root / "other").exists())                                             # refused before writing

    def test_register_update_archive_and_unregister(self):
        a = self.ws.roadmap("alpha", [node("OS1", done_when="Done.")], registry("Alpha plan"))
        code, out, err = self.ws.cli("register", str(a.base), "--name", "alpha", "--purpose", "The alpha project")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.ws.catalog().get("alpha")["title"], "Alpha plan")                         # from the roadmap
        self.assertEqual(self.ws.cli("register", str(a.base), "--name", "alpha")[0], 1)                  # taken
        self.assertEqual(self.ws.cli("register", str(a.base), "--name", "beta")[0], 1)                   # folder already registered
        self.assertEqual(self.ws.cli("register", str(self.ws.root), "--name", "nope")[0], 1)              # not a roadmap
        code, _, err = self.ws.cli("register", str(a.base), "--name", "alpha", "--update", "--status", "archived")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.ws.catalog().get("alpha")["purpose"], "The alpha project")                 # kept
        self.assertEqual(self.ws.catalog().active(), [])
        _, out, _ = self.ws.cli("catalog")
        self.assertIn("alpha: Alpha plan [archived]", out)
        self.assertEqual(self.ws.cli("unregister", "alpha")[0], 0)
        self.assertIsNone(self.ws.catalog().get("alpha"))
        self.assertTrue(a.base.exists())
        readme = self.ws.catalog_path.parent / "README.md"
        self.assertTrue(readme.exists())
        self.assertTrue((self.ws.catalog_path.parent / ".logs" / "roadmap.jsonl").exists())

    def test_a_broken_catalog_is_reported_not_overwritten(self):
        self.ws.catalog_path.parent.mkdir(parents=True)
        self.ws.catalog_path.write_text("{not json", encoding="utf-8")
        with self.assertRaises(CatalogError):
            Catalog.load(self.ws.catalog_path)
        code, _, err = self.ws.cli("catalog")
        self.assertEqual(code, 1)
        self.assertIn("catalog not read", err)
        self.assertEqual(self.ws.catalog_path.read_text(encoding="utf-8"), "{not json")

    def test_finding_the_roadmap(self):
        a = self.ws.roadmap("alpha", [node("OS1", done_when="Done.")], registry("Alpha plan"))
        self.ws.cli("register", str(a.base), "--name", "alpha")
        catalog = self.ws.catalog()
        self.assertEqual(locate(None, catalog, cwd=a.base / "nodes"), a.base.resolve())      # inside it
        self.assertEqual(locate(None, catalog, cwd=a.project / "docs"), a.base.resolve())    # in its project
        self.assertEqual(locate("alpha", catalog, cwd=self.ws.root), a.base.resolve())       # by name
        self.assertEqual(locate(str(a.project), catalog, cwd=self.ws.root), a.base.resolve())  # by project folder
        with self.assertRaises(LocateError):
            locate(None, catalog, cwd=self.ws.root)
        with self.assertRaises(LocateError):
            locate("ghost", catalog, cwd=self.ws.root)
        code, out, err = self.ws.cli("overview", cwd=a.project / "docs")
        self.assertEqual(code, 0, err)
        self.assertIn("Alpha plan (alpha):", out)
        code, _, err = self.ws.cli("overview", cwd=self.ws.root)
        self.assertEqual(code, 2)
        self.assertIn("no roadmap here", err)

    def test_guide_prints_without_a_roadmap(self):
        code, out, err = self.ws.cli("guide", cwd=self.ws.root)
        self.assertEqual(code, 0, err)
        self.assertIn("# Roadmap guide", out)


class LinkTests(unittest.TestCase):
    """B's node needs A's: `alpha:OS1`."""

    def setUp(self):
        self.ws = Workspace()
        self.a = self.ws.roadmap("alpha", [node("OS1", done_when="Done."), node("OS2", needs=["OS1"], done_when="Done.")],
                                 registry("Alpha plan"))
        self.b = self.ws.roadmap("beta", [node("OS1", needs=["alpha:OS2"], done_when="Done.")], registry("Beta plan"))
        for fx in (self.a, self.b):
            self.assertEqual(self.ws.cli("register", str(fx.base), "--name", fx.name)[0], 0)

    def tearDown(self):
        self.ws.close()

    def state(self, fx, node_id):
        return fx.context().state(node_id)

    def test_a_link_waits_until_the_other_node_is_done(self):
        self.assertEqual(self.state(self.b, "OS1"), "waiting")
        self.assertEqual(self.b.context().info["OS1"].unmet, ["alpha:OS2"])
        _, out, _ = self.b.cli("show", "OS1")
        self.assertIn("needs: alpha:OS2 Title OS2 [blocked]", out)
        self.assertEqual(self.a.cli("done", "OS1", "--evidence", "x")[0], 0)
        self.assertEqual(self.a.cli("done", "OS2", "--evidence", "y")[0], 0)
        self.assertEqual(self.state(self.b, "OS1"), "ready")
        self.assertEqual(self.b.errors(views=False), [])

    def test_a_dropped_link_strands_and_says_why(self):
        self.assertEqual(self.a.cli("drop", "OS2", "--reason", "not needed")[0], 0)
        self.assertEqual(self.state(self.b, "OS1"), "stranded")
        warnings = [i.message for i in self.b.issues() if i.where == "OS1"]
        self.assertTrue(any("stranded: needs alpha:OS2, which will never happen (dropped 2026-10-24: not needed)" in w
                            for w in warnings), warnings)

    def test_unresolvable_links_warn_and_wait_but_never_block_edits(self):
        self.b.write(node("OS1", needs=["alpha:OS99", "gamma:OS1"], done_when="Done."))
        self.assertEqual(self.state(self.b, "OS1"), "waiting")
        warnings = [i.message for i in self.b.issues() if i.level == "warning" and i.where == "OS1"]
        self.assertTrue(any("needs alpha:OS99, which cannot be resolved: alpha has no node OS99" in w for w in warnings))
        self.assertTrue(any("needs gamma:OS1, which cannot be resolved: no roadmap named gamma" in w for w in warnings))
        self.assertEqual(self.b.errors(), [])
        code, _, err = self.b.cli("set", "OS1", "title=Still editable")
        self.assertEqual(code, 0, err)
        self.assertIn("WARNING OS1: needs alpha:OS99", err)

    def test_malformed_self_and_recurring_links(self):
        self.b.write(node("OS1", needs=["alpha:os2"], done_when="Done."))
        self.assertTrue(any("a need on another roadmap is <name>:<ID>" in i.message for i in self.b.errors()))
        self.b.write(node("OS1", needs=["beta:OS2"], done_when="Done."))
        self.b.write(node("OS2", done_when="Done."))
        self.assertTrue(any("names this roadmap itself: write OS2" in i.message for i in self.b.issues()))
        self.a.write(recurring("RC1"))
        self.b.write(node("OS1", needs=["alpha:RC1"], done_when="Done."))
        self.assertTrue(any("a recurring item in another roadmap" in i.message for i in self.b.issues()))

    def test_links_that_loop_between_roadmaps_are_reported(self):
        self.a.write(node("OS2", needs=["OS1", "beta:OS1"], done_when="Done."))
        self.assertEqual(self.state(self.b, "OS1"), "waiting")
        warnings = [i.message for i in self.b.issues() if i.where == "OS1"]
        self.assertTrue(any("a loop" in w for w in warnings), warnings)

    def test_views_carry_the_link(self):
        self.b.render()
        page = (self.b.base / "views" / "roadmap.html").read_text(encoding="utf-8")
        self.assertIn('"alpha:OS2":{"title":"Title OS2","state":"blocked"', page)
        self.assertIn("../../alpha/roadmap/views/roadmap.html#OS2", page)
        _, out, _ = self.b.cli("path", "OS1")
        self.assertIn("alpha:OS2 Title OS2 [blocked]", out)
        data = json.loads(self.b.cli("--json", "show", "OS1")[1])[0]
        self.assertEqual(data["unmet"], ["alpha:OS2"])
        self.assertEqual(self.b.errors(views=True), [])


class PortfolioTests(unittest.TestCase):
    def setUp(self):
        self.ws = Workspace()
        self.a = self.ws.roadmap("alpha", [node("OS1", done_when="Done.", priority="P1"), node("OS2", needs=["OS1"], done_when="Done."),
                                           node("S1", kind="ask"), recurring("RC1")], registry("Alpha plan"))
        self.b = self.ws.roadmap("beta", [node("OS1", done_when="Done.")], registry("Beta plan"))
        for fx in (self.a, self.b):
            self.ws.cli("register", str(fx.base), "--name", fx.name)

    def tearDown(self):
        self.ws.close()

    def test_catalog_and_portfolio_read_each_roadmap_live(self):
        code, out, err = self.ws.cli("catalog", cwd=self.ws.root)
        self.assertEqual(code, 0, err)
        self.assertIn("alpha: Alpha plan [active]", out)
        self.assertIn("4 nodes, 4 open: 0 active, 2 can start, 1 recurring due, 0 stranded", out)
        code, out, err = self.ws.cli("portfolio", cwd=self.ws.root)
        self.assertEqual(code, 0, err)
        self.assertIn("## alpha: Alpha plan", out)
        self.assertIn("Recurring, due now:\n  RC1", out)
        self.assertIn("OS1    Title OS1  [core] | P1 | unblocks 1", out)
        self.assertIn("asks waiting: sam 1", out)
        data = json.loads(self.ws.cli("--json", "portfolio")[1])
        self.assertEqual([r["name"] for r in data], ["alpha", "beta"])
        self.assertEqual(data[0]["next_up"][0]["id"], "OS1")

    def test_check_all(self):
        self.a.render()
        self.b.render()
        code, out, err = self.ws.cli("check", "--all", cwd=self.ws.root)
        self.assertEqual(code, 0, out + err)
        self.assertIn("alpha: 4 nodes, 0 error(s)", out)
        self.b.write(node("OS2", needs=["OS404"]))
        code, out, _ = self.ws.cli("check", "--all", cwd=self.ws.root)
        self.assertEqual(code, 1)
        self.assertIn("ERROR   OS2: needs unknown node OS404", out)
        self.ws.cli("register", str(self.b.base), "--name", "beta", "--update", "--status", "archived")
        self.assertEqual(self.ws.cli("check", "--all", cwd=self.ws.root)[0], 0)


if __name__ == "__main__":
    unittest.main()
