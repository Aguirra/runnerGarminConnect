from __future__ import annotations

import os
from pathlib import Path
from typing import Any
import sys
import yaml

# In-process cache. Call invalidate_cache() after saving/importing rules.
_RULES_CACHE: dict[str, Any] | None = None

APP_DIR_NAME = "RunPlannerPro"
RULES_FILE_NAME = "rules.yaml"  # user-custom rules written to %APPDATA%\RunPlannerPro
# DEFAULT_RULES_FILE = Path(__file__).resolve().parent / "rules_default.yaml"

def resource_path(relative_path: str) -> Path:
    """
    Resolve caminhos em dev e em PyInstaller (--onefile).
    - Quando empacotado: sys._MEIPASS aponta para a pasta temporária com os arquivos extraídos.
    - Em dev: usa a pasta raiz do projeto (um nível acima de /treinos).
    """
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return (base / relative_path).resolve()

DEFAULT_RULES_FILE = resource_path("treinos/rules_default.yaml")

def get_user_rules_path() -> Path:
    appdata = os.getenv("APPDATA")
    if appdata:
        return Path(appdata) / APP_DIR_NAME / RULES_FILE_NAME
    # Fallback when APPDATA isn't set (non-Windows runs)
    return Path.home() / f".{APP_DIR_NAME.lower()}" / RULES_FILE_NAME


def ensure_user_dir() -> Path:
    p = get_user_rules_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    return p.parent


def invalidate_cache() -> None:
    global _RULES_CACHE
    _RULES_CACHE = None


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_default_rules() -> dict[str, Any]:
    if DEFAULT_RULES_FILE.exists():
        return yaml.safe_load(DEFAULT_RULES_FILE.read_text(encoding="utf-8")) or {}
    # Safe minimal fallback
    return {
        "strides": {
            "keywords": ["stride", "strides"],
            "default_reps": 4,
            "default_dist_m": 100,
            "default_recovery": "60sec",
        },
        "progressivo": {
            "keywords": ["progressivo", "progressiva"],
            "split_pct": [60, 30, 10],
            "warmup": "lap",
            "cooldown": "lap",
        },
        "fartlek": {
            "keywords": ["fartlek"],
            "default_reps": 10,
            "default_on": "60sec",
            "default_off": "60sec",
            "warmup": "10min",
            "cooldown": "10min",
        },
    }


def load_rules() -> dict[str, Any]:
    global _RULES_CACHE
    if _RULES_CACHE is not None:
        return _RULES_CACHE

    rules = load_default_rules()
    user_path = get_user_rules_path()
    if user_path.exists():
        try:
            user_rules = yaml.safe_load(user_path.read_text(encoding="utf-8")) or {}
            if isinstance(user_rules, dict):
                rules = _deep_merge(rules, user_rules)
        except Exception:
            # Keep defaults
            pass

    _RULES_CACHE = rules
    return rules


def save_rules(rules: dict[str, Any]) -> Path:
    ensure_user_dir()
    p = get_user_rules_path()
    p.write_text(yaml.safe_dump(rules, sort_keys=False, allow_unicode=True), encoding="utf-8")
    invalidate_cache()
    return p


def reset_user_rules() -> None:
    p = get_user_rules_path()
    if p.exists():
        p.unlink()
    invalidate_cache()
