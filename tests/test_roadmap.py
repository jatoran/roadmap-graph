"""Tests for one roadmap: states, the verifier, edits, views, dates, priority, warnings, recurring items, the log.

Run from the repository root: uv run python -m unittest discover -s tests
"""
from __future__ import annotations

import json
import unittest
from datetime import date, datetime, timezone

from support import MADE, TODAY, Workspace, node, recurring

from roadmap_graph import activity, clock, graph, markdown, recurrence, views
from roadmap_graph.model import NOTES_LIMIT, load


class Base(unittest.TestCase):
    def setUp(self):
        self.ws = Workspace()
        self.fx = self.ws.roadmap("proj", self.nodes_for_test())

    def tearDown(self):
        self.ws.close()

    def nodes_for_test(self) -> list[dict]:
        return [
            node("OS1", status="done", done={"on": "2026-10-01", "evidence": "shipped"}),
            node("OS2", needs=["OS1"]),
            node("OS3", needs=["OS2"]),
            node("S1", kind="ask"),
            node("OS4", needs=["S1"]),
            node("Q1", kind="decision"),
            node("OS5", when=[{"decision": "Q1", "is": ["yes"]}]),
            node("OS6", lane="side", not_before="2026-11-30"),
            node("M1", kind="milestone", needs=["OS1"]),
            node("M2", kind="milestone", needs=["OS2"]),
        ]


class StateTests(Base):
    def states(self, today=TODAY):
        rm = self.fx.load()
        return {k: v.state for k, v in graph.compute(rm, today).items()}

    def test_states(self):
        s = self.states()
        self.assertEqual(s["OS1"], "done")
        self.assertEqual(s["OS2"], "ready")
        self.assertEqual(s["OS3"], "blocked")
        self.assertEqual(s["S1"], "ready")
        self.assertEqual(s["OS4"], "waiting")
        self.assertEqual(s["Q1"], "open")
        self.assertEqual(s["OS5"], "pending-decision")
        self.assertEqual(s["OS6"], "scheduled")
        self.assertEqual(s["M1"], "done")
        self.assertEqual(s["M2"], "blocked")

    def test_the_lazy_evaluator_agrees_with_compute(self):
        rm = self.fx.load()
        evaluator = graph.Evaluator(rm, TODAY)
        self.assertEqual(evaluator.info("OS3").state, "blocked")
        self.assertNotIn("Q1", evaluator.memo)                           # only what OS3 depends on was evaluated
        self.assertEqual({k: v.state for k, v in graph.compute(rm, TODAY).items()}["OS3"], "blocked")

    def test_steps_count_how_far_each_live_node_is_from_moving(self):
        self.fx.write(node("OS7", needs=["OS3", "S1"]))
        steps = graph.steps(graph.compute(self.fx.load(), TODAY))
        for node_id in ("OS2", "S1", "Q1", "OS6"):
            self.assertEqual(steps[node_id], 0, node_id)
        for node_id in ("OS3", "OS4", "OS5", "M2"):
            self.assertEqual(steps[node_id], 1, node_id)
        self.assertEqual(steps["OS7"], 2)
        self.assertIsNone(steps["OS1"])
        self.assertIsNone(steps["M1"])

    def test_scheduled_becomes_ready_on_its_date(self):
        self.assertEqual(self.states(date(2026, 11, 30))["OS6"], "ready")

    def test_branch_not_taken_and_taken(self):
        self.assertEqual(self.fx.cli("decide", "Q1", "no")[0], 0)
        self.assertEqual(self.states()["OS5"], "not-taken")
        self.assertEqual(self.fx.cli("reopen", "Q1")[0], 0)
        self.assertEqual(self.fx.cli("decide", "Q1", "yes")[0], 0)
        self.assertEqual(self.states()["OS5"], "ready")

    def test_needing_a_branch_not_taken_strands_the_node(self):
        self.fx.write(node("OS7", needs=["OS5"]))
        self.fx.cli("decide", "Q1", "no")
        info = graph.compute(self.fx.load(), TODAY)
        self.assertEqual(info["OS7"].state, "stranded")
        self.assertEqual(info["OS7"].dead, ["OS5"])
        self.assertEqual(graph.why_dead(self.fx.load().nodes, "OS5"), "not taken: Q1 chose no")

    def test_needing_both_alternatives_is_covered(self):
        self.fx.write(node("OS8", when=[{"decision": "Q1", "is": ["no"]}]))
        self.fx.write(node("OS7", needs=["OS5", "OS8"]))
        self.fx.cli("decide", "Q1", "no")
        self.assertEqual(self.states()["OS7"], "blocked")

    def test_needing_the_decision_makes_a_conditional_need(self):
        self.fx.write(node("OS7", needs=["OS5", "Q1"]))
        self.assertEqual(self.states()["OS7"], "blocked")
        self.fx.cli("decide", "Q1", "no")
        self.assertEqual(self.states()["OS7"], "ready")
        self.fx.cli("reopen", "Q1")
        self.fx.cli("decide", "Q1", "yes")
        self.assertEqual(self.states()["OS7"], "blocked")

    def test_needing_a_dropped_node_strands_unless_its_replacement_is_needed(self):
        self.fx.write(node("OS2", needs=["OS1"], status="dropped", dropped={"on": "2026-10-20", "reason": "gone"}))
        self.assertEqual(self.states()["OS3"], "stranded")
        self.assertEqual(self.states()["M2"], "stranded")
        self.fx.write(node("OS2", needs=["OS1"], status="dropped",
                           dropped={"on": "2026-10-20", "reason": "gone", "replaced_by": "OS6"}))
        self.fx.write(node("OS3", needs=["OS2", "OS6"]))
        self.assertEqual(self.states()["OS3"], "blocked")

    def test_a_stranded_node_is_live_and_blocks_its_dependents(self):
        self.fx.write(node("OS7", needs=["OS5"]))
        self.fx.write(node("OS8", needs=["OS7"]))
        self.fx.cli("decide", "Q1", "no")
        states = self.states()
        self.assertEqual(states["OS7"], "stranded")
        self.assertEqual(states["OS8"], "blocked")
        self.assertEqual(graph.steps(graph.compute(self.fx.load(), TODAY))["OS7"], 0)

    def test_option_effects_show_what_each_choice_closes_and_strands(self):
        self.fx.write(node("OS7", needs=["OS5"]))
        effects = graph.option_effects(self.fx.load(), TODAY, "Q1")
        self.assertEqual(effects["no"], {"cuts": ["OS5"], "strands": ["OS7"]})
        self.assertEqual(effects["yes"], {"cuts": [], "strands": []})


class CheckTests(Base):
    def messages(self):
        return [i.message for i in self.fx.errors()]

    def test_clean_fixture_and_views(self):
        self.assertEqual(self.fx.errors(), [])
        self.fx.render()
        self.assertEqual(self.fx.errors(views=True), [])

    def test_stale_views_are_errors(self):
        self.fx.render()
        self.fx.write(node("OS9"))
        self.assertTrue(any("out of date: run `roadmap render`" in i.message for i in self.fx.errors(views=True)))

    def test_cycle(self):
        self.fx.write(node("OS1", status="done", done={"on": "2026-10-01", "evidence": "x"}, needs=["OS3"]))
        self.assertTrue(any("cycle" in m for m in self.messages()))

    def test_unknown_need(self):
        self.fx.write(node("OS2", needs=["OS99"]))
        self.assertIn("needs unknown node OS99", self.messages())

    def test_done_with_unmet_need(self):
        self.fx.write(node("OS3", needs=["OS2"], status="done", done={"on": "2026-10-02", "evidence": "x"}))
        self.assertTrue(any("is done but still needs OS2" in m for m in self.messages()))

    def test_a_decided_decision_records_an_option_or_an_answer(self):
        self.fx.write(node("Q1", kind="decision", status="decided", decided_on="2026-10-20"))
        self.assertIn("a decided decision with options records chosen, one of its option keys, "
                      "or, decided as none of them, its answer", self.messages())
        self.fx.write(node("Q1", kind="decision", status="decided", decided_on="2026-10-20", answer="neither"))
        self.assertEqual(self.messages(), [])

    def test_done_requires_evidence(self):
        self.fx.write(node("OS2", needs=["OS1"], status="done", done={"on": "2026-10-02", "evidence": ""}))
        self.assertTrue(any("evidence is required" in m for m in self.messages()))

    def test_decision_chosen_must_be_an_option(self):
        self.fx.write(node("Q1", kind="decision", status="decided", chosen="maybe", decided_on="2026-10-02"))
        self.assertIn("chosen must be one of the decision's option keys", self.messages())

    def test_when_unknown_option(self):
        self.fx.write(node("OS5", when=[{"decision": "Q1", "is": ["perhaps"]}]))
        self.assertTrue(any("does not offer" in m for m in self.messages()))

    def test_prefix_kind_mismatch(self):
        self.fx.write(node("Q2", kind="work"))
        self.assertTrue(any("prefix Q is for decision" in m for m in self.messages()))

    def test_unknown_field_and_lane(self):
        self.fx.write(node("OS2", needs=["OS1"], lane="nowhere", colour="red"))
        msgs = self.messages()
        self.assertTrue(any("not in the registry" in m for m in msgs))
        self.assertTrue(any("'colour' is not allowed" in m for m in msgs))

    def test_noncanonical_file_and_fmt(self):
        n = node("OS2", needs=["OS1"])
        self.fx.write(n, json.dumps(n))
        self.assertTrue(any("canonical" in m for m in self.messages()))
        self.assertEqual(self.fx.cli("fmt")[0], 0)
        self.assertEqual(self.fx.errors(), [])

    def test_orphan_notes(self):
        (self.fx.base / "notes").mkdir()
        (self.fx.base / "notes" / "OS42.md").write_text("# stray\n", encoding="utf-8")
        self.assertTrue(any("does not belong" in i.message for i in self.fx.errors()))

    def test_stranded_node_is_a_warning_that_says_how_to_reconcile(self):
        self.fx.write(node("OS7", needs=["OS5"]))
        self.fx.write(node("Q1", kind="decision", status="decided", chosen="no", decided_on="2026-10-02"))
        warnings = [i for i in self.fx.issues() if i.level == "warning" and i.where == "OS7"]
        self.assertEqual(len(warnings), 1)
        self.assertIn("stranded: needs OS5", warnings[0].message)
        self.assertIn("not taken: Q1 chose no", warnings[0].message)
        self.assertIn("reconcile it", warnings[0].message)
        self.assertEqual(self.fx.errors(), [])

    def test_replaced_by_must_name_a_node(self):
        self.fx.write(node("OS6", lane="side", status="dropped", dropped={"on": "2026-10-20", "reason": "x", "replaced_by": "OS404"}))
        self.assertTrue(any("replaced_by names unknown node OS404" in m for m in self.messages()))

    def test_reference_anchor_warning(self):
        self.fx.write(node("OS2", needs=["OS1"], refs=["docs/guide.md#real-heading-2026", "docs/guide.md#missing", "docs/none.md"]))
        warnings = [i.message for i in self.fx.issues() if i.level == "warning"]
        self.assertTrue(any("docs/guide.md#missing: no heading" in w for w in warnings))
        self.assertTrue(any("docs/none.md does not exist" in w for w in warnings))
        self.assertFalse(any("real-heading-2026" in w for w in warnings))


class EditTests(Base):
    def test_add_with_prefix_and_blocks(self):
        code, out, _ = self.fx.cli("add", "--prefix", "OS", "--lane", "core", "--title", "New", "--summary", "New work.",
                                   "--needs", "OS1", "--blocks", "OS3")
        self.assertEqual(code, 0, out)
        rm = self.fx.load()
        self.assertIn("OS7", rm.nodes)
        self.assertIn("OS7", rm.nodes["OS3"]["needs"])
        self.assertEqual(self.fx.errors(views=True), [])

    def test_refused_edit_writes_nothing(self):
        before = {p.name: p.read_text(encoding="utf-8") for p in (self.fx.base / "nodes").glob("*.json")}
        code, _, err = self.fx.cli("needs", "OS1", "+OS3")
        self.assertEqual(code, 1)
        self.assertIn("refused", err)
        after = {p.name: p.read_text(encoding="utf-8") for p in (self.fx.base / "nodes").glob("*.json")}
        self.assertEqual(before, after)
        self.assertFalse((self.fx.base / "views").exists())

    def test_add_unknown_need_refused(self):
        code, _, err = self.fx.cli("add", "OS50", "--lane", "core", "--title", "X", "--summary", "Y", "--needs", "OS404")
        self.assertEqual(code, 1)
        self.assertIn("unknown node OS404", err)
        self.assertFalse((self.fx.base / "nodes" / "OS50.json").exists())

    def test_preexisting_error_does_not_block_other_edits(self):
        self.fx.write(node("OS3", needs=["OS404"]))
        code, out, err = self.fx.cli("set", "OS2", "title=Renamed title")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.fx.load().nodes["OS2"]["title"], "Renamed title")

    def test_rename_rewrites_references_and_moves_notes(self):
        (self.fx.base / "notes").mkdir()
        (self.fx.base / "notes" / "Q1.md").write_text("# Q1\n", encoding="utf-8")
        code, out, err = self.fx.cli("rename", "Q1", "Q7")
        self.assertEqual(code, 0, err)
        rm = self.fx.load()
        self.assertNotIn("Q1", rm.nodes)
        self.assertEqual(rm.nodes["OS5"]["when"][0]["decision"], "Q7")
        self.assertTrue((self.fx.base / "notes" / "Q7.md").exists())
        self.assertTrue((self.fx.base / ".trash" / "Q1.renamed-to-Q7.json").exists())
        self.assertEqual(self.fx.errors(views=True), [])

    def test_done_start_drop_and_status_guard(self):
        self.assertEqual(self.fx.cli("start", "S1")[0], 0)
        self.assertEqual(self.fx.load().nodes["S1"]["sent_on"], TODAY.isoformat())
        self.assertEqual(self.fx.cli("done", "OS2", "--evidence", "merged")[0], 0)
        self.assertEqual(self.fx.cli("drop", "OS6", "--reason", "not needed")[0], 0)
        code, _, err = self.fx.cli("set", "OS3", "status=done")
        self.assertEqual(code, 1)
        self.assertIn("change status with", err)
        self.assertEqual(self.fx.errors(views=True), [])

    def test_drop_with_replacement_rewires_live_dependents_and_notes_it(self):
        code, out, err = self.fx.cli("drop", "OS2", "--reason", "superseded", "--replaced-by", "OS6")
        self.assertEqual(code, 0, err)
        self.assertIn("M2, OS3 now need OS6", out)
        rm = self.fx.load()
        self.assertEqual(rm.nodes["OS2"]["dropped"]["replaced_by"], "OS6")
        self.assertEqual(rm.nodes["OS3"]["needs"], ["OS6"])
        self.assertIn("needs OS2 became OS6", (self.fx.base / "notes" / "OS3.md").read_text(encoding="utf-8"))
        self.assertNotIn("stranded", {v.state for v in graph.compute(rm, TODAY).values()})
        self.assertEqual(self.fx.errors(views=True), [])

    def test_drop_replacement_must_be_alive(self):
        self.fx.cli("decide", "Q1", "no")
        code, _, err = self.fx.cli("drop", "OS2", "--reason", "x", "--replaced-by", "OS5")
        self.assertEqual(code, 1)
        self.assertIn("will never happen either", err)

    def test_an_edit_that_strands_says_so(self):
        self.fx.write(node("OS7", needs=["OS5"]))
        code, _, err = self.fx.cli("decide", "Q1", "no")
        self.assertEqual(code, 0, err)
        self.assertIn("STRANDED OS7: needs OS5", err)
        _, out, _ = self.fx.cli("dead")
        self.assertIn("OS7 Title OS7 [stranded]", out)
        self.assertIn("Q1 Title Q1 chose no", out)

    def test_decide_as_none_of_the_options(self):
        """The decider's answer is none of the listed options: it is recorded as the decision, not forced into one."""
        self.fx.write(node("OS7", needs=["OS5"]))
        code, out, err = self.fx.cli("decide", "Q1", "--other", "--answer", "neither: January 2027", "--by", "alex")
        self.assertEqual(code, 0, err)
        self.assertIn("Q1 decided as none of its options", out)
        q1 = self.fx.load().nodes["Q1"]
        self.assertEqual((q1["status"], q1.get("chosen"), q1["answer"], q1["decided_by"]),
                         ("decided", None, "neither: January 2027", "alex"))
        self.assertEqual(self.fx.errors(views=True), [])
        info = graph.compute(self.fx.load(), TODAY)
        self.assertEqual(info["OS5"].state, "not-taken", "every option's branch is closed")
        self.assertEqual(info["OS7"].state, "stranded")
        self.assertIn("STRANDED OS7: needs OS5", err)
        self.assertEqual(graph.why_dead(self.fx.load().nodes, "OS5"), "not taken: Q1 chose none of its options")
        _, shown, _ = self.fx.cli("show", "Q1")
        self.assertIn("  * none of these: the answer says what was decided", shown)
        self.assertIn("answer: neither: January 2027", shown)
        _, dead, _ = self.fx.cli("dead")
        self.assertIn("Q1 Title Q1 chose none of its options", dead)
        settled = {e["id"]: e for e in views.settled_recently(self.fx.context())}
        self.assertEqual(settled["Q1"]["outcome"], "none of the options; answer: neither: January 2027")

    def test_decide_refuses_an_unclear_record(self):
        for argv, says in ((("decide", "Q1", "--answer", "words only"), "or --other with --answer"),
                           (("decide", "Q1", "--other"), "--other needs --answer"),
                           (("decide", "Q1", "yes", "--other", "--answer", "x"), "an option or --other, not both")):
            code, _, err = self.fx.cli(*argv)
            self.assertEqual(code, 1, argv)
            self.assertIn(says, err, argv)
        self.assertEqual(self.fx.load().nodes["Q1"]["status"], "open")
        self.fx.write(node("Q2", kind="decision", options=[]))
        code, _, err = self.fx.cli("decide", "Q2", "--other", "--answer", "x")
        self.assertEqual(code, 1)
        self.assertIn("has no options; give --answer alone", err)

    def test_deciding_again_replaces_the_choice_and_answer(self):
        self.assertEqual(self.fx.cli("decide", "Q1", "yes", "--answer", "because")[0], 0)
        self.assertEqual(self.fx.cli("decide", "Q1", "--other", "--answer", "something else")[0], 0)
        q1 = self.fx.load().nodes["Q1"]
        self.assertNotIn("chosen", q1)
        self.assertEqual(q1["answer"], "something else")
        self.assertEqual(self.fx.cli("decide", "Q1", "no")[0], 0)
        q1 = self.fx.load().nodes["Q1"]
        self.assertEqual(q1["chosen"], "no")
        self.assertNotIn("answer", q1, "the old answer went with the old choice")

    def test_list_removals_reach_the_command(self):
        code, _, err = self.fx.cli("--today", TODAY.isoformat(), "needs", "OS3", "-OS2", "+OS1")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.fx.load().nodes["OS3"]["needs"], ["OS1"])
        self.assertEqual(self.fx.cli("refs", "OS2", "+projects/x.md#a-b")[0], 0)
        code, _, err = self.fx.cli("refs", "OS2", "-projects/x.md#a-b")
        self.assertEqual(code, 0, err)
        self.assertNotIn("refs", self.fx.load().nodes["OS2"])
        code, _, err = self.fx.cli("when", "OS5", "-Q1")
        self.assertEqual(code, 0, err)
        self.assertNotIn("when", self.fx.load().nodes["OS5"])
        self.assertEqual(self.fx.cli("when", "OS5", "+Q1=yes")[0], 0)
        self.assertEqual(self.fx.cli("when", "OS5", "--clear")[0], 0)
        self.assertNotIn("when", self.fx.load().nodes["OS5"])
        self.assertEqual(self.fx.errors(views=True), [])

    def test_note_and_define(self):
        self.assertEqual(self.fx.cli("note", "OS2", "a finding")[0], 0)
        text = (self.fx.base / "notes" / "OS2.md").read_text(encoding="utf-8")
        self.assertIn(f"- {TODAY.isoformat()}: a finding", text)
        self.assertEqual(self.fx.cli("define", "family", "new-fam", "--title", "New", "--summary", "A new family.")[0], 0)
        self.assertEqual(self.fx.cli("families", "OS2", "+new-fam")[0], 0)
        self.assertEqual(self.fx.errors(views=True), [])


class ReadTests(Base):
    def test_read_commands_run(self):
        self.fx.render()
        for argv in (["overview"], ["list"], ["list", "--all", "--lane", "side"], ["show", "OS3", "Q1"], ["ready"],
                     ["decisions"], ["waiting"], ["path", "OS3"], ["impact", "OS1"], ["search", "summary of os4"],
                     ["lane", "core"], ["family", "fam"], ["states"], ["--json", "show", "OS3"], ["dead"], ["--json", "dead"],
                     ["--json", "overview"], ["--json", "states"]):
            code, out, err = self.fx.cli(*argv)
            self.assertEqual(code, 0, f"{argv}: {err}")
            self.assertTrue(out.strip(), argv)

    def test_path_lists_unmet_chain(self):
        _, out, _ = self.fx.cli("path", "OS3")
        self.assertIn("OS2", out)
        self.assertNotIn("OS1 Title", out)

    def test_states_json_carries_labels_for_other_tools(self):
        data = json.loads(self.fx.cli("--json", "states")[1])
        self.assertEqual(data["due"]["label"], "Due (recurring)")
        self.assertIn("help", data["ready"])


class HelperTests(unittest.TestCase):
    def test_today_in_a_zone_with_and_without_zone_data(self):
        old = __import__("os").environ.pop("ROADMAP_TODAY", None)
        try:
            # 2026-11-01 04:30 UTC is 00:30 EDT on Nov 1; 2026-01-15 04:30 UTC is 23:30 EST on Jan 14.
            for when, expected in ((datetime(2026, 11, 1, 4, 30, tzinfo=timezone.utc), date(2026, 11, 1)),
                                   (datetime(2026, 1, 15, 4, 30, tzinfo=timezone.utc), date(2026, 1, 14)),
                                   (datetime(2026, 7, 15, 3, 30, tzinfo=timezone.utc), date(2026, 7, 14)),
                                   (datetime(2026, 7, 15, 4, 30, tzinfo=timezone.utc), date(2026, 7, 15))):
                self.assertEqual(clock.today("America/New_York", when), expected)
                offset = clock._us_offset(when, *clock.US_ZONES["America/New_York"])  # the rule used without tzdata
                self.assertEqual((when + __import__("datetime").timedelta(hours=offset)).date(), expected)
            self.assertEqual(clock.today("UTC", datetime(2026, 1, 15, 5, 30, tzinfo=timezone.utc)), date(2026, 1, 15))
            with self.assertRaises(clock.UnknownZone):
                clock.today("Mars/Olympus", datetime(2026, 1, 15, tzinfo=timezone.utc))
        finally:
            if old is not None:
                __import__("os").environ["ROADMAP_TODAY"] = old

    def test_markdown_escapes_and_formats(self):
        out = markdown.to_html("# Title\n\nSome <b>raw</b> **bold** `code` [link](https://x.test)\n\n- one\n  - two\n- three\n")
        self.assertIn("&lt;b&gt;raw&lt;/b&gt;", out)
        self.assertIn("<strong>bold</strong>", out)
        self.assertIn("<code>code</code>", out)
        self.assertIn('<a href="https://x.test">link</a>', out)
        self.assertEqual(out.count("<ul>"), 2)


class DateTests(Base):
    def test_created_and_updated_are_required_and_ordered(self):
        bare = node("OS2", needs=["OS1"])
        del bare["created_on"], bare["updated_on"]
        self.fx.write(bare)
        messages = [i.message for i in self.fx.errors() if i.where == "OS2"]
        self.assertIn("created_on is required", messages)
        self.assertIn("updated_on is required", messages)
        self.fx.write(node("OS2", needs=["OS1"], created_on="2026-10-05", updated_on="2026-10-04"))
        self.assertTrue(any("updated_on 2026-10-04 is before created_on 2026-10-05" in i.message for i in self.fx.errors()))

    def test_an_edit_stamps_only_the_nodes_it_changes(self):
        code, _, err = self.fx.cli("set", "OS2", "title=Renamed")
        self.assertEqual(code, 0, err)
        nodes = self.fx.nodes()
        self.assertEqual(nodes["OS2"]["updated_on"], TODAY.isoformat())
        self.assertEqual(nodes["OS2"]["created_on"], MADE)
        self.assertEqual(nodes["OS3"]["updated_on"], MADE)

    def test_add_dates_today_or_backdated(self):
        self.assertEqual(self.fx.cli("add", "OS20", "--lane", "core", "--title", "New", "--summary", "New.")[0], 0)
        self.assertEqual({k: self.fx.nodes()["OS20"][k] for k in ("created_on", "updated_on")},
                         {"created_on": TODAY.isoformat(), "updated_on": TODAY.isoformat()})
        code, _, err = self.fx.cli("add", "OS21", "--lane", "core", "--title", "Old", "--summary", "Old.", "--created-on", "2026-09-02")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.fx.nodes()["OS21"]["created_on"], "2026-09-02")
        code, _, err = self.fx.cli("add", "OS22", "--lane", "core", "--title", "Later", "--summary", "Later.", "--created-on", "2026-12-01")
        self.assertEqual(code, 1)
        self.assertIn("is before created_on 2026-12-01", err)

    def test_set_backdates_dates_and_completion(self):
        code, _, err = self.fx.cli("set", "OS2", "created_on=2026-09-01", "updated_on=2026-09-15")
        self.assertEqual(code, 0, err)
        self.assertEqual({k: self.fx.nodes()["OS2"][k] for k in ("created_on", "updated_on")},
                         {"created_on": "2026-09-01", "updated_on": "2026-09-15"})
        code, _, err = self.fx.cli("set", "OS2", "done.on=2026-09-20")
        self.assertEqual(code, 1)
        self.assertIn("has no done record", err)
        self.assertEqual(self.fx.cli("done", "OS2", "--evidence", "merged", "--on", "2026-10-20")[0], 0)
        self.assertEqual(self.fx.cli("set", "OS2", "done.on=2026-10-18")[0], 0)
        self.assertEqual(self.fx.nodes()["OS2"]["done"], {"on": "2026-10-18", "evidence": "merged"})
        code, _, err = self.fx.cli("set", "OS2", "created_on=")
        self.assertEqual(code, 1)
        self.assertIn("created_on is required", err)

    def test_a_note_updates_its_node_and_rename_keeps_dates(self):
        self.assertEqual(self.fx.cli("note", "OS3", "a finding")[0], 0)
        self.assertEqual(self.fx.nodes()["OS3"]["updated_on"], TODAY.isoformat())
        code, _, err = self.fx.cli("rename", "Q1", "Q7")
        self.assertEqual(code, 0, err)
        nodes = self.fx.nodes()
        self.assertEqual(nodes["Q7"]["updated_on"], MADE)
        self.assertEqual(nodes["OS5"]["updated_on"], MADE)

    def test_a_milestone_finishes_with_its_last_need(self):
        ctx = self.fx.context()
        self.assertEqual(graph.finished_on(ctx.roadmap.nodes, ctx.info, "M1"), "2026-10-01")
        self.assertIsNone(graph.finished_on(ctx.roadmap.nodes, ctx.info, "M2"))
        self.assertIn("finished 2026-10-01 (its last need)", self.fx.cli("show", "M1")[1])


class PriorityTests(Base):
    def test_values_default_and_validation(self):
        self.fx.write(node("OS2", needs=["OS1"], priority="P9"))
        self.assertTrue(any("priority must be one of P1, P2, P3, P4" in i.message for i in self.fx.errors()))
        self.fx.write(node("OS2", needs=["OS1"], priority="P2"))
        self.assertTrue(any(i.level == "warning" and "is the default" in i.message for i in self.fx.issues()))
        self.assertEqual(self.fx.cli("set", "OS2", "priority=P2")[0], 0)
        self.assertNotIn("priority", self.fx.nodes()["OS2"])

    def test_priority_is_inherited_from_what_waits_on_a_node(self):
        self.assertEqual(self.fx.cli("set", "OS3", "priority=P1")[0], 0)
        ctx = self.fx.context()
        self.assertEqual(ctx.rank["OS3"], graph.Rank("P1", None, 0))
        self.assertEqual(ctx.rank["OS2"], graph.Rank("P1", "OS3", 2))
        self.assertNotIn("OS1", ctx.rank)
        self.assertEqual(self.fx.cli("set", "OS6", "priority=P4")[0], 0)
        self.assertEqual(self.fx.context().rank["OS6"].priority, "P4")

    def test_a_low_priority_need_of_normal_work_is_normal(self):
        self.assertEqual(self.fx.cli("set", "OS2", "priority=P4")[0], 0)
        self.assertEqual(self.fx.context().rank["OS2"], graph.Rank("P2", "M2", 2))

    def test_ready_is_ranked_by_priority_then_unblocks(self):
        self.fx.write(node("OS7"))
        self.fx.write(node("OS8", needs=["OS7"]))
        self.fx.write(node("OS9", needs=["OS8"]))
        self.fx.write(node("OS10", needs=["OS9"]))
        ctx = self.fx.context()
        startable = ctx.ranked(i for i in ctx.roadmap.nodes if ctx.state(i) in views.STARTABLE)
        self.assertEqual(startable[:2], ["OS7", "OS2"])
        self.assertEqual(self.fx.cli("set", "S1", "priority=P1")[0], 0)
        _, out, _ = self.fx.cli("ready")
        lines = [l for l in out.splitlines() if l[:1].isalpha() and not l.startswith("#")]
        self.assertTrue(lines[0].startswith("S1"), out)
        self.assertIn("unblocks 3", out)
        _, out, _ = self.fx.cli("overview")
        self.assertIn("Next up", out)

    def test_inherited_priority_shows_on_the_lines_of_blocked_work(self):
        self.assertEqual(self.fx.cli("set", "OS4", "priority=P1")[0], 0)
        _, out, _ = self.fx.cli("list")
        self.assertIn("P1 via OS4", next(l for l in out.splitlines() if l.startswith("S1")))
        data = json.loads(self.fx.cli("--json", "show", "S1")[1])[0]
        self.assertEqual((data["effective_priority"], data["priority_from"], data["unblocks"]), ("P1", "OS4", 1))


class WarningTests(Base):
    def warnings(self, where: str) -> list[str]:
        return [i.message for i in self.fx.issues() if i.level == "warning" and i.where == where]

    def test_work_that_can_start_needs_a_finish_condition(self):
        self.assertTrue(any("is ready work with no done_when" in m for m in self.warnings("OS2")))
        self.assertFalse(any("done_when" in m for m in self.warnings("OS3")))
        self.fx.write(node("OS2", needs=["OS1"], done_when="It ships."))
        self.assertFalse(any("done_when" in m for m in self.warnings("OS2")))
        self.fx.write(node("OS6", lane="side"))
        code, _, err = self.fx.cli("start", "OS6")
        self.assertEqual(code, 0, err)
        self.assertIn("WARNING OS6: is active work with no done_when", err)
        code, _, err = self.fx.cli("add", "OS30", "--lane", "core", "--title", "T", "--summary", "S.", "--needs", "OS3")
        self.assertIn("NOTE    OS30: no done_when yet", err)

    def test_oversize_notes_warn_in_check_show_and_every_edit_of_the_node(self):
        self.fx.write(node("OS3", needs=["OS2"], project="projects/delivery"))
        self.fx.notes("OS3.md", "# OS3\n\n" + "x" * NOTES_LIMIT)
        self.assertTrue(any("over the 8,000 limit" in m and "(projects/delivery)" in m for m in self.warnings("OS3")))
        self.assertIn("WARNING notes/OS3.md is", self.fx.cli("show", "OS3")[1])
        _, _, err = self.fx.cli("set", "OS3", "next=Condense the notes")
        self.assertIn("WARNING OS3: notes/OS3.md is", err)
        _, _, err = self.fx.cli("set", "OS2", "next=Something else")
        self.assertNotIn("notes/OS3.md", err)
        self.fx.notes("families/fam.md", "# fam\n\n" + "y" * (NOTES_LIMIT + 1))
        self.assertTrue(any("notes/families/fam.md is" in m for m in self.warnings("notes/families/fam.md")))

    def test_a_note_that_crosses_the_limit_warns_as_it_is_written(self):
        self.fx.notes("OS2.md", "# OS2\n\n" + "z" * (NOTES_LIMIT - 20))
        code, _, err = self.fx.cli("note", "OS2", "one more dated line that tips it over the limit")
        self.assertEqual(code, 0, err)
        self.assertIn("WARNING OS2: notes/OS2.md is", err)

    def test_due_dates(self):
        self.fx.write(node("OS6", lane="side", not_before="2026-11-30", due="2026-11-01"))
        self.assertTrue(any("due 2026-11-01 is before not_before" in m for m in self.warnings("OS6")))
        self.fx.write(node("OS6", lane="side", due="soon"))
        self.assertTrue(any(i.where == "OS6" and "due must be a date" in i.message for i in self.fx.errors()))
        code, _, err = self.fx.cli("set", "OS6", "due=2026-11-15")
        self.assertEqual(code, 0, err)
        self.assertIn("due 2026-11-15", self.fx.cli("list")[1])


class RecurringTests(Base):
    def states(self):
        ctx = self.fx.context()
        return {i: v.state for i, v in ctx.info.items()}, ctx

    def test_cadence_lead_and_next_due(self):
        self.assertEqual([recurrence.default_lead(e) for e in ("1d", "2d", "1w", "2w", "1m", "1y")], [0, 1, 3, 7, 7, 7])
        self.assertEqual(recurrence.describe("1w"), "every week")
        self.assertEqual(recurrence.describe("3m"), "every 3 months")
        nxt = recurrence.next_due
        self.assertEqual(nxt(date(2026, 10, 26), "1w", date(2026, 10, 24)), date(2026, 11, 2))
        self.assertEqual(nxt(date(2026, 10, 1), "1w", date(2026, 10, 24)), date(2026, 10, 29))
        self.assertEqual(nxt(date(2026, 1, 31), "1m", date(2026, 1, 31)), date(2026, 2, 28))
        self.assertEqual(nxt(date(2026, 2, 28), "1m", date(2026, 2, 28)), date(2026, 3, 31))
        self.assertEqual(nxt(date(2026, 1, 15), "1m", date(2026, 1, 15)), date(2026, 2, 15))
        self.assertEqual(nxt(date(2028, 2, 29), "1y", date(2028, 2, 29)), date(2029, 2, 28))

    def test_states_follow_the_window_and_the_needs(self):
        self.fx.write(recurring("RC1"))
        self.fx.write(recurring("RC2", due="2026-10-30"))
        self.fx.write(recurring("RC3", every="1d", due="2026-10-25"))
        self.fx.write(recurring("RC4", every="2w", due="2026-10-30", lead="1w"))
        self.fx.write(recurring("RC5", needs=["OS3"]))
        states, ctx = self.states()
        self.assertEqual([states[i] for i in ("RC1", "RC2", "RC3", "RC4", "RC5")],
                         ["due", "scheduled", "scheduled", "due", "blocked"])
        self.assertEqual(ctx.info["RC2"].reason, "opens 2026-10-27")
        self.assertEqual(ctx.recurring_due(), ["RC1", "RC4"])
        self.assertEqual(self.fx.errors(), [])

    def test_nothing_may_need_a_recurring_item(self):
        self.fx.write(recurring("RC1"))
        self.fx.write(node("OS7", needs=["RC1"]))
        self.fx.write(node("M3", kind="milestone", needs=["RC1"]))
        messages = [(i.where, i.message) for i in self.fx.errors()]
        self.assertTrue(any(w == "OS7" and "needs RC1, a recurring item" in m for w, m in messages))
        self.assertTrue(any(w == "M3" and "needs RC1, a recurring item" in m for w, m in messages))
        code, _, err = self.fx.cli("needs", "OS2", "+RC1")
        self.assertEqual(code, 1)
        self.assertIn("never finishes", err)

    def test_fields_are_validated(self):
        self.fx.write(recurring("RC1", every="weekly"))
        self.fx.write(recurring("RC2", lead="1w"))
        self.fx.write(recurring("RC3", lead="3x"))
        bare = recurring("RC4")
        del bare["due"]
        self.fx.write(bare)
        self.fx.write(recurring("RC5", status="done"))
        messages = {(i.where, i.message.split(":")[0].split(" (")[0]) for i in self.fx.errors()}
        self.assertIn(("RC1", "every 'weekly' must be a count and a unit"), messages)
        self.assertIn(("RC2", "lead 1w must be shorter than one period"), messages)
        self.assertIn(("RC3", "lead '3x' must be days or weeks, such as 3d or 1w"), messages)
        self.assertIn(("RC4", "due is required"), messages)
        self.assertIn(("RC5", "status 'done' is not valid for a recurring"), messages)

    def test_done_records_the_occurrence_and_schedules_the_next(self):
        code, out, err = self.fx.cli("add", "RC1", "--lane", "side", "--title", "Weekly check",
                                     "--summary", "Check the backups.", "--every", "1w", "--due", "2026-10-26",
                                     "--done-when", "The check is logged.")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.states()[0]["RC1"], "due")
        code, out, err = self.fx.cli("done", "RC1", "--evidence", "logs/backup-2026-10-24.md")
        self.assertEqual(code, 0, err)
        self.assertIn("the occurrence due 2026-10-26 is done; the next is due 2026-11-02", out)
        rc = self.fx.nodes()["RC1"]
        self.assertEqual(rc["due"], "2026-11-02")
        self.assertEqual(rc["last_done"], {"on": "2026-10-24", "due": "2026-10-26", "evidence": "logs/backup-2026-10-24.md"})
        self.assertNotIn("status", rc)
        code, _, err = self.fx.cli("done", "RC1", "--evidence", "again")
        self.assertEqual(code, 1)
        self.assertIn("RC1 is scheduled (opens 2026-10-30): nothing is due yet", err)
        code, out, err = self.fx.cli("done", "RC1", "--evidence", "done ahead", "--early")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.fx.nodes()["RC1"]["due"], "2026-11-09")
        code, out, err = self.fx.cli("reopen", "RC1")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.fx.nodes()["RC1"]["due"], "2026-11-02")
        self.assertNotIn("last_done", self.fx.nodes()["RC1"])
        self.assertEqual(self.fx.errors(views=True), [])

    def test_late_completion_and_backdating(self):
        self.fx.write(recurring("RC1", due="2026-10-01"))
        code, out, err = self.fx.cli("done", "RC1", "--evidence", "caught up", "--on", "2026-10-23")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.fx.nodes()["RC1"]["due"], "2026-10-29")
        self.assertEqual(self.fx.cli("set", "RC1", "last_done.on=2026-10-22")[0], 0)
        self.assertEqual(self.fx.nodes()["RC1"]["last_done"]["on"], "2026-10-22")

    def test_blocked_and_dropped_items_take_no_occurrence(self):
        self.fx.write(recurring("RC1", needs=["OS3"]))
        code, _, err = self.fx.cli("done", "RC1", "--evidence", "x")
        self.assertEqual(code, 1)
        self.assertIn("RC1 is blocked (needs OS3)", err)
        self.assertEqual(self.fx.cli("drop", "RC1", "--reason", "retired")[0], 0)
        self.assertEqual(self.states()[0]["RC1"], "dropped")
        self.assertEqual(self.fx.cli("done", "RC1", "--evidence", "x")[0], 1)
        self.assertEqual(self.fx.cli("reopen", "RC1")[0], 0)
        self.assertNotIn("status", self.fx.nodes()["RC1"])
        self.assertEqual(self.states()[0]["RC1"], "blocked")

    def test_a_recurring_item_needs_a_finish_condition(self):
        bare = recurring("RC1")
        del bare["done_when"]
        self.fx.write(bare)
        warnings = [i.message for i in self.fx.issues() if i.level == "warning" and i.where == "RC1"]
        self.assertTrue(any("is a due recurring item with no done_when: say what finishes one occurrence" in w
                            for w in warnings), warnings)

    def test_views_list_due_items_apart_from_ranked_work(self):
        self.fx.write(recurring("RC1"))
        self.fx.write(recurring("RC2", due="2026-10-30"))
        self.fx.render()
        _, out, _ = self.fx.cli("ready")
        due_part, start_part = out.split("## Can start now")
        self.assertIn("## Recurring, due now (1)", due_part)
        self.assertIn("RC1    due", due_part)
        self.assertIn("every week | due 2026-10-26", due_part)
        self.assertNotIn("RC1", start_part)
        _, out, _ = self.fx.cli("overview")
        self.assertIn("Recurring, due now (1;", out)
        self.assertNotIn("RC1", out.split("Next up")[1].split("Recurring")[0])
        index = (self.fx.base / "views" / "INDEX.md").read_text(encoding="utf-8")
        self.assertIn("## Recurring", index)
        self.assertIn("- RC2 scheduled [core]: Title RC2 (every week; due 2026-10-30)", index)
        data = json.loads(self.fx.cli("--json", "ready")[1])
        self.assertIn("RC1", [n["id"] for n in data])
        self.assertEqual(json.loads(self.fx.cli("--json", "show", "RC2")[1])[0]["window_opens"], "2026-10-27")
        _, out, _ = self.fx.cli("show", "RC2")
        self.assertIn("recurs: every week; each occurrence opens 3 days before it is due (the default); the next opens 2026-10-27", out)
        html = (self.fx.base / "views" / "roadmap.html").read_text(encoding="utf-8")
        self.assertIn("Due (recurring)", html)
        self.assertIn('"every":"every week"', html)
        self.fx.write(recurring("RC1", due="2026-11-05"))
        _, out, _ = self.fx.cli("overview")
        self.assertIn("Recurring (2): none due now; the next, RC2 Title RC2, opens 2026-10-27 (due 2026-10-30)", out)


class SettledTests(Base):
    """The overview's "Settled recently": what closed in the last week, so a session starting in the project sees
    what changed since the last one (answers the owner gave elsewhere included)."""

    def test_overview_lists_what_closed_this_week_newest_first(self):
        self.fx.write(node("Q1", kind="decision", status="decided", chosen="yes", answer="ship it before the demo",
                           decided_on="2026-10-23", decided_by="alex"))
        self.fx.write(node("S1", kind="ask", status="done", done={"on": "2026-10-24", "evidence": "Sam replied by email"}))
        self.fx.write(node("OS6", lane="side", status="dropped", dropped={"on": "2026-10-17", "reason": "out of scope"}))
        self.fx.write(recurring("RC1", last_done={"on": "2026-10-20", "due": "2026-10-19", "evidence": "logged"}))
        _, out, _ = self.fx.cli("overview")
        block = out.split("Settled in the last 7 days")[1].split("\n\n")[0]
        lines = [line for line in block.splitlines()[1:] if line.strip()]
        self.assertEqual([line.split()[0] for line in lines], ["S1", "Q1", "RC1"], "newest first; OS6 is older than the week")
        self.assertIn("Q1     decided         2026-10-23  Title Q1 -> yes: Yes; answer: ship it before the demo (by alex)", block)
        self.assertIn("S1     done            2026-10-24  Title S1 -> Sam replied by email", block)
        self.assertIn("RC1    occurrence done 2026-10-20", block)
        self.assertLess(out.index("Settled in the last"), out.index("Next up"), "read before what to do next")

        data = json.loads(self.fx.cli("--json", "overview")[1])["settled_recently"]
        self.assertEqual(data["days"], 7)
        self.assertEqual([(e["id"], e["what"], e["on"]) for e in data["nodes"]],
                         [("S1", "done", "2026-10-24"), ("Q1", "decided", "2026-10-23"), ("RC1", "occurrence done", "2026-10-20")])
        self.assertEqual(data["nodes"][1]["by"], "alex")

    def test_nothing_settled_shows_no_block(self):
        _, out, _ = self.fx.cli("overview")
        self.assertNotIn("Settled in the last", out, "OS1 was done weeks ago")
        self.assertEqual(views.settled_recently(self.fx.context(), days=30)[0]["id"], "OS1")


class ActivityLogTests(Base):
    def records(self) -> list[dict]:
        path = activity.log_path(self.fx.base)
        return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def test_every_command_is_recorded_with_its_outcome(self):
        self.fx.cli("overview")
        self.fx.cli("set", "OS2", "title=Logged")
        self.fx.cli("needs", "OS1", "+OS3")
        recs = self.records()
        self.assertEqual([r["command"] for r in recs], ["overview", "set", "needs"])
        self.assertEqual([r["outcome"] for r in recs], ["ok", "ok", "refused"])
        self.assertIn("nodes/OS2.json", recs[1]["written"])
        self.assertIn("cycle", recs[2]["error"])
        self.assertTrue(all(r["component"] == "roadmap" and r["ts"].endswith("Z") and "duration_ms" in r and r["run"]
                            for r in recs))

    def test_the_log_rolls_over_by_size(self):
        old = activity.MAX_BYTES
        activity.MAX_BYTES = 200
        try:
            for _ in range(4):
                self.fx.cli("overview")
        finally:
            activity.MAX_BYTES = old
        rolled = activity.log_path(self.fx.base).with_name("roadmap.jsonl.1")
        self.assertTrue(rolled.exists())


if __name__ == "__main__":
    unittest.main()
