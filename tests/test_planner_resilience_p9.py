"""The planner survives a wrapped answer, and gets exactly one correction.

Measured 2026-12-03 with a controlled four-module run:

* one run died at plan because the local model wrapped a valid plan in a
  ```json fence, and ``complete_json`` only tried a straight ``json.loads``;
* another model answered with prose around the object.

Both are recoverable. These tests pin the two fixes: tolerant object extraction
(never a guess), and ONE bounded correction that states the specific problem.
"""

from __future__ import annotations

import asyncio

from jarvis.coding.planning import plan_from_goal


PLAN = {"tasks": [
    {"id": "t1", "description": "do a", "depends_on": [], "writes": ["a.py"]},
    {"id": "t2", "description": "do b", "depends_on": [], "writes": ["b.py"]},
]}


class _Scripted:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = 0

    async def __call__(self, system, user, **kwargs):
        self.calls += 1
        return self.answers.pop(0) if self.answers else None


class TestOneBoundedCorrection:
    def test_a_malformed_plan_is_retried_once_and_used(self):
        model = _Scripted({"bogus": True}, PLAN)
        result = asyncio.run(plan_from_goal("goal naming a.py and b.py",
                                            planner=model, max_tasks=4))
        assert result["ok"] is True
        assert model.calls == 2

    def test_the_retry_states_the_specific_problem(self):
        seen: list[str] = []

        async def model(system, user, **kwargs):
            seen.append(user)
            return {"bogus": True} if len(seen) == 1 else PLAN

        asyncio.run(plan_from_goal("goal naming a.py and b.py", planner=model,
                                   max_tasks=4))
        assert "your previous answer could not be used" in seen[1].lower()
        assert "undeclared field" in seen[1], "the complaint must name what was wrong"

    def test_a_second_failure_stops_without_a_third_attempt(self):
        model = _Scripted({"bogus": True}, {"still": "wrong"}, PLAN)
        result = asyncio.run(plan_from_goal("goal naming a.py and b.py",
                                            planner=model, max_tasks=4))
        assert result["ok"] is False
        assert "after one correction attempt" in result["error"]
        assert model.calls == 2, "no third attempt"

    def test_no_answer_is_not_retried(self):
        model = _Scripted(None)
        result = asyncio.run(plan_from_goal("goal naming a.py and b.py",
                                            planner=model, max_tasks=4))
        assert result["ok"] is False
        assert model.calls == 1, "a transport failure is not a malformed answer"


class TestTolerantJsonExtraction:
    def _parse(self, raw: str):
        from jarvis.gateway.router import _json_object
        return _json_object(raw)

    def test_a_fenced_object_is_read(self):
        assert self._parse('```json\n{"tasks": []}\n```') == {"tasks": []}

    def test_prose_around_the_object_is_tolerated(self):
        assert self._parse('Here is the plan: {"tasks": []} done.') == {"tasks": []}

    def test_a_repeated_answer_uses_the_first_object(self):
        # Measured 2026-12-03: the planning model emitted the same plan twice,
        # so the outermost {..} span held two objects and did not parse.
        body = '{"tasks": [{"id": "t1", "writes": ["a.py"]}]}'
        assert self._parse(body + "\n" + body) == {
            "tasks": [{"id": "t1", "writes": ["a.py"]}]}

    def test_a_brace_inside_a_string_does_not_close_the_object(self):
        assert self._parse('{"note": "use {curly} braces", "ok": true}') == {
            "note": "use {curly} braces", "ok": True}

    def test_a_non_object_is_none(self):
        assert self._parse("[1, 2, 3]") is None
        assert self._parse("no json here") is None


class TestTestPathsAreNotWrites:
    def test_a_test_path_in_writes_is_dropped(self):
        # Measured 2026-12-03: the planner added tests/test_<module>.py to every
        # task's writes despite the goal forbidding it; the edit budget was sized
        # to those writes, the model tried to rewrite a test, and every task
        # failed. A test path must never reach a task's writes.
        plan = {"tasks": [
            {"id": "t1", "description": "do a", "depends_on": [],
             "writes": ["a.py", "tests/test_a.py"]},
        ]}
        model = _Scripted(plan)
        result = asyncio.run(plan_from_goal("goal naming a.py", planner=model,
                                            max_tasks=2))
        assert result["ok"] is True
        assert result["tasks"][0]["writes"] == ["a.py"]

    def test_a_task_that_only_writes_tests_is_refused(self):
        plan = {"tasks": [
            {"id": "t1", "description": "do a", "depends_on": [],
             "writes": ["tests/test_a.py"]},
        ]}
        model = _Scripted(plan, plan)
        result = asyncio.run(plan_from_goal("goal naming a.py", planner=model,
                                            max_tasks=2))
        assert result["ok"] is False
        assert "writes no files" in result["error"]


class TestWritesResolveToRealFiles:
    def test_a_wrong_directory_prefix_is_corrected_to_the_real_file(self, tmp_path):
        # Measured 2026-12-03: the planner wrote "units/celsius.py" for a repo
        # whose file is celsius.py at the root; the worker was offered nothing
        # and the task could only fail.
        (tmp_path / "celsius.py").write_text("X = 1\n")
        plan = {"tasks": [
            {"id": "t1", "description": "do celsius", "depends_on": [],
             "writes": ["units/celsius.py"]},
        ]}
        model = _Scripted(plan)
        result = asyncio.run(plan_from_goal("goal naming celsius.py", repo=str(tmp_path),
                                            planner=model, max_tasks=2))
        assert result["ok"] is True
        assert result["tasks"][0]["writes"] == ["celsius.py"]

    def test_a_genuinely_new_file_is_left_as_written(self, tmp_path):
        (tmp_path / "existing.py").write_text("X = 1\n")
        plan = {"tasks": [
            {"id": "t1", "description": "add a helper", "depends_on": [],
             "writes": ["helpers/new.py"]},
        ]}
        model = _Scripted(plan)
        result = asyncio.run(plan_from_goal("add helpers/new.py to existing.py",
                                            repo=str(tmp_path), planner=model,
                                            max_tasks=2))
        assert result["ok"] is True
        assert result["tasks"][0]["writes"] == ["helpers/new.py"]
