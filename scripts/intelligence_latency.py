"""Run a counterbalanced two-prompt timing diagnostic against the same loopback Ollama."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

import httpx

HERE = Path(__file__).resolve()
SCRIPTS = HERE.parent
sys.path.insert(0, str(SCRIPTS))
from intelligence_eval import CASES, candidate_snapshot, git, load_cases, snapshot


FIELDS = ("load_duration", "prompt_eval_duration", "eval_duration", "total_duration",
          "prompt_eval_count", "eval_count")


class NativeFrames(httpx.AsyncByteStream):
    def __init__(self, stream, sample):
        self.stream = stream
        self.sample = sample

    async def __aiter__(self):
        pending = b""
        async for chunk in self.stream:
            pending += chunk
            if len(pending) > 524288:
                raise ValueError("Unexpectedly large local inference frame")
            *lines, pending = pending.split(b"\n")
            for line in lines:
                self.observe(line)
            yield chunk
        self.observe(pending)

    def observe(self, line):
        if line.strip():
            frame = json.loads(line)
            if frame.get("done") is True:
                self.sample.update({key: frame[key] for key in FIELDS if type(frame.get(key)) is int})

    async def aclose(self):
        await self.stream.aclose()


def seeded_transport(samples):
    send = httpx.AsyncClient.send

    async def observe(client, request, **options):
        if str(request.url) != "http://127.0.0.1:11434/api/chat":
            return await send(client, request, **options)
        body = json.loads(await request.aread())
        body["options"].update(seed=7319, temperature=0)
        inference = {key: value for key, value in body.items() if key != "keep_alive"}
        sample = {"input_sha256": hashlib.sha256(json.dumps(inference, sort_keys=True).encode()).hexdigest()}
        samples.append(sample)
        headers = dict(request.headers)
        headers.pop("content-length", None)
        request = httpx.Request(request.method, request.url, headers=headers, json=body, extensions=request.extensions)
        response = await send(client, request, **options)
        if not response.is_stream_consumed:
            response.stream = NativeFrames(response.stream, sample)
        else:
            observer = NativeFrames(None, sample)
            for line in response.content.splitlines():
                observer.observe(line)
        return response
    return observe


def worker(model, prompt):
    from intelligence_trial import run
    samples = []
    with patch.object(httpx.AsyncClient, "send", seeded_transport(samples)):
        asyncio.run(run("relay", model, [{"prompts": [prompt]}]))
    print(json.dumps(samples))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-ref", required=True)
    parser.add_argument("--model", default="qwen2.5:7b")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose a new report file")
    cases = {row["id"]: row for row in load_cases(CASES)}
    sequence = [("before", "capacity"), ("after", "capacity"), ("after", "constraint"), ("before", "constraint"),
                ("after", "capacity"), ("before", "capacity"), ("before", "constraint"), ("after", "constraint")]
    from scripts import fresh_evaluation as fresh

    fresh.guard_published(parser, (cases[key]["prompts"][0] for _, key in sequence))
    baseline = git("rev-parse", "--verify", "--end-of-options", args.baseline_ref + "^{commit}")
    env = {k: os.environ[k] for k in ("PATH", "TMPDIR", "LANG", "SYSTEMROOT") if k in os.environ}
    rows = []
    with tempfile.TemporaryDirectory(prefix="relay-latency-before-") as old, tempfile.TemporaryDirectory(
        prefix="relay-latency-after-"
    ) as new:
        snapshot(baseline, old)
        candidate = candidate_snapshot(new, git("rev-parse", "HEAD"))
        for arm, key in sequence:
            output = subprocess.check_output([sys.executable, "-I", str(HERE), "_worker", args.model],
                                             cwd=old if arm == "before" else new, env=env,
                                             input=cases[key]["prompts"][0], text=True, timeout=140)
            trial, samples = map(json.loads, output.splitlines())
            turn = trial["turns"][0]
            rows.append({
                "arm": arm, "case": key, "seconds": turn["seconds"], "ttft": turn["ttft"],
                "calls": turn["calls"], "error": turn["error"], "model_digest": trial["digest"],
                "warm": trial["residency"] == "warm", "thermal": trial["thermal"], "samples": samples,
                "answer_sha256": hashlib.sha256(turn["answer"].encode()).hexdigest(),
            })
            args.output.parent.mkdir(parents=True, exist_ok=True)
            report = {"baseline": baseline, "candidate_runtime_sha256": candidate,
                      "sequence": "AB / BA then BA / AB", "rows": rows}
            args.output.write_text(json.dumps(report, indent=2) + "\n")
    if (len({r["model_digest"] for r in rows}) != 1
            or any(r["calls"] != len(r["samples"]) or r["error"] for r in rows)
            or any(not all(k in sample for k in FIELDS) for r in rows for sample in r["samples"])):
        raise RuntimeError("Incomplete or noncomparable local model dispatch evidence")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "_worker":
        worker(sys.argv[2], sys.stdin.read())
    else:
        sys.path.insert(0, str(SCRIPTS.parent))
        main()
