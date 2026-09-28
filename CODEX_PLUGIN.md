# Install LazyAgent for Codex

This setup installs two parts:

1. `lazyagent` plugin skill for Codex.
2. Local LazyAgent MCP server with 160 tools.

## Windows

Install Git, Python 3.10+, and Codex CLI. Then run:

```powershell
git clone https://github.com/hung1597865420/LazyAgent.git
cd LazyAgent
powershell -ExecutionPolicy Bypass -File .\install-codex-plugin.ps1
```

Start a new Codex thread. Verify with:

```powershell
codex plugin list
```

Expected: `lazyagent@lazyagent` is `installed, enabled`.

## Skill-only install

Use only when LazyAgent MCP is already configured on that machine:

```powershell
powershell -ExecutionPolicy Bypass -File .\install-codex-plugin.ps1 -SkipMcpSetup
```

## Update

```powershell
git pull
powershell -ExecutionPolicy Bypass -File .\install-codex-plugin.ps1
```

The setup leaves runtime profile unchanged. Default profile stays safe/off until the user selects another profile.
