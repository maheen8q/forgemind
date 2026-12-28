"""Deterministic resource-aware parallel task scheduler (CPM + list scheduling).

Zero LLM calls. Explicitly distinguishes:
- person_hours: total work effort across assigned members
- elapsed_hours: wall-clock duration on the project clock
- member availability: productive person-hours per individual
- contingency_reserve_hours: capacity intentionally kept unallocated

Never silently shrinks estimates or drops required tasks when infeasible.
"""

from __future__ import annotations

import re
from graphlib import CycleError, TopologicalSorter

from .planning_schemas import (
    IntegrationCheckpoint,
    MemberAllocation,
    PlanningContext,
    ScheduledTask,
    ScheduleInfeasibility,
    ScheduleResult,
    TaskDraft,
)

_PRIORITY_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3}


def parse_owners(raw: str, known_members: dict[str, str]) -> list[str]:
    """Parse single or shared ownership ('M1', 'M1+M2', 'Member 1, Member 2', 'shared')."""
    text = (raw or "").strip()
    if not text:
        return []
    low = text.casefold()
    if low in ("shared", "team", "all", "everyone"):
        return list(known_members.keys())
    parts = [p.strip() for p in re.split(r"[,+/&]|\band\b", text) if p.strip()]
    resolved: list[str] = []
    id_by_name = {v.casefold(): k for k, v in known_members.items()}
    id_by_id = {k.casefold(): k for k in known_members.keys()}
    for p in parts:
        pl = p.casefold()
        if pl in id_by_id:
            resolved.append(id_by_id[pl])
        elif pl in id_by_name:
            resolved.append(id_by_name[pl])
        else:
            resolved.append(p)
    return list(dict.fromkeys(resolved))


def _task_elapsed(t: TaskDraft, owner_count: int) -> float:
    """Determine task wall-clock duration without assuming perfect divisibility."""
    if t.elapsed_hours is not None and t.elapsed_hours > 0:
        return round(float(t.elapsed_hours), 2)
    ph = float(t.hours or 0.0)
    if owner_count <= 1 or ph <= 0:
        return round(ph, 2)
    # Non-divisible floor: shared work still incurs coordination overhead (~20%).
    return round(max(ph * 0.6, ph / owner_count * 1.2), 2)


def schedule_tasks(
    tasks: list[TaskDraft],
    ctx: PlanningContext | None = None,
    *,
    capacity_hours: float | None = None,
    elapsed_limit_hours: float | None = None,
    reserve_hours: float | None = None,
) -> ScheduleResult:
    """Build a deterministic parallel schedule and report any infeasibility explicitly."""
    infeasibilities: list[ScheduleInfeasibility] = []
    members = list(ctx.team_members) if ctx else []
    known_members = {m.id: m.name for m in members}
    eff_capacity = (
        ctx.total_person_hours if (ctx and ctx.total_person_hours is not None) else capacity_hours
    )
    eff_reserve = (
        ctx.reserve_hours if (ctx and ctx.reserve_hours is not None)
        else (reserve_hours if reserve_hours is not None else 0.0)
    )
    eff_elapsed = (
        ctx.elapsed_hours if (ctx and ctx.elapsed_hours is not None) else elapsed_limit_hours
    )
    usable_capacity = (
        round(max(0.0, eff_capacity - eff_reserve), 2) if eff_capacity is not None else None
    )

    if not tasks:
        return ScheduleResult(
            feasible=False,
            total_capacity_hours=eff_capacity,
            usable_capacity_hours=usable_capacity,
            contingency_reserve_hours=round(eff_reserve, 2),
            elapsed_limit_hours=eff_elapsed,
            infeasibilities=[
                ScheduleInfeasibility(code="EMPTY_PLAN", reason="No tasks to schedule.")
            ],
        )

    by_key: dict[str, TaskDraft] = {}
    dup_keys: list[str] = []
    for t in tasks:
        if t.key in by_key:
            dup_keys.append(t.key)
        by_key[t.key] = t
    if dup_keys:
        infeasibilities.append(ScheduleInfeasibility(
            code="DUPLICATE_TASK_KEY",
            reason=f"Duplicate task key(s): {', '.join(sorted(set(dup_keys)))}",
        ))

    unknown_deps: list[str] = []
    for t in by_key.values():
        for d in t.depends_on:
            if d not in by_key:
                unknown_deps.append(f"{t.key}->{d}")
            elif d == t.key:
                unknown_deps.append(f"{t.key}->{d} (self)")
    if unknown_deps:
        infeasibilities.append(ScheduleInfeasibility(
            code="UNKNOWN_DEPENDENCY",
            reason=f"Unknown or self dependency: {', '.join(unknown_deps)}",
        ))

    try:
        topo = list(TopologicalSorter({
            k: [d for d in t.depends_on if d in by_key and d != k]
            for k, t in by_key.items()
        }).static_order())
    except CycleError as exc:
        cycle = " -> ".join(exc.args[1]) if len(exc.args) > 1 else "cycle"
        infeasibilities.append(ScheduleInfeasibility(
            code="DEPENDENCY_CYCLE",
            reason=f"Circular dependency detected: {cycle}",
        ))
        return ScheduleResult(
            feasible=False,
            total_person_hours=round(sum(float(t.hours or 0.0) for t in by_key.values()), 2),
            total_capacity_hours=eff_capacity,
            usable_capacity_hours=usable_capacity,
            contingency_reserve_hours=round(eff_reserve, 2),
            elapsed_limit_hours=eff_elapsed,
            infeasibilities=infeasibilities,
        )

    # Precompute task owners, person-hours, elapsed duration.
    owners_map: dict[str, list[str]] = {}
    dur_map: dict[str, float] = {}
    ph_map: dict[str, float] = {}
    unknown_owners: list[str] = []
    for k in topo:
        t = by_key[k]
        parsed = parse_owners(t.owner, known_members)
        if known_members:
            bad = [o for o in parsed if o not in known_members]
            if bad:
                unknown_owners.append(f"{k}: {', '.join(bad)}")
        owners_map[k] = parsed
        ph = round(float(t.hours or 0.0), 2)
        ph_map[k] = ph
        dur_map[k] = _task_elapsed(t, max(1, len(parsed)))

    if unknown_owners:
        infeasibilities.append(ScheduleInfeasibility(
            code="UNKNOWN_OWNER",
            reason=f"Task(s) assigned to unknown team member: {'; '.join(unknown_owners)}",
        ))

    # Backward pass for CPM longest remaining downstream duration (priority heuristic).
    dependents: dict[str, list[str]] = {k: [] for k in topo}
    for k, t in by_key.items():
        for d in t.depends_on:
            if d in dependents and d != k:
                dependents[d].append(k)

    rem_len: dict[str, float] = {}
    for k in reversed(topo):
        best_child = max((rem_len[c] for c in dependents[k]), default=0.0)
        rem_len[k] = round(dur_map[k] + best_child, 2)

    # Resource-aware greedy earliest-feasible-start scheduling.
    remaining = set(topo)
    scheduled_map: dict[str, ScheduledTask] = {}
    member_free_at: dict[str, float] = {m_id: 0.0 for m_id in known_members}
    member_allocated: dict[str, float] = {m_id: 0.0 for m_id in known_members}
    member_tasks: dict[str, list[str]] = {m_id: [] for m_id in known_members}

    while remaining:
        ready = [
            k for k in remaining
            if all(d in scheduled_map for d in by_key[k].depends_on if d in by_key and d != k)
        ]
        if not ready:
            break
        # Prefer critical-path tasks first, then higher priority, then task key.
        ready.sort(key=lambda k: (-rem_len[k], _PRIORITY_RANK.get(by_key[k].priority, 9), k))
        k = ready[0]
        remaining.remove(k)
        t = by_key[k]
        valid_deps = [d for d in t.depends_on if d in scheduled_map]
        dep_ready = max((scheduled_map[d].end_hour for d in valid_deps), default=0.0)

        assigned = [o for o in owners_map[k] if o in known_members]
        if assigned:
            owner_free = max(member_free_at[o] for o in assigned)
            start = round(max(dep_ready, owner_free), 2)
        else:
            start = round(dep_ready, 2)
        end = round(start + dur_map[k], 2)

        if assigned:
            share = round(ph_map[k] / len(assigned), 2)
            for o in assigned:
                member_free_at[o] = end
                member_allocated[o] = round(member_allocated[o] + share, 2)
                member_tasks[o].append(k)

        scheduled_map[k] = ScheduledTask(
            key=k,
            title=t.title,
            owner=t.owner or "unassigned",
            owners=owners_map[k],
            person_hours=ph_map[k],
            elapsed_hours=dur_map[k],
            start_hour=start,
            end_hour=end,
            depends_on=valid_deps,
            priority=t.priority,
            category=t.category,
            acceptance=t.acceptance,
        )

    scheduled_list = sorted(scheduled_map.values(), key=lambda st: (st.start_hour, st.end_hour, st.key))

    # Mark tasks overlapping in time with at least one other task as parallel.
    for st in scheduled_list:
        st.is_parallel = any(
            other.key != st.key and other.start_hour < st.end_hour and st.start_hour < other.end_hour
            for other in scheduled_list
        )

    makespan = round(max((st.end_hour for st in scheduled_list), default=0.0), 2)
    total_ph = round(sum(ph_map.values()), 2)

    # Trace critical path backward from the task ending at makespan.
    critical_path: list[str] = []
    if scheduled_list:
        cur = max(scheduled_list, key=lambda st: (st.end_hour, st.elapsed_hours))
        while True:
            critical_path.append(cur.key)
            if not cur.depends_on:
                break
            # Pick prerequisite that ends closest to cur.start_hour (tightest constraint).
            preds = [scheduled_map[d] for d in cur.depends_on if d in scheduled_map]
            if not preds:
                break
            tight = max(preds, key=lambda p: p.end_hour)
            if tight.end_hour == 0 and cur.start_hour > 0:
                break
            cur = tight
        critical_path.reverse()
    crit_set = set(critical_path)
    for st in scheduled_list:
        st.on_critical_path = st.key in crit_set
    crit_hours = round(sum(scheduled_map[k].elapsed_hours for k in critical_path), 2)

    # Member allocations & overload checks.
    allocations: list[MemberAllocation] = []
    bottlenecks: list[str] = []
    for m in members:
        alloc = member_allocated.get(m.id, 0.0)
        rem = round(m.available_hours - alloc, 2)
        util = round(alloc / m.available_hours, 2) if m.available_hours > 0 else 0.0
        over = alloc > m.available_hours + 1e-6
        allocations.append(MemberAllocation(
            member_id=m.id,
            name=m.name,
            available_hours=m.available_hours,
            allocated_person_hours=alloc,
            remaining_hours=rem,
            utilization_ratio=util,
            overloaded=over,
            task_keys=member_tasks.get(m.id, []),
        ))
        if over:
            msg = (
                f"Member {m.id} ({m.name}) allocated {alloc:g}h vs "
                f"{m.available_hours:g}h available (+{alloc - m.available_hours:g}h)."
            )
            bottlenecks.append(msg)
            infeasibilities.append(ScheduleInfeasibility(
                code="MEMBER_OVERLOADED",
                reason=msg,
                details=f"Tasks: {', '.join(member_tasks.get(m.id, []))}",
            ))

    # Capacity & reserve checks (pure arithmetic).
    if eff_capacity is not None:
        if total_ph > eff_capacity + 1e-6:
            infeasibilities.append(ScheduleInfeasibility(
                code="CAPACITY_EXCEEDED",
                reason=(
                    f"Planned effort {total_ph:g} person-hours exceeds total capacity "
                    f"of {eff_capacity:g} person-hours (+{total_ph - eff_capacity:g}h)."
                ),
            ))
        elif usable_capacity is not None and eff_reserve > 0 and total_ph > usable_capacity + 1e-6:
            infeasibilities.append(ScheduleInfeasibility(
                code="RESERVE_INTRUDED",
                reason=(
                    f"Planned effort {total_ph:g} person-hours cuts into the "
                    f"{eff_reserve:g}h contingency reserve (usable: {usable_capacity:g}h)."
                ),
            ))

    # Elapsed deadline check.
    if eff_elapsed is not None and makespan > eff_elapsed + 1e-6:
        infeasibilities.append(ScheduleInfeasibility(
            code="DEADLINE_EXCEEDED",
            reason=(
                f"Scheduled elapsed duration {makespan:g}h exceeds elapsed deadline "
                f"of {eff_elapsed:g}h (+{makespan - eff_elapsed:g}h)."
            ),
            details=f"Critical path: {' -> '.join(critical_path)}",
        ))

    # Identify long-pole tasks as bottlenecks.
    if eff_elapsed and eff_elapsed > 0:
        for st in scheduled_list:
            if st.elapsed_hours > eff_elapsed * 0.35:
                bottlenecks.append(
                    f"Task {st.key} consumes {st.elapsed_hours:g}h "
                    f"({round(st.elapsed_hours / eff_elapsed * 100)}% of elapsed window)."
                )

    # Integration checkpoints at dependency join nodes and final gate.
    checkpoints: list[IntegrationCheckpoint] = []
    for st in scheduled_list:
        if len(st.depends_on) >= 2:
            checkpoints.append(IntegrationCheckpoint(
                hour=st.start_hour,
                label=f"Integration gate before {st.key} ({st.title})",
                task_keys=list(st.depends_on),
            ))
    gate_tasks = [st.key for st in scheduled_list if st.category in ("testing", "deployment", "demo")]
    if gate_tasks:
        gate_hr = min(scheduled_map[k].start_hour for k in gate_tasks)
        checkpoints.append(IntegrationCheckpoint(
            hour=gate_hr,
            label="Final verification, deployment & demo gate",
            task_keys=gate_tasks,
        ))
    checkpoints.sort(key=lambda cp: cp.hour)

    return ScheduleResult(
        feasible=len(infeasibilities) == 0,
        total_person_hours=total_ph,
        usable_capacity_hours=usable_capacity,
        total_capacity_hours=eff_capacity,
        contingency_reserve_hours=round(eff_reserve, 2),
        elapsed_limit_hours=eff_elapsed,
        makespan_hours=makespan,
        critical_path=critical_path,
        critical_path_hours=crit_hours,
        scheduled_tasks=scheduled_list,
        member_allocations=allocations,
        bottlenecks=list(dict.fromkeys(bottlenecks)),
        integration_checkpoints=checkpoints,
        infeasibilities=infeasibilities,
    )
