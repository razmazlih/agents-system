"""Operator-selected local model identity shared by acceptance checks."""

from dataclasses import dataclass
import re

from lab.local_inventory import inspect_inventory, validate_inventory_target


@dataclass(frozen=True)
class AcceptanceProfile:
    model: str = "qwen2.5:7b"
    endpoint: str = "http://127.0.0.1:11434/v1"
    expected_digest: str | None = None

    def __post_init__(self):
        validate_inventory_target(self.endpoint, (self.model,))
        if self.expected_digest is not None and (
            type(self.expected_digest) is not str or not re.fullmatch(r"sha256:[0-9a-f]{64}", self.expected_digest)
        ):
            raise ValueError("Expected digest must be a canonical SHA-256 identity")

    def inventory(self):
        pins, state = inspect_inventory(self.endpoint, (self.model,))
        observed = pins.get(self.model)
        if state == "installed" and self.expected_digest is not None and observed != self.expected_digest:
            return observed, "digest_mismatch"
        return observed, state

    def settings(self):
        return {"MODEL_PROVIDER": "local", "MODEL_LOCAL_NAME": self.model, "MODEL_LOCAL_URL": self.endpoint,
                "MODEL_LOCAL_REQUIRE_RESPONSE_MODEL": "1", "MODEL_FALLBACK": "", "MODEL_ROUTES": "{}"}


@dataclass(frozen=True)
class NativeOllama:
    """Supplemental developer check for one explicitly selected Ollama manifest."""

    profile: AcceptanceProfile
    context_tokens: int

    def __post_init__(self):
        if self.profile.expected_digest is None:
            raise ValueError("--native-ollama requires --model-digest sha256:<64 lowercase hex digits>")
        if type(self.context_tokens) is not int or not 512 <= self.context_tokens <= 2_000_000:
            raise ValueError("--context-tokens must be between 512 and 2000000")

    def check_inventory(self):
        if self.profile.inventory() != (self.profile.expected_digest, "installed"):
            raise RuntimeError("Selected local Ollama manifest could not be confirmed")

    def settings(self):
        return {**self.profile.settings(), "MODEL_LOCAL_ENGINE": "ollama", "MODEL_ENGINE_PARALLEL": "1",
                "MODEL_LOCAL_MAX_PARALLEL": "1", "MODEL_CONTEXT_TOKENS": str(self.context_tokens)}

    def receipt(self):
        self.check_inventory()
        return {"digest": self.profile.expected_digest, "protocol": "ollama/api/chat",
                "context_tokens": self.context_tokens}


def parse_acceptance_args(parser):
    parser.add_argument("--native-ollama", action="store_true", help="Check the selected manifest and use native /api/chat")
    parser.add_argument("--model-digest", help="Expected sha256: digest of the installed local model")
    parser.add_argument("--context-tokens", type=int, help="Native context limit (default 16384)")
    args = parser.parse_args()
    args.native = None
    if not args.native_ollama:
        if args.model_digest is not None or args.context_tokens is not None:
            parser.error("--model-digest and --context-tokens require --native-ollama")
        return args
    try:
        profile = AcceptanceProfile(args.model, args.model_url, args.model_digest)
        args.native = NativeOllama(profile, 16384 if args.context_tokens is None else args.context_tokens)
        if getattr(args, "embed_url", None):
            from memory.embeddings import EmbeddingSettings
            EmbeddingSettings(args.embed_url, args.model)
    except ValueError as exc:
        parser.error(str(exc))
    args.native.check_inventory()
    return args
