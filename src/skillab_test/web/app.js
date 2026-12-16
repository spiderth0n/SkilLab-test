/* SkilLab-test dashboard: no build step, no dependencies. Data comes from data.js (window.SKILLAB_DATA)
   or from result JSON files the user loads. Works offline, at 360px wide and on desktop. */
(function () {
  "use strict";
  var DATA = window.SKILLAB_DATA || { runs: [], diffs: [], title: "SkilLab-test" };
  var state = { sel: 0, filter: "all" };
  var firstFail = (DATA.runs || []).findIndex(function (r) { return r.summary && r.summary.failed > 0; });
  if (firstFail > 0) state.sel = firstFail;

  function h(tag, attrs, kids) {
    var el = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      if (k === "class") el.className = attrs[k];
      else if (k === "text") el.textContent = attrs[k];
      else if (k.indexOf("on") === 0) el.addEventListener(k.slice(2), attrs[k]);
      else el.setAttribute(k, attrs[k]);
    });
    (kids || []).forEach(function (c) { if (c != null) el.appendChild(typeof c === "string" ? document.createTextNode(c) : c); });
    return el;
  }
  function pct(x) { return x == null ? "-" : Math.round(x * 100) + "%"; }
  function $(id) { return document.getElementById(id); }
  function status(e) { return e.pass_rate >= 1 ? "pass" : (e.passed > 0 ? "flaky" : "fail"); }
  function entries(run) {
    return (run.cases || []).map(function (e) { e._kind = "case"; return e; })
      .concat((run.triggers || []).map(function (e) { e._kind = "trigger"; return e; }));
  }
  function bar(rate) { return h("div", { class: "bar" }, [h("i", { style: "width:" + Math.round(rate * 100) + "%" })]); }

  function renderRuns() {
    var box = $("runs");
    box.textContent = "";
    $("empty").hidden = DATA.runs.length > 0;
    $("detail").hidden = DATA.runs.length === 0;
    $("meta").textContent = (DATA.title || "SkilLab-test") + (DATA.generated_at ? " - generated " + DATA.generated_at : "") + " - " + DATA.runs.length + " run(s)";
    DATA.runs.forEach(function (run, i) {
      var s = run.summary || {};
      box.appendChild(h("button", { class: "run" + (i === state.sel ? " sel" : ""), onclick: function () { state.sel = i; render(); } }, [
        h("h3", {}, [h("span", { text: run.skill.name }), h("span", { class: "tag", text: run.kind })]),
        h("div", { class: "muted", text: run.label || run.created_at || "" }),
        bar(s.pass_rate || 0),
        h("div", { class: "muted", text: (s.passed || 0) + "/" + (s.total || 0) + " passing - " + pct(s.pass_rate) + " - " + (run.models || []).join(", ") })
      ]));
    });
  }

  function failText(e) {
    if (e.pass_rate >= 1) return "";
    var a = (e.attempts || []).filter(function (x) { return !x.passed; })[0];
    if (!a) return "";
    if (e._kind === "trigger") return "expected " + (e.expected || "no skill") + ", picked " + (a.selected || "no skill");
    var bad = (a.checks || []).filter(function (c) { return !c.passed && !c.skipped; });
    return (a.first_failing_step ? "first failing step #" + a.first_failing_step + ": " : "") + bad.map(function (c) { return c.name; }).join("; ");
  }

  function renderDetail() {
    var run = DATA.runs[state.sel];
    if (!run) return;
    $("run-title").textContent = run.skill.name + (run.label ? " - " + run.label : "");
    $("run-sub").textContent = run.skill.description + " | run " + run.run_id;
    var models = $("models");
    models.textContent = "";
    var bm = (run.summary || {}).by_model || {};
    Object.keys(bm).forEach(function (m) {
      models.appendChild(h("div", { class: "model" }, [h("span", { text: m }), bar(bm[m].pass_rate), h("span", { text: bm[m].passed + "/" + bm[m].entries + " (" + pct(bm[m].pass_rate) + ")" })]));
    });
    var sg = $("suggestions");
    sg.textContent = "";
    (run.suggestions || []).forEach(function (s) { sg.appendChild(h("span", { text: s })); });
    var list = $("entries");
    list.textContent = "";
    entries(run).filter(function (e) {
      return state.filter === "all" || (state.filter === "pass" ? e.pass_rate >= 1 : e.pass_rate < 1);
    }).forEach(function (e) {
      var st = status(e);
      list.appendChild(h("button", { class: "entry", onclick: function () { openTrace(run, e); } }, [
        h("span", { class: "st " + st, text: st.toUpperCase() }),
        h("strong", { text: e.id }),
        h("span", { class: "tag", text: e._kind + " - " + e.model }),
        h("span", { text: e.passed + "/" + e.runs + " runs" }),
        h("span", { text: pct(e.pass_rate) }),
        h("span", { class: "why", text: e.prompt + (failText(e) ? "  ->  " + failText(e) : "") })
      ]));
    });
    var diffs = (DATA.diffs || []).filter(function (d) { return d.current === run.run_id || d.baseline === run.run_id; });
    $("diff-wrap").hidden = diffs.length === 0;
    var dbox = $("diff");
    dbox.textContent = "";
    diffs.forEach(function (d) {
      dbox.appendChild(h("p", { class: "muted", text: "baseline " + d.baseline + " -> " + d.current + ": " + pct(d.pass_rate_before) + " -> " + pct(d.pass_rate_after) +
        " (improved " + d.summary.improved + ", regressed " + d.summary.regressed + ")" }));
      d.rows.forEach(function (r) {
        dbox.appendChild(h("div", { class: "diff-row" }, [
          h("span", { text: r.kind + " " + r.id + " [" + r.model + "]" }),
          h("span", { class: r.status, text: pct(r.before) + " -> " + pct(r.after) + " " + r.status })
        ]));
      });
    });
  }

  function openTrace(run, e) {
    var dlg = $("trace");
    $("trace-title").textContent = e._kind + " " + e.id + " [" + e.model + "]";
    var tabs = $("attempts");
    tabs.textContent = "";
    function show(i) {
      var a = e.attempts[i];
      Array.prototype.forEach.call(tabs.children, function (b, j) { b.className = "chip" + (j === i ? " on" : ""); });
      var checks = $("checks");
      checks.textContent = "";
      if (e._kind === "trigger") {
        checks.appendChild(h("div", { class: a.passed ? "ok" : "no", text: "expected " + (e.expected || "no skill") + ", selected " + (a.selected || "no skill") }));
      }
      (a.checks || []).forEach(function (c) {
        checks.appendChild(h("div", { class: c.skipped ? "skip" : (c.passed ? "ok" : "no"), text: c.name + " - " + c.detail + (c.step ? " (step " + c.step + ")" : "") }));
      });
      if (a.error) checks.appendChild(h("div", { class: "no", text: a.error }));
      var steps = $("steps");
      steps.textContent = "";
      (a.trace.steps || []).forEach(function (s) {
        var body;
        if (s.type === "model") {
          var calls = (s.tool_calls || []).map(function (t) { return t.name + " " + JSON.stringify(t.arguments); }).join("\n");
          body = [h("div", { class: "kind", text: "model" + (s.ms != null ? " - " + s.ms + " ms" : "") }), h("pre", { text: (s.text || "") + (calls ? (s.text ? "\n" : "") + "-> " + calls : "") })];
        } else {
          body = [h("div", { class: "kind", text: "tool " + s.tool + (s.ok ? "" : " (error)") }), h("pre", { text: JSON.stringify(s.arguments) + "\n" + s.result })];
        }
        steps.appendChild(h("li", { class: s.index === a.first_failing_step ? "failing" : "", value: String(s.index) }, body));
      });
      $("final").textContent = a.trace.final_output || "(none)";
    }
    e.attempts.forEach(function (a, i) {
      tabs.appendChild(h("button", { class: "chip", text: "attempt " + (i + 1) + (a.passed ? " pass" : " fail"), onclick: function () { show(i); } }));
    });
    var firstBad = e.attempts.findIndex(function (a) { return !a.passed; });
    show(firstBad < 0 ? 0 : firstBad);
    if (dlg.showModal) dlg.showModal(); else dlg.setAttribute("open", "");
  }

  function render() { renderRuns(); renderDetail(); }

  document.querySelectorAll("[data-filter]").forEach(function (b) {
    b.addEventListener("click", function () {
      state.filter = b.getAttribute("data-filter");
      document.querySelectorAll("[data-filter]").forEach(function (x) { x.className = "chip" + (x === b ? " on" : ""); });
      renderDetail();
    });
  });

  $("file").addEventListener("change", function (ev) {
    Array.prototype.forEach.call(ev.target.files, function (f) {
      f.text().then(function (txt) {
        try {
          var obj = JSON.parse(txt);
          if (obj.data && obj.data.result) obj = obj.data.result;
          if (obj.rows && obj.summary && "regression" in obj.summary) { DATA.diffs.push(obj); }
          else if (obj.run_id) { DATA.runs.unshift(obj); state.sel = 0; }
          render();
        } catch (err) { alert("Not a SkilLab-test result: " + err); }
      });
    });
  });

  var deferred = null;
  window.addEventListener("beforeinstallprompt", function (e) { e.preventDefault(); deferred = e; $("install").hidden = false; });
  $("install").addEventListener("click", function () { if (deferred) { deferred.prompt(); deferred = null; $("install").hidden = true; } });
  if ("serviceWorker" in navigator && /^https?:$/.test(location.protocol)) {
    navigator.serviceWorker.register("sw.js").catch(function () {});
  }
  render();
})();
