# Use SkilLab-test from any agent

Every interface calls the same core and returns the same envelope, so pick whatever your agent speaks:

| Interface | Start it | Good for |
|---|---|---|
| CLI | `skillab-test test ./my-skill --json` | any agent that can run shell commands (Codex, Claude Code, Cursor, Gemini CLI, Aider...) |
| MCP (stdio) | `skillab-test-mcp` | Claude Desktop/Code, Cursor, Codex, Gemini CLI, any MCP client |
| MCP (Streamable HTTP) | `skillab-test mcp --http 8788` -> `http://127.0.0.1:8788/mcp` | MCP clients that connect over HTTP |
| HTTP/JSON API | `skillab-test serve` -> `http://127.0.0.1:8787`, spec at `/openapi.json` | non-Python agents, plain HTTP clients, ChatGPT Actions, Grok function calling |
| Python | `from skillab_test import Service` | notebooks, scripts, other Python tools |
| Chat | `skillab-test chat` or `POST /v1/chat` or the `chat` MCP tool | people, and agents that prefer plain language |

Envelope: `{"ok": true, "action": "test", "data": {...}, "suggestions": ["explain case x", ...], "error": null}`.
Agents should show `suggestions` to the user as next options.

## Drop-in files

| Agent | File(s) | Where to put them |
|---|---|---|
| Any agent that reads AGENTS.md (Codex, Jules, Amp, Cursor, others) | [`AGENTS.md`](AGENTS.md) | your repo root (or append to your AGENTS.md) |
| Claude (Claude Code / claude.ai skills) | [`claude/skillab-test/SKILL.md`](claude/skillab-test/SKILL.md) | `~/.claude/skills/skillab-test/` or `.claude/skills/` |
| Claude Desktop | [`claude/claude_desktop_config.json`](claude/claude_desktop_config.json) | merge into Claude Desktop's config |
| Claude Code (MCP) | [`claude/.mcp.json`](claude/.mcp.json) | project root |
| Cursor | [`cursor/.cursor/rules/skillab-test.mdc`](cursor/.cursor/rules/skillab-test.mdc), [`cursor/.cursor/mcp.json`](cursor/.cursor/mcp.json) | `.cursor/` in your project |
| Codex CLI | [`codex/config.toml`](codex/config.toml) | merge into `~/.codex/config.toml` |
| Gemini CLI | [`gemini/settings.json`](gemini/settings.json), [`gemini/GEMINI.md`](gemini/GEMINI.md) | `.gemini/settings.json`, project root |
| Grok (xAI API) | [`grok/README.md`](grok/README.md), [`grok/tools.json`](grok/tools.json) | your app that calls the xAI API |
| ChatGPT (Custom GPT Actions / connectors) | [`chatgpt/README.md`](chatgpt/README.md), [`openapi.json`](openapi.json) | GPT editor -> Actions -> import |
| Generic MCP client | [`generic/mcp.json`](generic/mcp.json) | wherever your client keeps MCP servers |

Honest status: the configs follow each tool's documented format, but only the CLI, the HTTP API and the MCP server
themselves are tested (offline, in CI). Loading these files inside each third-party agent has not been tested.

## Plain HTTP (curl)

~~~bash
skillab-test serve &                                   # 127.0.0.1:8787; set SKILLAB_API_TOKEN to require a bearer token
curl -s localhost:8787/v1/test -d '{"skill": "examples/pdf-helper"}'
curl -s localhost:8787/v1/explain -d '{"case": "1"}'
curl -s localhost:8787/v1/chat -d '{"message": "why did case 2 fail?"}'
~~~
