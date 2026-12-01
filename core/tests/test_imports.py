import importlib
import pkgutil

import buddy


def test_every_module_imports():
    """Catches syntax errors in modules the other tests don't touch (voice, media, API)."""
    failed = []
    for mod in pkgutil.walk_packages(buddy.__path__, "buddy."):
        if mod.name.endswith("hook_relay"):
            continue  # a standalone script
        try:
            importlib.import_module(mod.name)
        except Exception as e:  # pragma: no cover - reported below
            failed.append(f"{mod.name}: {e!r}")
    assert not failed, failed
