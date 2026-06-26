# VPS deployment for the Python MCP server

Scope: Python MCP server and host-side voice bridge only. Do not flash or edit
`firmware/` for this deployment.

## Fork

Create the fork in GitHub under `738148680a-png/stackchan-mcp`, then apply the
deployment files from this branch/snapshot. This environment has no GitHub CLI
or logged-in token, so the fork cannot be created automatically here.

```bash
git clone https://github.com/738148680a-png/stackchan-mcp.git
cd stackchan-mcp
git remote add upstream https://github.com/migratorywhale/stackchan-mcp.git
```

## Install path

The service files assume:

```text
/opt/claude-projects/stackchan-mcp
```

Run directory and systemd setup from a root terminal. The `ccpanel` user does
not need sudo.

```bash
mkdir -p /opt/claude-projects
chown ccpanel:ccpanel /opt/claude-projects
```

Then as `ccpanel`:

```bash
cd /opt/claude-projects
git clone https://github.com/738148680a-png/stackchan-mcp.git
cd stackchan-mcp
cp deploy/.env.example .env
nano .env
./deploy/deploy.sh
```

Required `.env` values:

```dotenv
STACKCHAN_IP=          # Stack-chan address reachable from the VPS
MAC_IP=                # VPS address reachable by Stack-chan for audio files
FISH_AUDIO_KEY=        # Fish Audio TTS/ASR key
```

For the gatekeeper:

```dotenv
STACKCHAN_VOICE_WAKE_WORDS=年年
STACKCHAN_GATE_ENABLED=1
STACKCHAN_GATE_PROVIDER=anthropic   # or gemini
STACKCHAN_GATE_MODEL=               # fill with your small Haiku/Flash model id
STACKCHAN_GATE_FALLBACK=drop
ANTHROPIC_API_KEY=
GEMINI_API_KEY=
```

## systemd

From a root terminal:

```bash
install -m 0644 /opt/claude-projects/stackchan-mcp/deploy/stackchan-mcp.service /etc/systemd/system/stackchan-mcp.service
systemctl daemon-reload
systemctl enable --now stackchan-mcp
systemctl status stackchan-mcp
```

Optional voice bridge service:

```bash
install -m 0644 /opt/claude-projects/stackchan-mcp/deploy/stackchan-voice-bridge.service /etc/systemd/system/stackchan-voice-bridge.service
systemctl daemon-reload
systemctl enable --now stackchan-voice-bridge
systemctl status stackchan-voice-bridge
```

Logs:

```bash
journalctl -u stackchan-mcp -f
journalctl -u stackchan-voice-bridge -f
```

## External MCP access

The server command is:

```bash
/opt/claude-projects/stackchan-mcp/.venv/bin/python -m mcp_server.server --http --port 8002
```

This repo's HTTP mode binds locally, so expose it with cc-panel or another
reverse proxy instead of changing core code:

```text
Public HTTPS URL  ->  http://127.0.0.1:8002
MCP endpoint      ->  https://your-domain.example/mcp
```

ChatBox or any client that supports Streamable HTTP MCP should use the public
`/mcp` URL. The MCP server does not store chat history; the client/main model
does. Tool calls such as `stackchan_say`, `stackchan_see`, and
`stackchan_listen` are returned to the client and become part of that chat's
context according to the client's normal MCP behavior.

Health check from the VPS:

```bash
curl -sS -X POST http://127.0.0.1:8002/mcp \
  -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","method":"initialize","id":1,"params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"stackchan-vps-check","version":"0.1"}}}'
```

## Voice bridge gate

The bridge polls Stack-chan's microphone, transcribes ready audio with Fish
Audio, then gates the transcript before waking the main model:

```text
transcript -> wake-word check -> small model gate -> frontend/main model
```

Default wake word is `年年`. If a transcript starts with a configured wake word,
it is forwarded immediately. Otherwise the configured small model decides
whether the speech is intentionally addressed to the robot. Background noise,
television, ads, lyrics, and room conversation are dropped with
`STACKCHAN_GATE_FALLBACK=drop` if the gate model is unavailable.

This only uses remote API calls. No local LLM is loaded on the 2GB VPS.
