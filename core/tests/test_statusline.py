import json
import os
import subprocess
import sys

from buddy import config
from buddy.agents import installer


def test_statusline_install_wraps_and_restores(tmp_path):
    settings = tmp_path / "settings.json"
    mine = {"type": "command", "command": "echo my-status", "padding": 1}
    settings.write_text(json.dumps({"model": "opus", "statusLine": mine}))
    installer.install_statusline(0, settings)
    installer.install_statusline(0, settings)  # twice must not lose the original
    wrapped = json.loads(settings.read_text())["statusLine"]
    assert "statusline_relay.py" in wrapped["command"] and wrapped["padding"] == 1
    installer.uninstall_statusline(settings)
    assert json.loads(settings.read_text()) == {"model": "opus", "statusLine": mine}


def test_relay_prints_original_or_default(tmp_path):
    env = {**os.environ, "BUDDY_DATA_DIR": str(tmp_path), "BUDDY_PORT": "1"}  # no Buddy listening: must not block
    sample = json.dumps({"model": {"display_name": "Opus"},
                         "rate_limits": {"five_hour": {"used_percentage": 23.5, "resets_at": 1}}})
    relay = str(installer.STATUSLINE)
    out = subprocess.run([sys.executable, relay], input=sample, capture_output=True, text=True, env=env, timeout=15)
    assert out.stdout.strip() == "[Opus] | 5h: 24%"
    (tmp_path / "statusline_original.json").write_text(json.dumps({"command": "echo mine"}))
    out = subprocess.run([sys.executable, relay], input=sample, capture_output=True, text=True, env=env, timeout=15)
    assert out.stdout.strip() == "mine"
