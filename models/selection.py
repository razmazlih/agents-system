"""Private, durable native Ollama model preference."""

import os
import stat
from pathlib import Path
from tempfile import NamedTemporaryFile

from .settings import _local_model


FILE_NAME = "selected-ollama-model"
AUTO_MODEL_SELECTION = "auto"


def read_model_selection(data_dir):
    if data_dir is None:
        return None
    path = Path(data_dir) / FILE_NAME
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    except OSError:
        raise ValueError("Cannot read the saved Ollama model choice") from None
    try:
        with os.fdopen(fd, encoding="utf-8") as stream:
            mode = os.fstat(stream.fileno()).st_mode
            if not stat.S_ISREG(mode) or stat.S_IMODE(mode) & 0o077:
                raise ValueError("Invalid model preference file")
            return _local_model(stream.read(202).removesuffix("\n"))
    except (OSError, ValueError):
        raise ValueError("Cannot read the saved Ollama model choice") from None


def write_model_selection(data_dir, name):
    if data_dir is None:
        raise OSError("No local state directory")
    directory = Path(data_dir)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory, prefix=".ollama-", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(_local_model(name) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(temporary, directory / FILE_NAME)
        finally:
            temporary.unlink(missing_ok=True)
