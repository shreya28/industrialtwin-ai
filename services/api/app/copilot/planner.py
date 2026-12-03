"""Grounded fallback: answers without a language model.

When no model is configured, the provider fails, or the user's daily token budget is spent,
the question is matched to an intent by keywords, the same tools the model would use are
run, and the answer is rendered from their data by code. It cannot reason or phrase
freely, but everything it says comes straight from a tool result, so it is always grounded.
The evaluation dataset also runs against it, which keeps tool selection and permission
checks testable without a model.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.copilot.tools import MachineRef, ToolContext, ToolRun, run_tool


@dataclass
class Plan:
    intent: str
    calls: list[tuple[str, dict[str, Any]]]
    machine: MachineRef | None = None
    site: str | None = None
    notes: list[str] = field(default_factory=list)


def _has(q: str, *words: str) -> bool:
    return any(re.search(rf"\b{w}", q) for w in words)


def _hours(q: str, default: int) -> int:
    if m := re.search(r"(\d{1,3})\s*(?:h\b|hours?|hrs?)", q):
        return max(1, min(int(m.group(1)), 720))
    if m := re.search(r"(\d{1,2})\s*days?", q):
        return max(1, min(int(m.group(1)) * 24, 720))
    if _has(q, "week"):
        return 168
    return default


def _days(q: str, default: int) -> int:
    if m := re.search(r"(\d{1,3})\s*days?", q):
        return max(1, min(int(m.group(1)), 366))
    if _has(q, "month"):
        return 30
    if _has(q, "week"):
        return 7
    if _has(q, "today", "yesterday"):
        return 1
    return default


def hours_since_midnight(now: datetime) -> int:
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return max(1, int((now - midnight).total_seconds() // 3600) + 1)


async def find_machine(ctx: ToolContext, question: str) -> MachineRef | None:
    q = question.lower()
    machines = await ctx.machines()
    for m in sorted(machines, key=lambda m: -len(m.tag)):
        if re.search(rf"(?<![\w-]){re.escape(m.tag.lower())}(?![\w-])", q):
            return m
    for m in sorted(machines, key=lambda m: -len(m.name)):
        if len(m.name) >= 4 and m.name.lower() in q:
            return m
    return None


def find_site(ctx: ToolContext, question: str) -> str | None:
    q = question.lower()
    for s in ctx.access.sites.values():
        if re.search(rf"(?<![\w-]){re.escape(s.code.lower())}(?![\w-])", q) or (
            len(s.name) >= 4 and s.name.lower() in q
        ):
            return s.code
    return None


async def plan(ctx: ToolContext, question: str, page: dict[str, str] | None = None) -> Plan:
    q = question.lower()
    machine = await find_machine(ctx, question)
    if machine is None and page and page.get("machine_id"):
        machine = await ctx.machine_by_id(page["machine_id"])
    site = find_site(ctx, question)
    if site is None and page and page.get("site_id"):
        site = page["site_id"]
    tag = machine.tag if machine else None
    where: dict[str, Any] = {"site": site} if site else {}

    if m := re.search(r"\binc-?\s?(\d{1,9})\b", q):
        return Plan("incident", [("get_incident", {"incident": f"INC-{m.group(1)}"})])
    if page and page.get("incident_id") and _has(q, "this incident", "incident"):
        return Plan("incident", [("get_incident", {"incident": page["incident_id"]})])

    chart = _has(q, "chart", "plot", "graph", "visuali")
    compare = _has(q, "compare", "comparison", "versus", "vs", "across", "by site", "per site")
    if _has(q, "energy", "power", "kwh", "consumption") and (chart or compare or not tag):
        days = _days(q, 7)
        group = "site" if compare or _has(q, "site") else "period"
        if _has(q, "machine") and not compare:
            group = "machine"
        return Plan(
            "energy",
            [
                ("get_energy_analytics", {"days": days, **({"site": [site]} if site else {})}),
                (
                    "make_chart",
                    {
                        "metric": "energy_kwh",
                        "group_by": group,
                        "days": days,
                        **({"site": [site]} if site else {}),
                    },
                ),
            ],
            site=site,
        )
    if chart or _has(q, "availability", "downtime", "utili[sz]ation", "mtbf", "mttr"):
        metric = (
            "availability_pct"
            if _has(q, "availab")
            else "downtime_hours"
            if _has(q, "downtime")
            else "utilization_pct"
            if _has(q, "utili")
            else "failures"
            if _has(q, "failure")
            else "energy_kwh"
        )
        group = "site" if compare else ("machine" if _has(q, "machine") else "period")
        days = _days(q, 7)
        scope = {"site": [site]} if site else {}
        return Plan(
            "operations",
            [
                ("get_operations_analytics", {"days": days, **scope}),
                ("make_chart", {"metric": metric, "group_by": group, "days": days, **scope}),
            ],
            site=site,
        )

    if tag and _has(q, "why", "diagnos", "abnormal", "explain", "cause", "wrong", "unusual"):
        metrics = ["vibration_mm_s"] if _has(q, "vibrat") else None
        metrics = ["temperature_c"] if _has(q, "temperat", "hot", "heat") else metrics
        trend: dict[str, Any] = {"machine": tag, "hours": _hours(q, 24)}
        if metrics:
            trend["metrics"] = metrics
        return Plan(
            "diagnosis",
            [
                ("get_machine_status", {"machine": tag}),
                ("get_sensor_trend", trend),
                ("get_anomalies", {"machine": tag, "hours": _hours(q, 24)}),
                ("get_failure_risk", {"machine": tag}),
                ("list_alerts", {"machine": tag}),
            ],
            machine=machine,
        )
    if (
        tag
        and _has(q, "health", "degrad", "changed", "change", "trend")
        and _has(q, "hour", "day", "week", "change", "trend", "over")
    ):
        return Plan(
            "health_change",
            [("get_health_change", {"machine": tag, "hours": _hours(q, 24)})],
            machine=machine,
        )
    if _has(q, "maintenance", "service", "repair", "work order", "wo-"):
        target = {"machine": tag} if tag else where
        calls: list[tuple[str, dict[str, Any]]] = [
            ("get_maintenance_recommendations", target),
            ("list_work_orders", {**target, "open": True}),
        ]
        if _has(q, "overdue"):
            calls = [("list_work_orders", {**target, "open": True, "overdue": True})]
        return Plan("maintenance", calls, machine=machine, site=site)
    if _has(q, "incident"):
        args: dict[str, Any] = {**({"machine": tag} if tag else where)}
        if _has(q, "critical"):
            args["severity"] = ["critical"]
        elif _has(q, "high"):
            args["severity"] = ["high", "critical"]
        notes = []
        if _has(q, "today"):
            args["since_hours"] = hours_since_midnight(ctx.now)
            notes.append("'Today' is counted from 00:00 UTC.")
        elif _has(q, "open", "active", "current"):
            args["open"] = True
        else:
            args["since_hours"] = _hours(q, 24 * 7)
        return Plan(
            "incidents", [("list_incidents", args)], machine=machine, site=site, notes=notes
        )
    if _has(q, "alert", "alarm"):
        args = {**({"machine": tag} if tag else where)}
        if _has(q, "critical"):
            args["severity"] = ["critical"]
        return Plan("alerts", [("list_alerts", args)], machine=machine, site=site)
    if _has(q, "anomal"):
        return Plan(
            "anomalies",
            [("get_anomalies", {**({"machine": tag} if tag else where), "hours": _hours(q, 24)})],
            machine=machine,
            site=site,
        )
    if _has(q, "risk", "fail", "rul", "remaining useful", "likely", "worst", "health"):
        args = {"machine": tag} if tag else {**where, "limit": 10}
        return Plan("risk", [("get_failure_risk", args)], machine=machine, site=site)
    if _has(q, "simulat", "optimi", "setpoint", "operating point"):
        if tag:
            return Plan(
                "simulation",
                [("get_simulation_recommendations", {"machine": tag})],
                machine=machine,
            )
        if site:
            return Plan("optimization", [("compare_optimization", {"site": site})], site=site)
    if _has(q, "insight", "changed", "unusual", "baseline"):
        return Plan("insights", [("get_analytics_insights", {"days": _days(q, 7)})])
    if tag:
        return Plan(
            "status",
            [("get_machine_status", {"machine": tag}), ("get_failure_risk", {"machine": tag})],
            machine=machine,
        )
    return Plan("overview", [("get_fleet_overview", {**where, "days": 1})], site=site)


# --- rendering -----------------------------------------------------------------------------


def _num(value: Any, unit: str = "", digits: int = 2) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, float):
        value = round(value, digits)
    return f"{value}{(' ' + unit) if unit else ''}"


def _pct(value: Any) -> str:
    return "n/a" if value is None else f"{round(float(value) * 100)}%"


def _render_prediction(p: dict[str, Any]) -> str:
    rul = "beyond the model horizon" if p.get("rul_capped") else _num(p.get("rul_hours"), "h", 1)
    return (
        f"risk level {p['failure_risk_level']} (model score {_pct(p['failure_risk'])}), "
        f"degradation "
        f"{_num(p['degradation'], digits=3)}, remaining useful life {rul}; model "
        f"{p['model_version']}, confidence {p['confidence']}, made {p['created_at']}"
    )


def _risk(d: dict[str, Any]) -> list[str]:
    if "ranking" in d:
        if not d["ranking"]:
            return [d.get("note") or "No predictions are available."]
        out = [
            "**Machines ranked by predicted failure risk level, then model score** (model "
            "predictions, not measurements). The level compares the score with the model's "
            "calibrated alarm threshold, so a high score can still be level low."
        ]
        for i, r in enumerate(d["ranking"], 1):
            out.append(f"{i}. **{r['tag']}**: {_render_prediction(r)}")
        return out
    stale = " The prediction is stale (older than its refresh interval)." if d.get("stale") else ""
    return [
        f"**{d['tag']}** health {_num(d['health_score'], digits=1)} / 100 ({d['health_status']}). "
        f"Predicted {_render_prediction(d['prediction'])}.{stale}",
        f"Model summary: {d['summary']}" if d.get("summary") else "",
    ]


def _status(d: dict[str, Any]) -> list[str]:
    age = d.get("data_age_minutes")
    lines = [
        f"**{d['tag']} · {d['name']}** ({d['type']}, site {d['site']}) is **{d['state']}**"
        + (f" since {d['state_since']}" if d.get("state_since") else "")
        + ".",
        f"Latest reading {d['last_reading_at'] or 'none'}"
        + (f" ({age} min ago)." if age is not None else "."),
    ]
    if d["state_reasons"]:
        lines.append("Reasons: " + "; ".join(r for r in d["state_reasons"] if r))
    if d["latest"]:
        lines.append(
            "Latest values: " + ", ".join(f"{k} {_num(v)}" for k, v in d["latest"].items())
        )
    return lines


def _trend(d: dict[str, Any]) -> list[str]:
    if not d["metrics"]:
        return [
            f"No readings for {d['tag']} between {d['window']['start']} and {d['window']['end']}."
        ]
    out = [f"**{d['tag']} readings** {d['window']['start']} to {d['window']['end']}:"]
    for metric, s in d["metrics"].items():
        lim = s.get("limits") or {}
        limit_note = ""
        if lim.get("warn_high") is not None:
            limit_note = (
                f"; warning limit {_num(lim['warn_high'])}"
                + (
                    f", alarm {_num(lim['alarm_high'])}"
                    if lim.get("alarm_high") is not None
                    else ""
                )
                + f"; {s['points_above_warn_high']} of {s['points']} points above warning"
            )
        out.append(
            f"- {metric}: {_num(s['first'])} → {_num(s['last'])} (min {_num(s['min'])}, "
            f"max {_num(s['max'])} at {s['max_at']}, mean {_num(s['mean'])}){limit_note}"
        )
    return out


def _anomalies(d: dict[str, Any]) -> list[str]:
    out = []
    latest = d.get("latest_assessment")
    if latest:
        contrib = ", ".join(f"{c['sensor']} {_pct(c['share'])}" for c in latest["top_contributors"])
        out.append(
            f"Latest anomaly assessment ({latest['assessed_at']}): {latest['severity']}, "
            f"{latest['status']}"
            + (f"; top contributing sensors {contrib}" if contrib else "")
            + " (model output: contributions show association, not cause)."
        )
    if not d["episodes"]:
        out.append(f"No anomaly episodes in the last {d['hours']} hours.")
    else:
        out.append(f"{d['episodes_total']} anomaly episode(s) in the last {d['hours']} hours:")
        for e in d["episodes"][:8]:
            contrib = ", ".join(c["sensor"] for c in e["top_contributors"])
            out.append(
                f"- {e['tag']}: {e['severity']} {e['category']} from {e['started_at']}"
                + (f" to {e['ended_at']}" if e["ended_at"] else " (ongoing)")
                + (f"; sensors {contrib}" if contrib else "")
            )
    return out


def _alerts(d: dict[str, Any]) -> list[str]:
    if not d["alerts"]:
        return ["No matching alerts."]
    out = [f"{d['total']} matching alert(s):"]
    for a in d["alerts"][:10]:
        sim = " (simulated)" if a["simulated"] else ""
        inc = f", {a['incident']}" if a["incident"] else ""
        out.append(
            f"- **{a['tag']}** {a['severity']}: {a['title']}{sim}; last seen "
            f"{a['last_seen_at']}, {a['status']}{inc}"
        )
    return out


def _incidents(d: dict[str, Any]) -> list[str]:
    if not d["incidents"]:
        return ["No matching incidents."]
    out = [f"{d['matching']} matching incident(s):"]
    for i in d["incidents"]:
        out.append(
            f"- **{i['ref']}** ({i['severity']}, {i['status']}) {i['tag']}: {i['title']}; "
            f"opened {i['opened_at']}"
            + (f", assigned to {i['assignee']}" if i["assignee"] else ", unassigned")
        )
    if d.get("note"):
        out.append(d["note"])
    return out


def _incident(d: dict[str, Any]) -> list[str]:
    out = [
        f"**{d['ref']}** {d['title']} on {d['tag']}: {d['severity']}, {d['status']}, opened "
        f"{d['opened_at']}" + (f", resolved {d['resolved_at']}" if d["resolved_at"] else "") + ".",
    ]
    if d["description"]:
        out.append(f"Description: {d['description']}")
    if d["alerts"]:
        out.append("Alerts: " + "; ".join(f"{a['title']} ({a['severity']})" for a in d["alerts"]))
    if d["work_orders"]:
        out.append(
            "Work orders: " + "; ".join(f"{w['ref']} {w['status']}" for w in d["work_orders"])
        )
    if d["root_cause"]:
        out.append(f"Recorded root cause: {d['root_cause']}")
    return out


def _work_orders(d: dict[str, Any]) -> list[str]:
    if not d["work_orders"]:
        return ["No matching work orders."]
    out = [f"{d['total']} matching work order(s), soonest due first:"]
    for w in d["work_orders"]:
        due = f"due {w['due_at']}" if w["due_at"] else "no due date"
        out.append(
            f"- **{w['ref']}** {w['tag']}: {w['title']} ({w['priority']}, {w['status']}, {due}"
            + (", **overdue**" if w["overdue"] else "")
            + ")"
        )
    return out


def _maintenance(d: dict[str, Any]) -> list[str]:
    out = []
    if d["predictive"]:
        out.append("**Predictive-maintenance recommendations** (from model predictions):")
        for r in d["predictive"]:
            due = f", due {r['due_at']}" if r["due_at"] else ""
            out.append(
                f"- **{r['tag']}** {r['priority']}: {r['title']}{due}. {r['recommended_action']}"
                + (" (simulated data)" if r["simulated"] else "")
            )
    if d["operational"]:
        out.append("**Operational recommendations** (from analytics):")
        for r in d["operational"]:
            wo = f", work order {r['work_order']}" if r["work_order"] else ""
            out.append(f"- **{r['ref']}** {r['tag']}: {r['title']} ({r['severity']}{wo})")
    if not out:
        out.append(d.get("note") or "No maintenance recommendations.")
    return out


def _fleet(d: dict[str, Any]) -> list[str]:
    out = [f"**Fleet overview** {d['window']['start']} to {d['window']['end']}:"]
    for s in d["sites"]:
        out.append(
            f"- **{s['code']}** {s['name']}: {s['machines']} machines, mean health "
            f"{_num(s['mean_health_pct'], '%', 1)}, max failure risk {_pct(s['max_failure_risk'])}"
            + (f" ({s['riskiest_machine']})" if s.get("riskiest_machine") else "")
            + f", energy {_num(s['energy_kwh'], 'kWh', 1)}, {s['active_alerts']} active alerts, "
            f"{s['open_incidents']} open incidents, {s['overdue_work_orders']} overdue work orders"
        )
    for u in d["unavailable"]:
        out.append(f"Unavailable: {u['metric']} ({u['reason']})")
    return out


def _energy(d: dict[str, Any]) -> list[str]:
    t, sc = d["totals"], d["scope"]
    out = [
        f"**Energy** {sc['start']} to {sc['end']} ({sc['timezone']}): "
        f"{_num(t['energy_kwh'], 'kWh', 1)} in total, average {_num(t['avg_power_kw'], 'kW')}, "
        f"peak {_num(t['peak_power_kw'], 'kW')}; coverage {_num(t['coverage_pct'], '%', 1)}, "
        f"data source {t['data_source']}."
    ]
    for s in d["by_site"]:
        out.append(
            f"- {s['site']}: {_num(s['energy_kwh'], 'kWh', 1)} ({_num(s['share_pct'], '%', 1)})"
        )
    for n in sc["notes"]:
        out.append(f"Note: {n}")
    return out


def _operations(d: dict[str, Any]) -> list[str]:
    t, sc = d["totals"], d["scope"]
    figures = t.get("figures", t)
    out = [
        f"**Operations** {sc['start']} to {sc['end']}: availability "
        f"{_num(figures.get('availability_pct'), '%', 1)}, utilisation "
        f"{_num(figures.get('utilization_pct'), '%', 1)}, downtime "
        f"{_num(figures.get('downtime_hours'), 'h', 1)}."
    ]
    for m in d["most_downtime"][:5]:
        if m["downtime_hours"]:
            out.append(
                f"- {m['tag']}: {_num(m['downtime_hours'], 'h', 1)} downtime, "
                f"availability {_num(m['availability_pct'], '%', 1)}"
            )
    return out


def _health_change(d: dict[str, Any]) -> list[str]:
    if not d["predictions"]:
        return [d["note"]]
    f, last = d["first"], d["last"]
    return [
        f"**{d['tag']}** over the last {d['hours']} hours ({d['predictions']} predictions): "
        f"degradation {_num(f['degradation'], digits=3)} → {_num(last['degradation'], digits=3)} "
        f"(change {_num(d['degradation_change'], digits=3)}), failure risk "
        f"{_pct(f['failure_risk'])} → {_pct(last['failure_risk'])}; highest "
        f"{_pct(d['max_failure_risk'])}; risk levels seen: {', '.join(d['risk_levels_seen'])}.",
        f"Earliest prediction {f['created_at']}, latest {last['created_at']} "
        f"(confidence {last['confidence']}). These are model predictions.",
    ]


def _chart(d: dict[str, Any]) -> list[str]:
    if not d["points_with_data"]:
        return ["The chart has no data for this range."]
    total = f", total {_num(d['total'], d['unit'])}" if d.get("total") is not None else ""
    return [
        f"Chart: {d['chart']} ({d['points']} points; min {_num(d['min'], d['unit'])}, "
        f"max {_num(d['max'], d['unit'])}{total})."
    ]


def _simulation(d: dict[str, Any]) -> list[str]:
    out = [
        f"**Simulated** operating-point recommendations for {d['tag']} (digital twin; "
        f"nothing is applied to the machine). {d['note']}"
    ]
    for item in d["items"]:
        out.append("- " + ", ".join(f"{k} {v}" for k, v in list(item.items())[:6]))
    return out


def _optimization(d: dict[str, Any]) -> list[str]:
    out = ["**Simulated** baseline vs optimised operating points (nothing is applied):"]
    for m in d["machines"]:
        out.append(f"- {m['tag']}: {m['status']}" + (f", {m['detail']}" if m.get("detail") else ""))
    return out


def _insights(d: dict[str, Any]) -> list[str]:
    if not d["insights"]:
        return ["No conditions changed against the baseline."]
    out = [f"Changes against a {d['baseline_days']}-day baseline:"]
    for i in d["insights"]:
        out.append(
            f"- {i.get('tag') or 'site'}: {i['title']} ({i['severity']}, confidence "
            f"{i['confidence']}). {i['explanation']}"
        )
    return out


def _timeline(d: dict[str, Any]) -> list[str]:
    out = [f"Recent events for {d['tag']}:"]
    for e in d["events"]:
        out.append(f"- {e['at']} {e['kind']}: {e['title']}")
    return out


RENDER: dict[str, Callable[[dict[str, Any]], list[str]]] = {
    "get_failure_risk": _risk,
    "get_machine_status": _status,
    "get_sensor_trend": _trend,
    "get_anomalies": _anomalies,
    "list_alerts": _alerts,
    "list_incidents": _incidents,
    "get_incident": _incident,
    "list_work_orders": _work_orders,
    "get_maintenance_recommendations": _maintenance,
    "get_fleet_overview": _fleet,
    "get_energy_analytics": _energy,
    "get_operations_analytics": _operations,
    "get_health_change": _health_change,
    "make_chart": _chart,
    "get_simulation_recommendations": _simulation,
    "compare_optimization": _optimization,
    "get_analytics_insights": _insights,
    "get_machine_timeline": _timeline,
}


def render(runs: list[ToolRun], notes: list[str]) -> str:
    parts: list[str] = []
    for run in runs:
        if not run.ok:
            parts.append(f"Could not get {run.name.replace('_', ' ')}: {run.error}")
            continue
        assert run.output is not None
        lines = [line for line in RENDER[run.name](run.output.data) if line]
        parts.append("\n".join(lines))
    parts.extend(notes)
    return "\n\n".join(parts) if parts else "No data was found for this question."


async def answer_grounded(
    ctx: ToolContext, question: str, page: dict[str, str] | None = None
) -> tuple[Plan, list[ToolRun], str]:
    p = await plan(ctx, question, page)
    runs = [await run_tool(ctx, name, args) for name, args in p.calls]
    return p, runs, render(runs, p.notes)
