# ChatGPT

**Custom GPT Actions.** ChatGPT calls Actions from the internet, so the local API must be reachable over HTTPS:

1. `SKILLAB_API_TOKEN=<long random> skillab-test serve --port 8787`
2. Expose it with a tunnel you trust (for example Cloudflare Tunnel or ngrok). Anyone with the URL and token can run
   your skills' scripts on your machine, so use a token and stop the tunnel when you are done.
3. In the GPT editor: Actions -> Import from URL -> `https://<your-tunnel>/openapi.json` (or paste
   [`../openapi.json`](../openapi.json) and change `servers`). Authentication: API key, Bearer, your token.
4. Instructions for the GPT: "Use runTests to test skills, explainCase for failures, and always offer the
   suggestions from each response as numbered options."

**Connectors / remote MCP.** Where your ChatGPT plan supports remote MCP servers, expose
`skillab-test mcp --http 8788` over HTTPS the same way and add `https://<your-tunnel>/mcp`.

Not tested with ChatGPT itself. The OpenAPI document and the HTTP API are tested offline.
