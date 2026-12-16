---
name: skillab-test
description: Test, debug and compare agent skills (SKILL.md folders with cases.yaml) using the skillab-test CLI. Use when the user asks to test a skill, check whether a skill triggers, find out why a skill case failed, or compare a skill against its baseline.
---

# Testing skills with skillab-test

1. Make sure the CLI exists: run `skillab-test --version`. If it is missing, ask before installing it with
   `pip install git+https://github.com/spiderth0n/SkilLab-test`.
2. Run `skillab-test test <skill-folder> --json`. Read `data.summary` and `data.entries`.
3. For each failing entry run `skillab-test explain <case-id> --json` and report the first failing step and the advice.
4. If the advice suggests a new description, show it to the user before editing SKILL.md.
5. After edits, rerun with `--baseline auto --fail-on regression` and report improvements and regressions.
6. End with the `suggestions` from the last result as a short numbered list of next options.

Use the offline `fake` model by default. Only use `-m claude`, `-m grok` or `-m gpt` when the user asks, because
those calls cost money and need API keys.
