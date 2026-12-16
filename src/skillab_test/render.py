"""Plain-text rendering of service envelopes (ASCII only, so it prints on any console, including Windows)."""

from __future__ import annotations


def _pct(x) -> str:
    return "-" if x is None else f"{float(x) * 100:.0f}%"


def suggestions_block(suggestions: list[str]) -> str:
    if not suggestions:
        return ""
    return "\nNext options:\n" + "\n".join(f"  {i}. {s}" for i, s in enumerate(suggestions, 1))


def render_run(data: dict) -> str:
    s = data["summary"]
    lines = [f"{data['skill']} ({data['kind']}) run {data['run_id']}", f"models: {', '.join(data['models'])}"]
    for e in data["entries"]:
        tag = {"pass": "PASS ", "fail": "FAIL ", "flaky": "FLAKY"}[e["status"]]
        kind = "trigger " if e["kind"] == "trigger" else ""
        lines.append(f"  {tag} {e['passed']}/{e['runs']}  {kind}{e['id']}  [{e['model']}]")
        if e["status"] != "pass":
            if e.get("first_failing_step"):
                lines.append(f"         first failing step: #{e['first_failing_step']}")
            for c in e.get("failed_checks", [])[:4]:
                lines.append(f"         - {c}")
            if e.get("error"):
                lines.append(f"         ! {e['error']}")
    for model, m in s["by_model"].items():
        lines.append(f"  {model}: {m['passed']}/{m['entries']} passing, attempt pass rate {_pct(m['pass_rate'])}")
    lines.append(f"overall: {s['passed']}/{s['total']} passing ({_pct(s['pass_rate'])})")
    if data.get("saved_to"):
        lines.append(f"saved: {data['saved_to']}")
    if data.get("diff"):
        lines.append(render_compare(data["diff"]))
    return "\n".join(lines)


def render_compare(d: dict) -> str:
    sm = d["summary"]
    lines = [
        f"baseline {d['baseline']} -> {d['current']}: {_pct(d.get('pass_rate_before'))} -> {_pct(d.get('pass_rate_after'))}",
        f"  improved {sm['improved']}, regressed {sm['regressed']}, same {sm['same']}, new {sm['new']}, removed {sm['removed']}",
    ]
    for r in d["rows"]:
        if r["status"] != "same":
            lines.append(f"  {r['status'].upper():9} {r['kind']} {r['id']} [{r['model']}] {_pct(r['before'])} -> {_pct(r['after'])}")
    if sm["regression"]:
        lines.append("REGRESSION")
    return "\n".join(lines)


def render_explain(d: dict) -> str:
    if "message" in d:
        return d["message"]
    lines = [f"{d['kind']} {d['id']} [{d['model']}]: {d['status']} ({_pct(d['pass_rate'])})", f"prompt: {d['prompt']}"]
    if d.get("first_failing_step"):
        lines.append(f"first failing step: #{d['first_failing_step']}")
    for c in d.get("failed_checks", []):
        lines.append(f"  - {c}")
    lines.append("trace:")
    lines += [f"  {o}" for o in d.get("trace_outline", [])]
    lines.append(f"advice: {d['advice']}")
    return "\n".join(lines)


def render(env: dict) -> str:
    if not env.get("ok"):
        body = f"error: {env.get('error')}"
    else:
        a, d = env["action"], env.get("data") or {}
        if a in ("test", "trigger", "result") and "entries" in d:
            body = render_run(d)
        elif a == "compare":
            body = render_compare(d)
        elif a == "explain":
            body = render_explain(d)
        elif a == "results":
            runs = d.get("runs", [])
            body = "\n".join(f"  {r['run_id']}  {r['skill']}  {_pct(r['pass_rate'])}  {', '.join(r['models'])}" for r in runs) or "no saved runs yet"
        elif a == "skills":
            body = "\n".join(f"  {s['name']}: {s['description']}" for s in d.get("skills", [])) or "no skills found here"
        elif a == "lint":
            w = d.get("warnings", [])
            body = f"{d['skill']['name']}: " + ("no warnings" if not w else f"{len(w)} warning(s)\n" + "\n".join(f"  - {x}" for x in w))
        elif a == "baseline":
            body = f"baseline saved: {d['saved_to']} (run {d['run_id']}, {_pct(d['pass_rate'])})"
        elif a == "report":
            body = f"report written: {d['index']} ({d['runs']} run(s))"
        elif a == "chat":
            body = d.get("reply", "")
        else:
            body = d.get("message") or ""
    return (body + suggestions_block(env.get("suggestions", []))).strip("\n")
