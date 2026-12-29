"""Tests for readable project-titled planning markdown rendering."""

from forgemind.execution.plan_render import render_plan_markdown
from forgemind.execution.planning_schemas import DesignComponent, DesignDraft, Task, TaskDraft


def test_uses_project_name_instead_of_forgemind_plan():
    design = DesignDraft(
        summary="Modular hand-tracked robotics pipeline.",
        components=[
            DesignComponent(name="tracker", responsibility="Reads webcam landmarks."),
            DesignComponent(name="ik", responsibility="Solves arm joint angles.", dependencies=["tracker"]),
        ],
    )
    tasks = [
        Task(
            id=1,
            project="Telekinesis Arm",
            title="Capture fingertip coordinates",
            status="todo",
            acceptance="Prints live (x, y, z) from webcam",
            hours=4,
            owner="alice",
            depends_on=[],
            required_tests=["test_tracker_smoke"],
        )
    ]
    md = render_plan_markdown(
        run_id="r-1",
        project="Telekinesis Arm",
        goal="Control a robot arm with bare hand tracking and IK.",
        plan_status="valid",
        design=design,
        created=tasks,
        draft_tasks=[],
        kept_done_ids=[],
        warnings=[],
    )
    assert md.startswith("# Telekinesis Arm\n")
    assert "ForgeMind plan" not in md
    assert "**Tasks:** 1 · **Effort:** 4h" in md
    assert "### 1. Capture fingertip coordinates" in md
    assert "**Effort:** 4h · **Owner:** @alice" in md
    assert "- **Done when:** Prints live (x, y, z) from webcam" in md
    assert "- **Tests:** test_tracker_smoke" in md
    assert "## Source Brief" not in md


def test_title_falls_back_to_goal_when_project_empty():
    md = render_plan_markdown(
        run_id="r-2",
        goal="# Smart Campus Queue\nBuild live waiting-time alerts.",
        plan_status="valid",
        design=None,
        created=[],
        draft_tasks=[TaskDraft(key="T1", title="Init", acceptance="repo runs", hours=2)],
        kept_done_ids=[],
        warnings=[],
    )
    assert md.startswith("# Smart Campus Queue\n")
    assert "ForgeMind plan" not in md


def test_long_multiline_readme_goal_is_summarized_and_preserved():
    readme = (
        "# Telekinesis Arm\n"
        "Control a robot arm with your bare hand using MediaPipe and IK.\n\n"
        "Status: planning. Nothing is built yet.\n\n"
        "Webcam ──► MediaPipe Hands ──► IK solver ──► PyBullet\n"
        "telekinesis-arm/\n"
        "├── src/\n"
        "├── sim/\n"
        "└── firmware/\n"
    )
    md = render_plan_markdown(
        run_id="r-3",
        project="Telekinesis Arm",
        goal=readme,
        plan_status="valid",
        design=DesignDraft(summary="Start in simulation before hardware."),
        created=[],
        draft_tasks=[TaskDraft(key="T1", title="Webcam tracker", acceptance="prints coords", hours=3)],
        kept_done_ids=[],
        warnings=["WARNING: hardware unverified"],
    )
    assert md.startswith("# Telekinesis Arm\n")
    assert "**Goal:** Control a robot arm with your bare hand using MediaPipe and IK." in md
    assert "Webcam ──► MediaPipe Hands" not in md.split("## Design")[0]
    assert "## Source Brief" in md
    assert "```text\n# Telekinesis Arm\n" in md
    assert "├── src/" in md
    # Warnings should appear after Tasks rather than burying the plan
    assert md.index("## Tasks") < md.index("## Warnings")


def test_enhanced_status_line_preserved():
    md = render_plan_markdown(
        run_id="r-4",
        project="Demo",
        goal="Short goal.",
        plan_status="invalid",
        design=None,
        created=[],
        draft_tasks=[TaskDraft(key="T1", title="Init", acceptance="ok", hours=1)],
        kept_done_ids=[],
        warnings=["ERROR: bad"],
        enhanced=True,
    )
    assert md.startswith("# Demo\n")
    assert "**Status:** `invalid`" in md
