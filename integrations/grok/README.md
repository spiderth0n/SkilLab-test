# Grok

Two different things:

**1. Testing skills ON Grok (Grok as the model under test).** Built in:

~~~bash
export XAI_API_KEY=...
skillab-test test ./my-skill -m grok                 # xai:grok-3-mini by default (SKILLAB_XAI_MODEL to change)
skillab-test test ./my-skill -m xai:grok-4 -m claude # compare models
~~~

**2. Letting a Grok-powered agent USE SkilLab-test.**

- If your Grok client supports MCP, point it at `skillab-test-mcp` (stdio) or `skillab-test mcp --http 8788`
  (Streamable HTTP at `/mcp`), using [`../generic/mcp.json`](../generic/mcp.json).
- Otherwise use function calling: pass [`tools.json`](tools.json) as `tools` to the xAI chat completions API, and when
  Grok calls a function, forward the arguments to the matching HTTP endpoint of `skillab-test serve`
  (`run_tests` -> `POST /v1/test`, `explain_case` -> `POST /v1/explain`, `chat` -> `POST /v1/chat`, see
  [`../openapi.json`](../openapi.json)) or call `skillab_test.Service` directly in Python.

Not tested against the live xAI API (no key was available when this was built). The request format is covered by
offline tests of the OpenAI-compatible client.
