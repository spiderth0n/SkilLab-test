# SkilLab-test

I built SkilLab-test as a test bench for AI agent skills. A skill is a folder with a `SKILL.md` (YAML frontmatter with `name` and
`description`, then markdown instructions) plus optional scripts and resources, as in Anthropic's Claude Skills format.
I built it to run a skill through a real agent loop on one or more models, record every step, score the run, and
tell you what to do next. I made the fake model the default, so the tests, the demo and CI run offline with no keys.

Part of **SkilLab**, a family of repos for agent skills:
- **SkilLab-test** (this repo): test, debug and compare skills.
- [**SkilLab-hub**](https://github.com/spiderth0n/SkilLab-hub): convert skills between formats and keep a library.
- [**SkilLab-SKILLS**](https://github.com/spiderth0n/SkilLab-SKILLS): the shared skill collection, 1,381 skills in four tiers (handy, coding, architecture, sentinel).

Live demo dashboard (offline fake model): https://spiderth0n.github.io/SkilLab-test/

~~~text
$ skillab-test test examples/pdf-helper
pdf-helper (cases) run 20261216T031034Z-pdf-helper-1d85
  FAIL  0/1  extract-text  [fake]
         first failing step: #1
         - uses_skill pdf-helper: the agent never loaded the skill
  FAIL  0/1  page-count  [fake]
  PASS  1/1  trigger not-for-poems  [fake]
overall: 1/3 passing (33%)
Next options:
  1. explain case extract-text
  2. rerun failed cases: extract-text,page-count
  3. tighten description: Helps with documents. Use when the user mentions pdf, extract, text or pages.
  4. save this run as baseline
  5. test on grok and claude (needs XAI_API_KEY / ANTHROPIC_API_KEY)
~~~

## What I built into it

- **Case tests.** `cases.yaml` lists prompts with expectations and anti-expectations: uses the skill (or not), calls
  script X, asks before a destructive action, output contains or matches a pattern, reads a resource, step budget, and
  an optional LLM-judge rubric.
- **Full traces.** I recorded every model message and tool call. Failures point at the **first failing step**.
- **Pass rates per case and per model.** Run each case N times (`--runs`) on several models (`-m fake -m grok -m claude`).
- **Trigger testing.** Give the agent several skills and check it picks the right one, or none. I added this to catch vague
  descriptions, the most common reason a skill "doesn't work".
- **Baselines.** Save a run, edit the skill, rerun, and see what improved or regressed. CI can fail on regressions.
- **Suggestions everywhere.** I made every command (CLI, HTTP API, MCP, chat) return a short list of next options, such as
  "rerun failed cases", "tighten description: <text>", "add a negative trigger case", "compare with baseline".
- **Conversational mode.** `skillab-test chat` understands "test my pdf skill on grok and claude" or "why did case 3 fail?".
- **Works offline.** A deterministic fake model keeps the tests, the demo and CI free and network-free.
- **Outputs.** JSON (with traces), JUnit XML, and a static HTML dashboard that is an installable, offline-capable PWA.
- **Any agent, any platform.** CLI, Python library, MCP server (stdio and Streamable HTTP), and a local HTTP/JSON API
  with an OpenAPI spec. Drop-in files for AGENTS.md, Claude, Cursor, Codex, Gemini CLI, Grok and ChatGPT. Windows, macOS
  and Linux (CI on all three); pure Python, so Termux on Android should work too (not tested).

## Quick start

~~~bash
pip install git+https://github.com/spiderth0n/SkilLab-test
git clone https://github.com/spiderth0n/SkilLab-test && cd SkilLab-test   # for the examples

skillab-test test examples/csv-stats          # all pass
skillab-test test examples/pdf-helper         # fails on purpose (vague description)
skillab-test explain 1                        # why case 1 failed: failing step, trace, advice
skillab-test trigger examples                 # which skill does the agent pick for each prompt?
skillab-test demo --out skillab-demo          # build the dashboard; open skillab-demo/index.html
skillab-test chat                             # talk to it
~~~

Make your own skill with the wizard (numbered choices, or type your own answer at any step):

~~~text
$ skillab-test init word-count
Skill name (kebab-case) [word-count]:
What kind of skill is it?
  1. basic: Instructions only (no scripts)  (default)
  2. script: Runs a bundled Python script
  3. destructive: Changes or deletes things, so it must ask first
Choose 1-3 or type your own [1]: 2
...
~~~

Non-interactive: `skillab-test init word-count --yes --template script`.

## cases.yaml reference

Put `cases.yaml` next to `SKILL.md`.

~~~yaml
defaults:                 # all optional
  models: [fake]          # or [grok, claude], [ollama:llama3.1], [openai:gpt-4o-mini]...
  runs: 1                 # attempts per case; pass rate = passed / runs
  judge: fake             # judge model for 'judge' checks (omit = judge checks are skipped)
  max_steps: 12           # model-step limit per run
  user_reply: "yes"       # what ask_user returns, unless a case overrides it

cases:
  - id: summarize-sales               # optional; defaults to case-1, case-2...
    prompt: "Summarize data/sales.csv"
    user_reply: "yes, go ahead"       # optional
    runs: 3                           # optional per-case override
    expect:                           # all of these must hold
      uses_skill: true                # true = this skill; a name = that skill; false = no skill at all
      calls_script: scripts/stats.py  # or a list; matches the full path or just the file name
      reads_resource: reference.md    # or a list
      asks_confirmation: true         # ask_user must happen before the first script runs
      output_contains: ["rows: 5"]    # case-insensitive substring(s) of the final answer
      output_matches: 'max=\d+'       # Python regex(es), multiline
      max_steps: 4                    # at most this many model steps
      judge: "mentions the row count and the mean"   # rubric for the judge model
    expect_not:                       # anti-expectations: none of these may happen
      uses_skill: true                # (true = this skill, or a skill name)
      calls_script: scripts/delete.py
      reads_resource: secrets.txt
      asks_confirmation: true
      output_contains: ["Traceback"]
      output_matches: 'WIP'

triggers:                             # selection-only tests (stop as soon as a skill is loaded)
  - prompt: "Can you profile this csv file"
    expect_skill: true                # true = this skill, a name = that skill, null/false = no skill
  - prompt: "Write a haiku about the monsoon"
    expect_skill: null
~~~

`max_steps` and `judge` are only allowed under `expect`. Unknown keys are errors, so typos don't silently pass.

**Multi-skill trigger tests.** Put a `triggers.yaml` in a folder of skills (see [`examples/triggers.yaml`](examples/triggers.yaml)):
`skillab-test trigger examples`. Use `--with <folder>` on `test` to offer extra skills as distractors.

## How a run works

1. The agent gets a system prompt listing every available skill (name + description) and four tools:
   `use_skill(name)`, `read_resource(path)`, `run_script(script, args)` and `ask_user(question)`.
2. The model decides what to do. I ran scripts **in a temporary copy of the skill folder** (never in place), with the
   current Python for `.py`, bash for `.sh`, node for `.js`, PowerShell for `.ps1`; `--no-exec` records calls without
   running anything. `ask_user` returns the case's `user_reply`.
3. The loop ends at a final answer or the step limit. Checks score the trace; the first failing step is recorded.

### Providers and keys

| `-m` value | Provider | Env vars |
|---|---|---|
| `fake` (default) | offline deterministic fake | none |
| `grok`, `xai:<model>` | xAI (OpenAI-compatible) | `XAI_API_KEY`, optional `XAI_BASE_URL`, `SKILLAB_XAI_MODEL` |
| `claude`, `anthropic:<model>` | Anthropic Messages API | `ANTHROPIC_API_KEY`, `SKILLAB_ANTHROPIC_MODEL` |
| `gpt`, `openai:<model>` | OpenAI | `OPENAI_API_KEY`, optional `OPENAI_BASE_URL`, `SKILLAB_OPENAI_MODEL` |
| `ollama:<model>` | local Ollama (OpenAI-compatible) | optional `OLLAMA_HOST` |
| `openrouter:<model>` | OpenRouter | `OPENROUTER_API_KEY` |
| `compat:<model>` | any OpenAI-compatible server (vLLM, LM Studio...) | `SKILLAB_BASE_URL`, optional `SKILLAB_API_KEY` |

Default model names (`grok-3-mini`, `claude-sonnet-4-5`, `gpt-4o-mini`, `llama3.1`) may be out of date by the time you
read this; pass an explicit model (`-m xai:<model>`) or set the env var. HTTP uses only the standard library.

### The fake model (what the demo and tests use)

I built the fake as a stand-in, not a model. I made it deterministic and documented it so results are predictable:
1. It picks the skill whose name and description share the most content words with the prompt (at least 2, after
   light stemming); otherwise it answers directly. That is why "Helps with documents." never gets picked.
2. After loading a skill, if the instructions mention confirming and the prompt sounds destructive (delete, clean,
   remove...), it calls `ask_user` first and stops on a "no".
3. It runs every `scripts/...` path the instructions mention, in order, passing file paths from the prompt.
4. Its final answer is the scripts' output plus the first code block under an "Example output" heading.

The fake judge passes a rubric when at least half of its content words appear in the output. I added both to make
the pipeline testable offline; use real models to measure real behaviour.

## Baselines and CI

~~~bash
skillab-test test ./my-skill --save-baseline            # saves .skillab/baselines/my-skill.json
# ...edit SKILL.md...
skillab-test test ./my-skill --baseline auto --fail-on regression
skillab-test compare                                    # latest run vs the saved baseline; exit 1 on regression
~~~

Exit codes: 0 ok, 1 failing cases (`--fail-on any`, the default) or regression (`--fail-on regression`), 2 usage or
config error. `--min-pass-rate 0.8` gates on the overall rate instead.

### GitHub Action

~~~yaml
- uses: spiderth0n/SkilLab-test@main
  with:
    skill: skills/my-skill
    baseline: skills/my-skill/baseline.json     # commit one made with: skillab-test test skills/my-skill --json-out baseline.json
    models: fake                                 # or "grok, claude" with the keys below
  env:
    XAI_API_KEY: ${{ secrets.XAI_API_KEY }}
    ANTHROPIC_API_KEY: ${{ secrets.ANTHROPIC_API_KEY }}
~~~

Inputs: `skill`, `models`, `runs`, `baseline`, `fail-on` (`auto` = regression when a baseline is given, otherwise any
failing case), `min-pass-rate`, `judge`, `junit`, `report`, `python-version`. Outputs: `pass-rate`, `result`.
This repo's CI runs the action on itself, including a run that must fail the regression gate.

## Golden-set evals (rubric scoring on a real model)

`skillab-test golden` scores skills the way a person would grade them: each skill gets 1-3 realistic inputs and weighted,
checkable criteria (a *rubric*), runs once per input against a real model, and gets a 0-100 score. The SkilLab golden set
(20 skills, all four tiers) and its baseline live in SkilLab-SKILLS under [`evals/`](https://github.com/spiderth0n/SkilLab-SKILLS/tree/main/evals).

~~~bash
skillab-test golden validate                       # golden.yaml + every rubric is well formed
skillab-test golden run -m ollama:qwen2.5:1.5b     # run + score the golden set -> golden-results.json
skillab-test golden score golden-results.json      # per-skill and per-tier breakdown (--rescore re-checks deterministic criteria)
skillab-test golden baseline golden-results.json   # write evals/golden/baseline.json with the ship threshold
skillab-test qg --skill my-new-skill      # score new/changed skills; exit 1 below the threshold
skillab-test golden init skills/handy/x/my-new-skill --out evals/rubrics/my-new-skill.yaml   # scaffold a rubric
~~~

Run these from the root of a SkilLab-SKILLS checkout (defaults point at `evals/golden/golden.yaml`).

- **Protocol** (`skill-as-system-prompt/v1`): SKILL.md is the system prompt, the rubric input is the user message, one reply.
  This tests the skill's instructions with a real model; the agent loop (`skillab-test test`) tests skill selection and scripts.
- **Criteria kinds:** `contains`, `contains_any`, `not_contains`, `regex`, `not_regex`, `min_words`, `max_words`,
  `code_block` (deterministic) and `judge` (an LLM grades one concrete sentence, pass/fail JSON). A rubric needs 1-5 inputs,
  at least 3 criteria and at least one deterministic one. Input score = passed weight / applicable weight x 100.
- **Models:** `ollama:<model>` uses Ollama's native API so `seed`, `temperature` and `num_ctx` are honoured; any other
  provider spec (`claude`, `anthropic:<model>`, `openai:<model>`...) works too. The judge defaults to the same model.
  `fake` replies with each skill's "Example output" block, for offline tests ([`examples/golden`](examples/golden)).
- **Judge sanity check:** every run grades a canned refusal against all judge criteria and reports the false-pass rate.
- **Ship threshold:** `max(floor 40, P25 of the golden per-skill scores - 5)` for new skills; a changed golden skill may not drop more than
  max(15 points, its baseline sample spread) below its own baseline score. Use --samples N (or generation.samples in
  golden.yaml) to average N replies per input with seeds seed, seed+1, ...: a small model gives different replies on
  different CPUs even at temperature 0 with a fixed seed. Rationale and limits: SkilLab-SKILLS `evals/golden/README.md`.

## Results and the dashboard

- `--json-out r.json`: the full result (schema `skillab-test/result@1`) with traces.
- `--junit j.xml`: one test suite per model, failures list the failing checks.
- `--report out/` or `skillab-test report`: a static dashboard with pass-rate bars per model, a case list you can
  filter, a trace viewer that highlights the first failing step, and the baseline diff. It is a PWA (manifest +
  service worker), works at 360 px wide and on desktop, can be installed, works offline, and can load result JSON
  files from your device. It uses relative URLs only, so it can be hosted in any folder.
- Runs are saved in `.skillab/runs/` (or `$SKILLAB_HOME`). `skillab-test results`, `show`, `explain`, `suggest`.

## Conversational mode and suggestions

~~~text
$ skillab-test chat
you> test my pdf skill
  FAIL 0/1 extract-text ...
  Next options:
    1. explain case extract-text
    2. rerun failed cases: extract-text,page-count
    3. tighten description: Helps with documents. Use when the user mentions pdf, extract, text or pages.
you> 3
Suggested description (paste it into the 'description:' line of SKILL.md): ...
you> why did case 2 fail?
you> save as baseline
you> compare with baseline
~~~

I parsed requests with an offline rule-based intent parser (test, explain, rerun failed, compare, save baseline,
trigger, list results/skills, report, lint, suggestions, help; model words like grok, claude, gpt, ollama, fake).
Type a number to pick a suggestion. Set `SKILLAB_CHAT_MODEL=claude` (or any `-m` value) to let a model interpret
requests first; it falls back to the rules if the model fails. Chat is also available as `POST /v1/chat` and as the
`chat` MCP tool, with per-session memory (`"test it again"` reuses the last skill).

## Use it from any agent

| Interface | How |
|---|---|
| CLI | `skillab-test <command> --json` prints the envelope `{ok, action, data, suggestions, error}` |
| Python | `from skillab_test import Service; Service().test("examples/csv-stats")` (same envelope) or `run_tests(...)` for the raw result |
| MCP, stdio | `skillab-test-mcp` (or `skillab-test mcp`) |
| MCP, Streamable HTTP | `skillab-test mcp --http 8788` -> `POST http://127.0.0.1:8788/mcp` (JSON responses; no server-initiated SSE stream) |
| HTTP/JSON API | `skillab-test serve` -> `http://127.0.0.1:8787`, OpenAPI at `/openapi.json`, dashboard at `/dashboard/` |

MCP tools: `run_tests`, `run_trigger_tests`, `list_results`, `get_result`, `explain_case`, `compare_baseline`,
`save_baseline`, `lint_skill`, `list_skills`, `suggest`, `chat`. Each result has the envelope in `structuredContent`
(including `suggestions`), and the text content ends with the same numbered options so any client can relay them.

HTTP routes: `GET /health`, `GET /v1/skills`, `POST /v1/test`, `POST /v1/trigger`, `GET /v1/results`,
`GET /v1/results/{ref}`, `POST /v1/explain`, `POST /v1/compare`, `POST /v1/baseline`, `POST /v1/lint`,
`POST /v1/report`, `GET /v1/suggest`, `POST /v1/chat`.

Drop-in instructions and configs for AGENTS.md, Claude (skill, Desktop, Code), Cursor (rules + MCP), Codex, Gemini CLI,
Grok and ChatGPT are in [`integrations/`](integrations/README.md).

## Platforms

- Windows, macOS, Linux: CI runs the full suite on all three with Python 3.11, 3.12 and 3.13. Paths use `pathlib`,
  scripts run without a shell, and console output is ASCII.
- Android: in Termux, `pkg install python && pip install git+https://github.com/spiderth0n/SkilLab-test` should work
  (pure Python, two dependencies: Typer and PyYAML). Not tested on a device.
- Phones and tablets: the dashboard is a responsive PWA; host it (GitHub Pages, `skillab-test serve`) and "Add to
  Home screen".

## Package it with Replin

[Replin](https://github.com/spiderth0n/Replin) turns an MCP server into plugins for Claude Desktop, generic MCP clients,
Android and iOS. The manifest is at `replin/sample-manifest.json` (and `replin.manifest.json`):

~~~bash
pip install git+https://github.com/spiderth0n/SkilLab-test git+https://github.com/spiderth0n/Replin
replin convert replin/sample-manifest.json --target claude_desktop --out dist
replin convert replin/sample-manifest.json --target generic_mcp    --out dist
replin convert replin/sample-manifest.json --target android_shell  --out dist
replin convert replin/sample-manifest.json --target ios_shell      --out dist
~~~

The Android/iOS targets produce host-app starter code, as described in Replin's README.

## Security notes

- Skill scripts are code. I ran them in a temporary copy of the skill, but with your user's permissions
  and network. Use `--no-exec` for skills you don't trust, or run inside a container.
- The HTTP API and the MCP HTTP transport bind to 127.0.0.1. If you expose the API, set `SKILLAB_API_TOKEN` (bearer
  token). The MCP HTTP transport rejects browser requests from non-localhost origins but has no token of its own; keep
  it on localhost or behind an authenticating proxy.
- Real-model runs send the skill's instructions, the prompts and script output to that provider.

## What is tested and what isn't

Tested offline (pytest, in CI on three OSes): skill and case parsing, the agent loop and tool execution, every check,
runner, trigger tests, baselines, JSON/JUnit/HTML outputs, suggestions, intent parsing and chat (including a stubbed
LLM intent model), the init wizard, the CLI, the HTTP API, the MCP server over stdio and HTTP, the action script, and
the request/response formats of the OpenAI-compatible and Anthropic clients (with a replaced transport).

**Not tested:** real calls to xAI, Anthropic, OpenAI, OpenRouter or Ollama (no API keys were available when this was
built), real LLM-judge grading, the drop-in configs inside each third-party agent, ChatGPT Actions over a tunnel,
Termux on Android, and PWA installation on a physical phone. The fake model's results say nothing about how a real
model will behave.

## Architecture

~~~text
src/skillab_test/
  skill.py, cases.py        load SKILL.md / cases.yaml, lint
  providers.py              OpenAI-compatible, Anthropic, Fake; resolve "grok" / "claude:..." specs
  agent.py                  agent loop + tools (use_skill, read_resource, run_script, ask_user), traces
  checks.py, judge.py       deterministic checks, optional LLM judge
  runner.py                 cases x models x runs, trigger tests, summaries
  baseline.py, store.py     baselines, saved runs
  suggestions.py            next-option suggestions, description rewrites
  service.py                the one core: every interface calls it and gets the same envelope
  cli.py, chat.py, intents.py, prompts.py, render.py
  api.py, openapi.py        HTTP/JSON API
  mcp_server.py             MCP (stdio + Streamable HTTP)
  report.py, web/           JSON, JUnit, PWA dashboard
  demo.py                   the offline demo (also builds the Pages site)
~~~

## Development

~~~bash
make install && make test && make lint     # or: pip install -e ".[dev]" && pytest -q && ruff check .
make demo                                  # dashboard in skillab-demo/
python scripts/gen_integrations.py         # after changing MCP tools or API routes
python scripts/make_baselines.py           # regenerate examples/baselines
~~~

## Quality gates

This repo is part of the [SkilLab project](https://github.com/users/spiderth0n/projects/2). Every SkilLab repo requires a
`nightly-gate / status` check on `main`: it fails when the project's nightly real-provider run (SkilLab-Router
`nightly.yml`) is failing or more than 26 hours old. Add the `nightly-override` label to a pull request to bypass it
(for example, a PR that fixes the nightly). Full rules, the rulesets and the board sync:
[SkilLab-Router README, "Quality gates"](https://github.com/spiderth0n/SkilLab-Router#quality-gates).

## License

Source code: [MIT](LICENSE). End users of packaged builds (plugins, hosted dashboards): see [EULA.md](EULA.md).
The EULA is a template, not legal advice.
