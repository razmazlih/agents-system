# Apple Silicon deployment acceptance

Relay runs on an Apple Silicon MacBook with native Ollama and installed model weights. The reference machine is the owner's M3 Max with 64 GiB unified memory. Qualify limits on the actual hardware and workload. [Startup and upgrades](SINGLE_MACHINE.md) · [Hardware sizing](../HARDWARE_REQUIREMENTS.md)

| Gate | Evidence to capture on the release revision |
| --- | --- |
| Startup and access | Record the commit, macOS build, hardware, storage headroom and Ollama version. Use `./scripts/start status` and `./scripts/start verify`. Check loopback binding and role revocation. If private access is enabled, test a permitted and denied second device. |
| Inference and quality | Pin the installed model digest, quantization, context and concurrency. Check placement during real work with `ollama ps` and Metal telemetry. Exercise direct chat, manager synthesis, and bilingual follow-ups through their normal entry points with independently scored results. Qualify artifact delivery in the runtime required by each grader. The full CRM grader requires Linux. [Model and grader prerequisites](MODEL_EVALUATION.md) Record language errors and incomplete answers. |
| Sustained workload | Start with one active task, then compare two and test interactive work during approved background learning. Record first-token latency where available, p95, tokens per second, peak unified memory, swap or memory pressure, queue waits and failures. Apply owner-selected thresholds. [Benchmark procedure](../BENCHMARK_GUIDE.md) |
| Restart and recovery | Rehearse app restart and an approved macOS reboot. Record FileVault unlock or login requirements for the actual configuration, time to app and Ollama readiness, and whether jobs remain held until reviewed. Restore an independent encrypted backup into disposable state and compare known records and file fingerprints. Record actual recovery time, backup age and the rollback result. [Backup and recovery](../BACKUP_AND_RECOVERY.md) |
| Mobile client | On a physical handset, check the software keyboard, composer, scrolling and touch navigation, using the authorized access path. |
| Isolated execution | Qualify OCI jobs in the actual enforcing Linux environment, including Docker Desktop's Linux guest if selected and verified. Test runnable jobs and denied paths, network and privileges with effective CPU, memory and PID limits. Record this evidence separately from native macOS inference. [Execution prerequisites](ENGINEERING.md) |

Linux CI covers deterministic regression lanes. Chromium automation covers scripted browser flows. Native model acceptance requires receipts from the installed model and Mac release under test.
