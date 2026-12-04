"""Routes for the daily planner, goal breakdown, start-day workflow, and weekly report.

Extracted from ``jarvis/api/app.py`` (Phase 4 modularization). Every route is
protected via ``require_auth`` injected by ``app.py``; ``get_core_fn`` and
``get_attention_fn`` are passed as lazy resolvers to keep imports acyclic.
"""

from __future__ import annotations

from datetime import date as _date, datetime, timedelta as _td
from typing import Any, Awaitable, Callable, Dict, List, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query

from ..config import get_settings
from ..logging_setup import get_logger

log = get_logger("api.planner")


def _parse_dt(value: Any) -> Optional[datetime]:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def build_router(
    get_core_fn: Callable[[], Any],
    get_attention_fn: Callable[[], Awaitable[Dict[str, Any]]],
    require_auth,
) -> APIRouter:
    router = APIRouter(tags=["planner"], dependencies=[Depends(require_auth)])

    @router.post("/planner/start-day")
    async def start_day(body: dict = Body(None)) -> Dict[str, Any]:
        """The 'start my day' workflow: one call that assembles a real, actionable plan."""
        from ..integrations.calendar_provider import get_calendar_provider, read_status

        core = get_core_fn()
        now = datetime.now().astimezone()
        day = now.date()
        start = datetime.combine(day, datetime.min.time(), tzinfo=now.tzinfo)
        end = start + _td(days=1)
        steps: List[str] = []

        events: List[Any] = []
        failed = False
        try:
            result = get_calendar_provider(get_settings()).list_events(start, end, limit=100)
            if read_status(result).read_succeeded:
                events = list(result)
                steps.append(f"read {len(events)} calendar event(s)")
            else:
                failed = True
                steps.append("calendar could not be read")
        except Exception as exc:
            failed = True
            steps.append(f"calendar read failed ({str(exc)[:60]})")

        agenda = core.planner_service.todays_agenda(
            day=day, now=now, calendar_events=events, calendar_read_failed=failed)
        steps.append(f"evaluated {len(agenda['tasks'])} open task(s)")

        attention: List[Dict[str, Any]] = []
        try:
            attention = (await get_attention_fn()).get("items", [])
            steps.append(f"collected {len(attention)} attention item(s)")
        except Exception:
            steps.append("attention check failed")

        nxt = agenda.get("next_action")
        headline = (
            f"Start with: {nxt['task']['title']} ({nxt['rule']})"
            if nxt else "Nothing is pending — the day is clear of open tasks."
        )

        return {
            "day": day.isoformat(),
            "headline": headline,
            "next_action": nxt,
            "calendar_read_failed": failed,
            "events": agenda["events"],
            "conflicts": agenda["conflicts"],
            "overdue": agenda["overdue"],
            "blocked": agenda["blocked"],
            "attention": attention,
            "task_count": len(agenda["tasks"]),
            "workflow": steps,
            "note": "This assembled your plan from real data and changed nothing.",
        }

    @router.post("/planner/begin-work")
    async def begin_work(body: dict = Body(None)) -> Dict[str, Any]:
        """Start the day *and* act on it: open the project, then offer the agent."""
        from ..tools.base import ToolContext

        body = body or {}
        steps: List[str] = []

        plan = await start_day(body)
        steps.append(f"planned the day: {plan.get('headline', '')[:80]}")
        next_action = plan.get("next_action") or {}
        task = next_action.get("task") or {}
        title = str(task.get("title") or "")
        project = str(task.get("project") or "")

        opened: Dict[str, Any] = {"attempted": False}
        if project:
            steps.append(f"task names the project {project!r}")
            try:
                from ..tools.apps import open_project_folder

                result = await open_project_folder(ToolContext(), project=project)
                opened = {
                    "attempted": True,
                    "ok": bool(result.ok),
                    "message": getattr(result, "message", "") or getattr(result, "error", ""),
                }
                steps.append("opened the project" if result.ok else "could not open the project")
            except Exception as exc:
                opened = {"attempted": True, "ok": False, "message": str(exc)[:160]}
                steps.append("opening the project failed")
        else:
            steps.append("the next task names no project, so nothing was opened")

        from ..tools.coding_agent import agent_cli_path

        cli = agent_cli_path()
        agent = {
            "available": bool(cli),
            "agent": "Claude Code" if cli else "",
            "prompt": f"Continue working on: {title}" if title else "",
            "note": ("Start it from the Work page (it asks first) — I did not start it here."
                     if cli else
                     "No coding agent is installed, so there is nothing to start."),
        }
        steps.append("checked for a coding agent" if cli else "no coding agent installed")

        return {
            "headline": plan.get("headline", ""),
            "plan": plan,
            "opened_project": opened,
            "agent": agent,
            "workflow": steps,
            "note": "Composed from the existing pieces: the plan, the editor, and the "
                    "agent check. Nothing was started on your behalf.",
        }

    @router.post("/planner/reschedule-unfinished")
    async def reschedule_unfinished(body: dict = Body(None)) -> Dict[str, Any]:
        """Move unfinished work into real free time on the coming days."""
        from ..tools.calendar import DAY_END_HOUR, DAY_START_HOUR

        body = body or {}
        days_ahead = int(body.get("days") or 5)
        if not 1 <= days_ahead <= 14:
            raise HTTPException(status_code=422, detail="days must be between 1 and 14")

        planner = get_core_fn().planner_service
        now = datetime.now().astimezone()
        today = now.date()

        candidates = []
        for task in planner.list_tasks():
            if not task.is_open or task.start_at is None:
                continue
            start = task.start_at
            if start.tzinfo is None:
                start = start.astimezone()
            if start.date() <= today:
                candidates.append(task)
        if not candidates:
            return {"ok": True, "moved": [], "moved_count": 0,
                    "note": "No timed, unfinished work to move."}

        claimed: List[tuple] = []
        for other in planner.list_tasks():
            if not other.is_open or other.start_at is None:
                continue
            other_start = other.start_at
            if other_start.tzinfo is None:
                other_start = other_start.astimezone()
            if other_start.date() < today:
                continue
            claimed.append((other_start,
                            other_start + _td(minutes=max(15, int(other.estimate_minutes or 30)))))

        def _next_free(after: Optional[datetime], events: List[Any], window_end: datetime,
                       minutes: int) -> Optional[datetime]:
            cursor = after
            for busy_start, busy_end in events:
                if cursor + _td(minutes=minutes) <= busy_start:
                    break
                if cursor < busy_end:
                    cursor = busy_end
            while claimed and any(
                    cursor < end and start < cursor + _td(minutes=minutes)
                    for start, end in claimed):
                cursor = max(end for start, end in claimed
                             if cursor < end and start < cursor + _td(minutes=minutes))
            if cursor + _td(minutes=minutes) > window_end:
                return None
            return cursor

        moved, problems = [], []
        for offset in range(days_ahead):
            day = today + _td(days=offset)
            label = "today" if offset == 0 else day.isoformat()
            day_start = datetime.combine(day, datetime.min.time(), tzinfo=now.tzinfo)
            from ..integrations.calendar_provider import get_calendar_provider, read_status

            window_start = day_start.replace(hour=DAY_START_HOUR)
            window_end = day_start.replace(hour=DAY_END_HOUR)
            read = get_calendar_provider(get_settings()).list_events(
                window_start, window_end, limit=100)
            if not read_status(read).read_succeeded:
                problems.append(f"calendar could not be read for {label}")
                continue
            busy = sorted((max(e.start.astimezone(), window_start),
                           min(e.end.astimezone(), window_end))
                          for e in read if e.end.astimezone() > window_start
                          and e.start.astimezone() < window_end)
            earliest = max(window_start, now) if offset == 0 else window_start
            for task in list(candidates):
                minutes = max(15, int(task.estimate_minutes or 30))
                new_start = _next_free(earliest, busy, window_end, minutes)
                if new_start is None:
                    problems.append(f"no free {minutes}-minute slot on {label}")
                    continue
                claimed.append((new_start, new_start + _td(minutes=minutes)))
                planner.update_task(task.task_ref, start_at=new_start)
                moved.append({"task_ref": task.task_ref, "title": task.title,
                              "start_at": new_start.isoformat()})
                candidates.remove(task)
            if not candidates:
                break

        return {
            "ok": True,
            "moved": moved,
            "moved_count": len(moved),
            "remaining": [t.title for t in candidates],
            "problems": problems[:5],
            "note": ("Moved into free time; nothing was added to your calendar."
                     if moved else "Nothing was moved."),
        }

    @router.post("/planner/schedule-coding")
    async def schedule_coding(body: dict = Body(None)) -> Dict[str, Any]:
        """Put a coding block into a real free slot, as a planner task."""
        from ..tools.calendar import find_free_time
        from ..tools.base import ToolContext

        body = body or {}
        goal = str(body.get("goal") or "").strip()
        if not goal:
            raise HTTPException(status_code=422, detail="what should the coding block be for?")
        minutes = int(body.get("duration_minutes") or 90)
        if not 15 <= minutes <= 480:
            raise HTTPException(status_code=422, detail="duration must be 15 to 480 minutes")
        day = str(body.get("date") or "today")

        found = await find_free_time(ToolContext(), date=day, duration_minutes=minutes)
        slot = (found.output or {}).get("slot") if found.ok else None
        if not slot:
            return {"ok": False, "scheduled": False,
                    "reason": getattr(found, "error", "") or
                              (found.output or {}).get("message", "")
                              or "no free slot of that length",
                    "note": "No block was created."}

        start = datetime.fromisoformat(slot["start"])
        task = get_core_fn().planner_service.create_task(
            goal, detail=f"Focused coding block ({minutes} min)", priority="high",
            start_at=start, estimate_minutes=minutes, source="coding")
        return {
            "ok": True,
            "scheduled": True,
            "task": task.as_dict(),
            "slot": slot,
            "note": "Booked as a planner task. Nothing was added to your calendar.",
        }

    @router.get("/reports/weekly")
    async def weekly_report(days: int = Query(7)) -> Dict[str, Any]:
        """A weekly report built only from work Vantage actually recorded."""
        if not 1 <= days <= 90:
            raise HTTPException(status_code=422, detail="days must be between 1 and 90")

        core = get_core_fn()
        now = datetime.now().astimezone()
        since = now - _td(days=days)

        done = []
        for task in core.planner_service.list_tasks(status="done"):
            when = task.done_at
            if when is None:
                continue
            if when.tzinfo is None:
                when = when.astimezone()
            if when >= since:
                done.append({"title": task.title, "project": task.project,
                             "done_at": when.isoformat()})

        open_tasks = core.planner_service.list_tasks()
        overdue = [t.title for t in open_tasks if t.is_overdue(now)]

        jobs = []
        for job in core.tasks.list(limit=100):
            created = str(job.get("created_at") or "")
            status = str(job.get("status") or "")
            if status in ("completed", "failed") and created >= since.replace(tzinfo=None).isoformat():
                jobs.append({"goal": job.get("goal"), "status": status,
                             "job_id": job.get("job_id")})

        by_project: Dict[str, List[str]] = {}
        for item in done:
            by_project.setdefault(item["project"] or "General", []).append(item["title"])

        lines = [f"Work completed in the last {days} day(s): {len(done)} task(s)."]
        for project in sorted(by_project):
            lines.append(f"  {project}: " + "; ".join(by_project[project]))
        lines.append(f"Still open: {len(open_tasks)} task(s)"
                     + (f", {len(overdue)} overdue." if overdue else "."))
        if jobs:
            lines.append(f"Jobs finished: {len(jobs)}.")

        return {
            "since": since.isoformat(),
            "days": days,
            "completed": done,
            "completed_count": len(done),
            "by_project": by_project,
            "open_count": len(open_tasks),
            "overdue": overdue,
            "jobs": jobs,
            "summary": "\n".join(lines),
            "note": "Built only from recorded work; nothing here is estimated.",
        }

    @router.get("/planner/tasks")
    async def list_planner_tasks(include_done: bool = False) -> List[Dict[str, Any]]:
        """The person's own tasks (not workflow runs)."""
        tasks = get_core_fn().planner_service.list_tasks(include_done=include_done)
        open_refs = {t.task_ref for t in get_core_fn().planner_service.list_tasks()}
        now = datetime.now().astimezone()
        return [t.as_dict(now=now, open_refs=open_refs) for t in tasks]

    @router.post("/planner/tasks")
    async def create_planner_task(body: dict = Body(None)) -> Dict[str, Any]:
        """Create a task. A task needs a title; everything else is optional."""
        if not body or not str(body.get("title") or "").strip():
            raise HTTPException(status_code=422, detail="a task needs a title")
        service = get_core_fn().planner_service
        task = service.create_task(
            str(body["title"]),
            detail=str(body.get("detail") or ""),
            priority=str(body.get("priority") or "normal"),
            due_at=_parse_dt(body.get("due_at")),
            start_at=_parse_dt(body.get("start_at")),
            estimate_minutes=int(body.get("estimate_minutes") or 0),
            depends_on=list(body.get("depends_on") or []),
            project=str(body.get("project") or ""),
        )
        open_refs = {t.task_ref for t in service.list_tasks()}
        now = datetime.now().astimezone()
        return task.as_dict(now=now, open_refs=open_refs)

    @router.patch("/planner/tasks/{task_ref}")
    async def update_planner_task(task_ref: str, body: dict = Body(None)) -> Dict[str, Any]:
        """Edit a task: title, detail, priority, dates, estimate, dependencies, project."""
        body = body or {}
        changes: Dict[str, Any] = {}
        for key in ("title", "detail", "priority", "project"):
            if key in body:
                changes[key] = str(body[key])
        for key in ("due_at", "start_at"):
            if key in body:
                changes[key] = _parse_dt(body[key])
        if "estimate_minutes" in body:
            changes["estimate_minutes"] = int(body["estimate_minutes"] or 0)
        if "depends_on" in body:
            changes["depends_on"] = list(body["depends_on"] or [])
        service = get_core_fn().planner_service
        task = service.update_task(task_ref, **changes)
        if task is None:
            raise HTTPException(status_code=404, detail=f"no such task: {task_ref}")
        open_refs = {t.task_ref for t in service.list_tasks()}
        now = datetime.now().astimezone()
        return task.as_dict(now=now, open_refs=open_refs)

    @router.post("/planner/tasks/{task_ref}/complete")
    async def complete_planner_task(task_ref: str, body: dict = Body(None)) -> Dict[str, Any]:
        """Mark done, recording the evidence the person gave (optional)."""
        task = get_core_fn().planner_service.complete_task(
            task_ref, evidence=str((body or {}).get("evidence") or ""))
        if task is None:
            raise HTTPException(status_code=404, detail=f"no such task: {task_ref}")
        now = datetime.now().astimezone()
        return task.as_dict(now=now)

    @router.delete("/planner/tasks/{task_ref}")
    async def cancel_planner_task(task_ref: str) -> Dict[str, Any]:
        task = get_core_fn().planner_service.cancel_task(task_ref)
        if task is None:
            raise HTTPException(status_code=404, detail=f"no such task: {task_ref}")
        return {"task_ref": task_ref, "status": task.status}

    @router.get("/planner/today")
    async def planner_today(day: str = "") -> Dict[str, Any]:
        """The day's agenda: events (really read), tasks, conflicts, next action."""
        core = get_core_fn()
        target = _date.fromisoformat(day) if day else datetime.now().astimezone().date()
        now = datetime.now().astimezone()
        start = datetime.combine(target, datetime.min.time(), tzinfo=now.tzinfo)
        end = start + _td(days=1)

        events: List[Any] = []
        failed = False
        try:
            from ..integrations.calendar_provider import get_calendar_provider, read_status
            result = get_calendar_provider(get_settings()).list_events(start, end, limit=100)
            status = read_status(result)
            if status.read_succeeded:
                events = list(result)
            else:
                failed = True
        except Exception as exc:
            log.warning("planner could not read the calendar", extra_fields={"error": str(exc)[:120]})
            failed = True

        return core.planner_service.todays_agenda(
            day=target, now=now, calendar_events=events, calendar_read_failed=failed)

    @router.post("/planner/plan-goal")
    async def plan_goal(body: dict = Body(None)) -> Dict[str, Any]:
        """Break a goal into concrete planner tasks."""
        body = body or {}
        goal = str(body.get("goal") or "").strip()
        if not goal:
            raise HTTPException(status_code=422, detail="a goal needs text")
        project = str(body.get("project") or "").strip()
        service = get_core_fn().planner_service

        goal_clean = goal.rstrip(".")
        seed_titles = [
            f"Define what “{goal_clean}” must include",
            goal_clean,
            f"Verify “{goal_clean}” is done",
        ]
        created = []
        prev_ref = ""
        for title in seed_titles:
            task = service.create_task(
                title, priority="high", project=project,
                source="plan",
                depends_on=[prev_ref] if prev_ref else [],
            )
            created.append(task.as_dict())
            prev_ref = task.task_ref

        get_core_fn().audit.record(
            intent="planner.plan_goal", tool="plan_goal", target=goal_clean,
            risk="low", result="success", detail={"tasks": len(created), "project": project})

        return {
            "goal": goal_clean,
            "project": project,
            "tasks": created,
            "note": (
                "These are saved tasks, in order. Nothing was scheduled on your calendar; "
                "schedule a task separately when you want a time for it."
            ),
        }

    return router
