"""Connect the local Compose workbench to Ollama on the Mac."""
import argparse
from pathlib import Path
import platform

from scripts.config import ROOT, initialize, read_env, update_env


def configure(root: Path):
    from models.settings import Settings

    values = dict(RELAY_PROFILE="mac", COMPOSE_MODEL_SERVICE="docker-desktop",
                  COMPOSE_MODEL_URL="http://host.docker.internal:11434/v1", MODEL_PROVIDER="local",
                  COMPOSE_PROFILES="", COMPOSE_OLLAMA_EXECUTION="", MODEL_ROUTES="{}", MODEL_FALLBACK="")
    initialize(root)
    path = root / ".env"
    Settings.from_env({**read_env(path), **values, "RELAY_COMPOSE": "1",
                       "MODEL_LOCAL_URL": values["COMPOSE_MODEL_URL"], "MODEL_LOCAL_NAME": "",
                       "MODEL_LOCAL_SERVICE": values["COMPOSE_MODEL_SERVICE"]})
    update_env(path, values)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    if (platform.system(), platform.machine()) != ("Darwin", "arm64"):
        parser.exit(1, "Relay requires macOS on Apple Silicon.\n")
    try:
        configure(ROOT)
    except (ValueError, OSError) as error:
        parser.exit(1, f"Compose setup stopped: {error}\n")
    print("Native Ollama connection saved. Run docker compose up -d from this directory.")


if __name__ == "__main__":
    main()
