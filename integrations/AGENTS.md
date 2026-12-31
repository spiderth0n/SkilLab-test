# Testing agent skills with SkilLab-test

This project uses [SkilLab-test](https://github.com/spiderth0n/SkilLab-test) to test agent skills
(folders with a SKILL.md and a cases.yaml).

- Install: `pip install "git+https://github.com/spiderth0n/SkilLab-test@SkilLab-test-V2"`
- After editing any SKILL.md or cases.yaml, run `skillab-test test <skill-folder> --json` and read `data.summary`.
- If a case fails, run `skillab-test explain <case-id> --json`: it gives the first failing step, the trace and advice.
- Before finishing, compare with the baseline: `skillab-test test <skill-folder> --baseline auto --fail-on regression`.
  Do not finish with a regression unless the user agrees.
- To check skill selection across several skills: `skillab-test trigger <skills-folder>` (reads triggers.yaml).
- Every JSON result has `suggestions`. Offer them to the user as numbered next options.
- The default model is `fake` (offline, deterministic). Real models need keys: `-m grok` (XAI_API_KEY),
  `-m claude` (ANTHROPIC_API_KEY), `-m gpt` (OPENAI_API_KEY), `-m ollama:<model>` (local). Ask before spending API credits.
- No shell? Start `skillab-test serve` and use the HTTP API (spec at `/openapi.json`), or the MCP server `skillab-test-mcp`.
