"""Fake model. The sample text imitates what PDF extraction does to a rulebook."""

from langchain_core.runnables import RunnableLambda

from forgemind.core.context import Context
from forgemind.core.runs import RunService, RunStore
from forgemind.rulebook.document import found, strip_headers, uncaptured
from forgemind.rulebook.graph import (
    AssessDraft, Criterion, CriterionCheck, Deadline, ExtractDraft, Rule, RuleCheck,
    points_check,
)

PAGES = [
    "Any Event Guide 2030\nAll project-\nspecific work must be produced during the event.\n1 EVENT",
    "Any Event Guide 2030\nSubmit the repository by 12:00 PM on Day 2.\nDesign 60\n2 EVENT",
    "Any Event Guide 2030\nDemo 40\nTeams must declare the tools they use.\n3 EVENT",
]


def test_headers_go_and_split_words_still_match():
    text = strip_headers(PAGES)
    assert "Event Guide" not in text and "EVENT" not in text
    assert found("All project-specific work must be produced during the event.", text)
    assert not found("All work must be produced before the event.", text)


def test_missed_rules_are_listed():
    text = strip_headers(PAGES)
    missed = uncaptured(text, ["All project-specific work must be produced during the event."])
    assert missed == ["Teams must declare the tools they use."]


def test_points_are_added_by_code():
    rows = [{"points": 60, "verified": True}, {"points": 30, "verified": True}]
    assert points_check(rows, 100).startswith("WARNING")
    assert "matching" in points_check(rows, 90)


class FakeModel:
    def __init__(self):
        self.calls = []

    def with_structured_output(self, schema):
        def reply(_):
            self.calls.append(schema.__name__)
            if schema is ExtractDraft:
                return ExtractDraft(
                    rules=[
                        Rule(text="fresh work", disqualifying=True,
                             quote="All project-specific work must be produced during the event."),
                        Rule(text="invented", quote="Teams must wear hats.", disqualifying=True),
                    ],
                    criteria=[
                        Criterion(name="Demo", points=40, quote="Demo 40"),
                        Criterion(name="Design", points=60, quote="Design 60"),
                        Criterion(name="Wrong points", points=99, quote="Design 60"),
                    ],
                    deadlines=[Deadline(what="repository", when="12:00 PM Day 2",
                                        quote="Submit the repository by 12:00 PM on Day 2.")],
                    stated_total=100, unclear=["which time zone?"])
            return AssessDraft(
                rules=[RuleCheck(id="R1", status="breaks", why="prebuilt", action="rebuild"),
                       RuleCheck(id="R2", status="breaks", why="hats", action="x")],
                criteria=[CriterionCheck(id="C2", strength="s", gap="g", action="a")])

        return RunnableLambda(reply)


def run(tmp_path, monkeypatch, idea):
    monkeypatch.setenv("FORGEMIND_MEMORY", str(tmp_path / "m.db"))
    model = FakeModel()
    service = RunService(RunStore(tmp_path / "r.db"),
                         lambda: Context(env={}, model_factory=lambda name: model))
    _, outcome = service.execute("rulebook", {
        "rulebook": strip_headers(PAGES), "idea": idea, "project": "any"})
    return model, outcome.markdown


def test_extraction_alone_uses_one_call_and_rejects_invented_rules(tmp_path, monkeypatch):
    model, text = run(tmp_path, monkeypatch, "")
    assert model.calls == ["ExtractDraft"]
    disqualify = text.split("## Can disqualify you")[1].split("## Deadlines")[0]
    assert "R1" in disqualify and "hats" not in disqualify
    assert "## Rejected" in text and "matching the stated total" in text
    assert text.index("**60** Design") < text.index("**40** Demo")


def test_idea_is_checked_only_against_verified_items(tmp_path, monkeypatch):
    model, text = run(tmp_path, monkeypatch, "We already built it last week.")
    assert model.calls == ["ExtractDraft", "AssessDraft"]
    checked = text.split("## Your idea against the rules")[1].split("##")[0]
    assert "prebuilt" in checked and "hats" not in checked
    assert "Gap: g" in text and "not assessed" in text
