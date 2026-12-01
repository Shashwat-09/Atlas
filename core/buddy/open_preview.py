"""What "open <name>" would open, without opening anything: Settings > Apps and sites uses it to test a spoken name.

It runs the same local rule that a spoken "open ..." runs (rules.parse) and reads the Start menu, the site list and the
folders, but it never starts an app, a browser or a window.
"""
from __future__ import annotations

import re
from typing import Any

from . import db

ALIASES_MAX = 200
ALIAS_NAME_MAX = 60
ALIAS_TARGET_MAX = 200


def alias_error(value: Any) -> str | None:
    """Why a value can't be saved as the 'aliases' setting (spoken name -> app or site), or None."""
    if not isinstance(value, dict):
        return "Apps and sites must be a list of names."
    if len(value) > ALIASES_MAX:
        return f"Keep it to {ALIASES_MAX} names."
    for k, v in value.items():
        if not isinstance(k, str) or not isinstance(v, str) or not k.strip() or not v.strip():
            return "Each name needs an app or site."
        if len(k) > ALIAS_NAME_MAX or len(v) > ALIAS_TARGET_MAX:
            return "That name or target is too long."
        if k != " ".join(k.lower().split()):
            return "Names are saved in lowercase, with single spaces."
    return None


def _said(text: Any) -> str:
    return " ".join(str(text or "").lower().split())


def preview(name: Any, target: Any = None) -> dict[str, Any]:
    """What saying "open <name>" does. With target, as if <name> were saved for <target> (a row not saved yet).

    Returns {ok, kind: app|site|folder|settings|other|none, label, text, match?, url?}."""
    from .router import rules
    from .tools import apps, browser

    said = _said(name)
    if not said:
        return {"ok": False, "kind": "none", "label": "", "text": "Type a name to test."}
    if target is not None and _said(target):
        # A row not saved yet: the same lookup a spoken "open <name>" makes, with this row as the saved names.
        goal = _said(target)
        steps = rules.open_alias(said, {said: goal}) if goal != said else rules.parse(f"open {said}")
    else:
        # Exactly what saying "open <name>" runs, saved names included.
        aliases = rules._saved_names()
        goal = _said(aliases.get(said, said))
        steps = rules.parse(f"open {said}")
    if not steps:
        return {"ok": False, "kind": "none", "label": "",
                "text": f"Nothing on this laptop is called “{goal}”, so Atlas would ask the AI."}
    tool, args = steps[0]
    if tool == "open_app":
        app = apps.resolve_app(str(args.get("name") or goal))
        if not app or app.get("Match") == "guess":
            return {"ok": False, "kind": "none", "label": "",
                    "text": f"No installed app is called “{goal}”, so Atlas would ask the AI."}
        return {"ok": True, "kind": "app", "label": app["Name"], "match": app.get("Match"),
                "text": f"Opens {app['Name']}"}
    if tool == "open_website":
        site = str(args.get("site") or goal)
        url = browser.site_url(site)
        host = re.sub(r"^https?://(?:www\.)?", "", url).split("/")[0]
        where = f" in {browser.BROWSER_LABELS.get(args['browser'], args['browser'])}" if args.get("browser") else ""
        return {"ok": True, "kind": "site", "label": host, "url": url, "text": f"Opens {host}{where}"}
    if tool == "open_path":
        return {"ok": True, "kind": "folder", "label": str(args.get("path")), "text": f"Opens your {args.get('path')} folder"}
    if tool == "open_settings":
        return {"ok": True, "kind": "settings", "label": str(args.get("page")),
                "text": f"Opens Windows Settings at {args.get('page')}"}
    return {"ok": True, "kind": "other", "label": tool, "text": f"Runs {tool.replace('_', ' ')}"}
