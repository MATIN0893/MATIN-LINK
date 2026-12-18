# Development

Requirements:
- Windows 10/11
- Python 3.12
- Git

```powershell
python -m pip install -e ".[dev]"
python -m matin_commander.relay.cli
python -m pytest
python -m matin_commander
```

Keep implementation changes inside the project workspace. Do not commit
generated secrets, local settings, or runtime data.

The Relay listens on loopback by default. Remote internet deployments require
a separately configured HTTPS reverse proxy with WebSocket support.
