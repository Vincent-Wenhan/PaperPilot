"""Server-side model defaults and credentials for a local workbench session."""

import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import RLock

from backend.errors import InvalidArgumentError
from config import PROJECT_ROOT

LLM_CONFIG_FILE = PROJECT_ROOT / "llm_config.json"
_lock = RLock()


def _load_config() -> dict:
    try:
        data = json.loads(LLM_CONFIG_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise InvalidArgumentError("Could not read saved model settings.") from exc
    if not isinstance(data, dict):
        raise InvalidArgumentError("Invalid saved model settings.")
    return data


DEFAULT_ENDPOINT = "https://api.openai.com/v1"


def _endpoint(config: dict) -> str:
    return config.get("base_url") or os.getenv("LLM_BASE_URL") or DEFAULT_ENDPOINT


def _key(config: dict, endpoint: str) -> str:
    env_key = os.getenv("LLM_API_KEY", "").strip()
    env_url = os.getenv("LLM_BASE_URL") or DEFAULT_ENDPOINT
    if env_key and endpoint.rstrip("/") == env_url.rstrip("/"):
        return env_key
    saved_url = config.get("credential_base_url") or _endpoint(config)
    if endpoint.rstrip("/") != saved_url.rstrip("/"):
        return ""
    try:
        import keyring

        value = keyring.get_password("paperpilot", "llm_api_key")
    except Exception:
        value = None
    return value or str(config.get("api_key") or "")


def defaults() -> dict:
    config = _load_config()
    endpoint = _endpoint(config)
    return {
        "api_key": _key(config, endpoint),
        "base_url": endpoint,
        "model": config.get("model") or os.getenv("LLM_MODEL") or "gpt-4o-mini",
        "implementation_model": config.get("implementation_model")
        or os.getenv("LLM_IMPLEMENTATION_MODEL", ""),
    }


def resolve_key(supplied: str, endpoint: str) -> str:
    if supplied and not supplied.startswith("•"):
        return supplied
    config = _load_config()
    return _key(config, endpoint or _endpoint(config))


def save_settings(
    base_url: str, model: str, implementation_model: str, key: str = ""
) -> None:
    with _lock:
        existing = _load_config()
        # Old installations may have a plaintext secret. Migrate before replacing the file.
        value = (key if key and not key.startswith("•") else "") or existing.get(
            "api_key"
        )
        if value:
            try:
                import keyring

                keyring.set_password("paperpilot", "llm_api_key", value)
            except Exception as exc:
                raise InvalidArgumentError(
                    "An OS keyring is required to save a key. Use a session key or LLM_API_KEY."
                ) from exc
        credential_url = (
            (base_url or _endpoint(existing))
            if key and not key.startswith("•")
            else (existing.get("credential_base_url") or _endpoint(existing))
        )
        data = {
            "credential_base_url": credential_url,
            "base_url": base_url,
            "model": model,
            "implementation_model": implementation_model,
        }
        tmp = None
        try:
            with NamedTemporaryFile(
                "w", dir=LLM_CONFIG_FILE.parent, delete=False, encoding="utf-8"
            ) as out:
                tmp = Path(out.name)
                json.dump(data, out, indent=2, ensure_ascii=False)
            tmp.replace(LLM_CONFIG_FILE)
        finally:
            if tmp:
                tmp.unlink(missing_ok=True)
