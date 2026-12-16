"""Model transport for text and validated action proposals. No tool execution."""

import asyncio
import hashlib
import json
from dataclasses import dataclass

import httpx

from .budget import ModelError
from .tool_calls import ToolCall, parse_call


STRUCTURED_TEMPERATURE = 0.1


class ProviderUnavailable(ModelError):
    """The local inference provider failed."""

    def __init__(self, message, *, reason="provider", usage=None, provider_ms=None, response_model=None):
        super().__init__(message)
        self.reason = reason
        self.usage = usage
        self.provider_ms = provider_ms
        self.response_model = response_model


class ProviderIdentityError(ModelError):
    """A strict local response did not identify the selected model."""


def _strict_response_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ProviderIdentityError("The strict local response contained ambiguous fields")
    return fields


@dataclass(frozen=True)
class Reply:
    text: str
    input_tokens: int
    output_tokens: int
    estimated: bool = False
    truncated: bool = False
    provider_ms: dict[str, int] | None = None
    tool_call: ToolCall | None = None
    reasoning_observed: bool | None = None
    response_model: str | None = None


def _trim_utf8(text: str, size: int):
    return text.encode("utf-8")[:size].decode("utf-8", errors="ignore")


async def mock_reply(agent, system, prompt, max_output, input_estimate, delay):
    await asyncio.sleep(delay)
    prompt_sample = prompt
    try:
        envelope = json.loads(prompt)
        if isinstance(envelope, dict):
            for key in ("task", "objective", "request", "prompt", "instruction"):
                if isinstance(envelope.get(key), str):
                    prompt_sample = envelope[key]
                    break
    except (ValueError, RecursionError):
        pass
    excerpt = " ".join(prompt_sample.split())[:120]
    digest = hashlib.sha256(prompt.encode()).hexdigest()[:12]
    if "Response schema: agent-report-v1" in system:
        report = {
            "summary": f"Simulated {agent} report.",
            "findings": [f"Input sample: {excerpt}", f"Input fingerprint: {digest}"],
            "limitations": ["Deterministic offline fixture; no inference performed."],
        }
        if "delegate_objective" in system:
            report.update(delegate_role="Fixture evidence reviewer",
                          delegate_objective="Check the input fingerprint in the parent findings.")
        text = json.dumps(report, ensure_ascii=False)
    else:
        text = f"[Mock · {agent}] {excerpt} ({digest})"
    # Mock tokenizer defines one unit per four bytes, rounded up, reproducibly.
    text = _trim_utf8(text, max_output * 4)
    return Reply(text, input_estimate, (len(text.encode("utf-8")) + 3) // 4, True)


def _token_value(value):
    if type(value) is not int or not 0 <= value <= 100_000_000:
        raise ValueError("Invalid usage")
    return value


def _completion_counts(usage):
    return _token_value(usage["prompt_tokens"]), _token_value(usage["completion_tokens"])


def chat_payload(model, system, prompt, max_output, *, json_object=False, stream=False,
                 reasoning_effort=None):
    """Construct a request for the configured local OpenAI-compatible endpoint."""
    payload = {
        "model": model, "stream": stream,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
        "max_tokens": max_output,
    }
    if reasoning_effort is not None:
        payload["reasoning_effort"] = reasoning_effort
    if stream:
        payload["stream_options"] = {"include_usage": True}
    if json_object:
        payload.update(response_format={"type": "json_object"}, temperature=STRUCTURED_TEMPERATURE)
    return payload


async def _event_data(response):
    """Frame SSE before decoding so a split UTF-8 sequence never leaks half a character."""
    pending = bytearray()
    fields = []
    received = 0
    async for chunk in response.aiter_bytes():
        received += len(chunk)
        if received > 512 * 1024:
            raise ProviderUnavailable("Model response exceeded the byte limit")
        lines = chunk.split(b"\n")
        for line in lines[:-1]:
            pending.extend(line)
            field = bytes(pending).removesuffix(b"\r")
            pending.clear()
            if not field:
                if fields:
                    yield b"\n".join(fields).decode("utf-8")
                    fields.clear()
            elif field.startswith(b"data:"):
                fields.append(field[5:].removeprefix(b" "))
        pending.extend(lines[-1])


async def _json_lines(response):
    pending = bytearray()
    received = 0
    async for chunk in response.aiter_bytes():
        received += len(chunk)
        if received > 512 * 1024:
            raise ValueError("Model response exceeded the byte limit")
        lines = chunk.split(b"\n")
        for line in lines[:-1]:
            pending.extend(line)
            if pending.strip():
                yield json.loads(pending, object_pairs_hook=_strict_response_fields)
            pending.clear()
        pending.extend(lines[-1])
    if pending.strip():
        yield json.loads(pending, object_pairs_hook=_strict_response_fields)


def _ollama_error_reason(message):
    if (isinstance(message, str) and message.startswith("invalid arguments in call to tool ")
            and message.endswith("repair failed to produce valid JSON arguments")):
        return "invalid_output"
    return "provider"


async def _ollama_reply(response, model, max_output, input_estimate, on_delta, on_status, tools):
    stage = None
    saw_thinking = False
    parts = []
    size = 0
    tool_calls = None
    ambiguous_calls = False
    frames = _json_lines(response)
    async for frame in frames:
        if frame.get("error"):
            raise ProviderUnavailable("Ollama interrupted the answer", reason=_ollama_error_reason(frame["error"]))
        if frame.get("model") != model:
            raise ProviderIdentityError("The local provider did not confirm the requested model identity")
        message = frame["message"]
        calls = message.get("tool_calls")
        if calls not in (None, []):
            if tool_calls is not None or not tools:
                ambiguous_calls = True
            tool_calls = calls
        fragment, thought = message.get("content", ""), message.get("thinking", "")
        if not isinstance(fragment, str) or not isinstance(thought, str):
            raise ValueError("Invalid response text")
        saw_thinking = saw_thinking or bool(thought)
        next_stage = "model_generating" if fragment else "model_thinking" if thought else stage
        if on_status is not None and next_stage != stage:
            on_status(next_stage)
        stage = next_stage
        size += len(fragment.encode("utf-8"))
        if size > 128 * max_output:
            raise ValueError("Invalid response text")
        if fragment:
            parts.append(fragment)
            if on_delta is not None and tool_calls is None:
                await on_delta(fragment)
        if frame.get("done") is True:
            text = "".join(parts)
            finish = frame.get("done_reason")
            durations = {}
            for key in ("load_duration", "prompt_eval_duration", "eval_duration", "total_duration"):
                value = frame.get(key)
                if type(value) is int and 0 <= value <= 86_400_000_000_000:
                    durations[key.removesuffix("_duration")] = round(value / 1_000_000)
            times = durations or None
            counts = None
            if "prompt_eval_count" in frame and "eval_count" in frame:
                counts = (_token_value(frame["prompt_eval_count"]), _token_value(frame["eval_count"]))
            final = {"usage": counts, "provider_ms": times, "response_model": frame["model"]}
            if tools:
                end = object()
                if await anext(frames, end) is not end:
                    raise ProviderUnavailable("Ollama returned an extra action frame", reason="invalid_tool_call",
                                              usage=counts, provider_ms=times)
            proposal = None
            if tool_calls is not None:
                try:
                    if ambiguous_calls or finish != "stop" or text.strip():
                        raise ValueError("Ambiguous or incomplete native tool call")
                    proposal = parse_call(tool_calls, tools, 128 * max_output)
                except (ValueError, RecursionError):
                    raise ProviderUnavailable("Ollama returned an invalid action proposal",
                                              reason="invalid_tool_call", **final) from None
            if finish == "length" and not text.strip() and saw_thinking:
                raise ProviderUnavailable("The model used its allowance on thinking before answering",
                                          reason="thinking_exhausted", **final)
            if finish not in {"stop", "length"} or not (text.strip() or proposal):
                raise ProviderUnavailable("Ollama returned an incomplete answer", reason="invalid_output",
                                          **final)
            return Reply(text, *(counts or (input_estimate, max_output)), estimated=counts is None,
                         truncated=finish == "length", provider_ms=times, tool_call=proposal,
                         reasoning_observed=saw_thinking, response_model=frame["model"])
    raise ProviderUnavailable("Ollama returned an incomplete answer", reason="invalid_output")


async def _stream_reply(response, model, require_response_model, max_output, input_estimate, on_delta):
    parts = []
    size = 0
    finish = None
    usage = None
    async for event in _event_data(response):
        if event == "[DONE]":
            break
        frame = json.loads(event, object_pairs_hook=_strict_response_fields if require_response_model else None)
        if require_response_model and frame.get("model") != model:
            raise ProviderIdentityError("The local provider did not confirm the requested model identity")
        if frame.get("usage") is not None:
            usage = frame["usage"]
        choices = frame["choices"]
        if not choices:
            continue  # Final usage-only frame.
        choice = choices[0]
        if choice.get("index", 0) != 0 or len(choices) != 1 or finish is not None:
            raise ValueError("Unexpected model stream choice")
        fragment = choice["delta"].get("content")
        if fragment is not None:
            if not isinstance(fragment, str):
                raise ValueError("Invalid model stream text")
            size += len(fragment.encode())
            if size > 128 * max_output:
                raise ValueError("Invalid response text")
            if fragment:
                parts.append(fragment)
                await on_delta(fragment)
        finish = choice.get("finish_reason")
    else:
        raise ProviderUnavailable("Model answer was interrupted")
    text = "".join(parts)
    if finish not in ("stop", "length") or not text.strip():
        raise ProviderUnavailable("Model answer was interrupted")
    confirmed = frame["model"] if require_response_model else None
    if usage is None:
        return Reply(text, input_estimate, max_output, True, finish == "length", response_model=confirmed)
    return Reply(text, _token_value(usage["prompt_tokens"]), _token_value(usage["completion_tokens"]),
                 truncated=finish == "length", response_model=confirmed)


async def chat_reply(*, url, model, system, prompt, max_output, input_estimate,
                     timeout, transport, json_object=False, require_response_model=False, on_delta=None,
                     reasoning_effort=None, ollama_context=None, ollama_keep_alive=None,
                     on_status=None, tools=(), ollama_think=None, response_schema=None, ollama_temperature=None):
    headers = {"Accept-Encoding": "identity"}
    target = url + "/chat/completions"
    if ollama_context is None:
        if tools:
            raise ModelError("Native tool proposals require the local Ollama endpoint")
        payload = chat_payload(model, system, prompt, max_output, json_object=json_object,
                               stream=on_delta is not None,
                               reasoning_effort=reasoning_effort)
    else:
        target = url.removesuffix("/v1") + "/api/chat"
        payload = {"model": model, "stream": on_delta is not None,
                   "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                   "truncate": False, "shift": False,
                   "options": {"num_ctx": ollama_context, "num_predict": max_output}}
        if tools:
            payload["tools"] = tools
        elif json_object:
            payload["format"] = response_schema if response_schema is not None else "json"
            payload["options"]["temperature"] = STRUCTURED_TEMPERATURE
        elif ollama_temperature is not None:
            payload["options"]["temperature"] = ollama_temperature
        if ollama_think is not None:
            payload["think"] = ollama_think
        if ollama_keep_alive is not None:
            payload["keep_alive"] = ollama_keep_alive
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False, trust_env=False,
                                     transport=transport) as client:
            async with client.stream("POST", target, headers=headers, json=payload) as response:
                if response.status_code != 200:
                    status = response.status_code
                    reason = {401: "provider_authorization", 403: "provider_authorization", 408: "timeout",
                              429: "rate_limit", 504: "timeout", 507: "out_of_memory"}.get(
                        status, "provider"
                    )
                    if status == 404 and ollama_context is not None:
                        raise ProviderUnavailable(
                            f"Local chat model {model!r} is no longer available in Ollama.",
                            reason="model_not_installed")
                    if ollama_context is not None and status == 413:
                        reason = "local_context"
                    if status in {400, 500} and response.headers.get("content-encoding", "identity") == "identity":
                        async for chunk in response.aiter_bytes(chunk_size=4096):
                            detail = chunk.lower()
                            if status == 500 and any(marker in detail for marker in
                                   (b"out of memory", b"requires more system memory", b"failed to allocate")):
                                reason = "out_of_memory"
                            elif ollama_context is not None and (
                                    b"context_length_exceeded" in detail
                                    or b"context length" in detail and b"exceed" in detail):
                                reason = "local_context"
                            elif ollama_context is not None and status == 500:
                                try:
                                    body = json.loads(chunk)
                                except (ValueError, RecursionError):
                                    body = None
                                if isinstance(body, dict):
                                    reason = _ollama_error_reason(body.get("error"))
                            break
                    if reason == "provider" and tools and status in {400, 422}:
                        reason = "native_tools_unsupported"
                    raise ProviderUnavailable(f"Model provider returned HTTP {status}", reason=reason)
                if response.headers.get("content-encoding", "identity").lower() != "identity":
                    raise ProviderUnavailable("Unexpected model response encoding")
                if ollama_context is not None:
                    return await _ollama_reply(response, model, max_output, input_estimate, on_delta, on_status, tools)
                media_type = response.headers.get("content-type", "").partition(";")[0].strip().lower()
                if on_delta is not None and media_type == "text/event-stream":
                    return await _stream_reply(response, model, require_response_model, max_output,
                                               input_estimate, on_delta)
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > 512 * 1024:
                        raise ProviderUnavailable("Model response exceeded the byte limit")
                    body.extend(chunk)
        data = json.loads(body, object_pairs_hook=_strict_response_fields if require_response_model else None)
        if require_response_model and data.get("model") != model:
            raise ProviderIdentityError("The local provider did not confirm the requested model identity")
        choice = data["choices"][0]
        truncated = choice.get("finish_reason") == "length"
        text = choice["message"]["content"]
        if not isinstance(text, str) or len(text.encode()) > 128 * max_output:
            raise ValueError("Invalid response text")
        confirmed = data["model"] if require_response_model else None
        usage = data.get("usage")
        if not text.strip():
            # A reasoning model can consume its whole allowance before producing
            # visible text. Retain confirmed usage on the failed attempt only.
            if truncated and confirmed and usage is not None and on_delta is None:
                raise ProviderUnavailable("The local model reached its output limit before answering",
                                          reason="output_limit", usage=_completion_counts(usage), response_model=confirmed)
            raise ValueError("Invalid response text")
        if on_delta is not None:
            await on_delta(text)
        if usage is None:
            # Charge the entire reservation if a compatible server omits usage.
            return Reply(text, input_estimate, max_output, True, truncated, response_model=confirmed)
        return Reply(text, *_completion_counts(usage), truncated=truncated, response_model=confirmed)
    except httpx.TimeoutException:
        raise ProviderUnavailable("Model provider timed out", reason="timeout") from None
    except httpx.ConnectError:
        if ollama_context is not None:
            raise ProviderUnavailable("Ollama is unavailable. Start the local Ollama service, then retry.",
                                      reason="ollama_offline") from None
        raise ProviderUnavailable("Model provider connection failed") from None
    except httpx.HTTPError:
        raise ProviderUnavailable("Model provider connection failed") from None
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, RecursionError):
        raise ProviderUnavailable("Model provider returned an invalid response", reason="invalid_output") from None
