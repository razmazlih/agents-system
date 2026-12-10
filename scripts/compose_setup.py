"""Persist the local Compose profile without replacing existing role keys."""
import argparse
from pathlib import Path

from scripts.config import ROOT, initialize, read_env, update_env
from scripts.server_profile import routing


def configure(root: Path, profile: str, model: str | None = None):
    from models.settings import Settings

    if profile == "mac":
        values = {"RELAY_PROFILE": "mac", "COMPOSE_MODEL_SERVICE": "docker-desktop",
                  "COMPOSE_MODEL_URL": "http://host.docker.internal:11434/v1", "MODEL_PROVIDER": "local"}
    else:
        values = routing(profile)
    values.update(COMPOSE_PROFILES=profile if profile in {"cpu", "gpu", "vllm"} else "",
                  COMPOSE_OLLAMA_EXECUTION=profile if profile in {"cpu", "gpu"} else "",
                  MODEL_ROUTES="{}", MODEL_FALLBACK="")
    initialize(root)
    path = root / ".env"
    current = read_env(path)
    if model is not None and profile != "vllm":
        raise ValueError("--model is only for a vLLM served alias. Ollama routing is automatic.")
    effective_name = ""
    if profile == "vllm":
        effective_name = model or current.get("VLLM_SERVED_MODEL_NAME") or current.get("MODEL_LOCAL_NAME") or "local-chat"
        values["VLLM_SERVED_MODEL_NAME"] = effective_name
    effective = {**current, **values}
    Settings.from_env({**effective, "RELAY_COMPOSE": "1", "MODEL_LOCAL_URL": values["COMPOSE_MODEL_URL"],
                       "MODEL_LOCAL_NAME": effective_name,
                       "MODEL_LOCAL_SERVICE": values["COMPOSE_MODEL_SERVICE"]})
    update_env(path, values)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=("cpu", "gpu", "vllm", "mac"))
    parser.add_argument("--model", help="Served alias for the vLLM profile")
    args = parser.parse_args()
    try:
        configure(ROOT, args.profile, args.model)
    except (ValueError, OSError) as error:
        parser.exit(1, f"Compose setup stopped: {error}\n")
    print("Profile saved. Use docker compose up -d or docker compose down from this directory.")


if __name__ == "__main__":
    main()
