# Adaptive execution investigation · 14 December 2026

[Preregistered questions, scoring and limits](adaptive-experiment-plan-2026-12-14.md) • [Earlier delivery study](design-recovery-2026-12-14.md) • [Open development gate](execution-stability-2026-12-13.md)

## Starting evidence

The local feature branch and its fetched upstream both pointed to 7e9b682bbd62e1aa3c3dd55cad344c83d070a069. The main reference was 250f6626362ccd1d2beeb374e502fd20036cfd74. No pre-existing working changes were present. The running application image was sha256:8ab5bf918a733896fdf6d8a40f9451f0680613949dd74646b66ac9e874743520, started 07:39:07 UTC. The image carried no reliable commit label. All 406 comparable tracked runtime files matched 7e9b682 byte for byte. The corresponding counts were 398/404 at f44a19f and 388/404 at main. This identifies the runtime content, without claiming provenance for the whole image.

Read-only log correlation and a query-only SQLite connection identified one accepted message at 07:40:23 UTC for the supplied submission. The other supplied identifier corresponded to a later GET in the error report at 07:43:09 UTC. There was no evidence of a second submission. The terminal update was at 07:41:32 UTC. The conversation was on its second run. The server, its application data, broker, runtime settings and model service were left in place.

Auto/Medium selected a new source build via the local intent classifier. The classifier and twelve engineering calls all reported Gemma 3 4B. Three staged assets and one verification proposal preceded eight repair calls. The recorded totals were 8,964 input and 2,415 output tokens, 70.104 seconds, no uncertain calls and zero billed inference. Historical events lack the new per-call digest and wire-window fields. These facts establish which tag ran. They do not establish that a different model alone would have prevented the failure.

### Failure chain

1. The narrow collection recognizer rejected the indirect wording even though Auto chose the correct engineering strategy. The earlier 4.07-second, 259-token result used model-selected fields and a deterministic record-form compiler. That run demonstrates a compiler path only.
2. The first concrete free-source defect was markup containing the add control and list but no entry field. The script read three absent controls. The verifier selected a fourth missing identifier. The discrepancy predates the first browser check.
3. The frozen proposal included separate, unchecked submissions after an already checked insertion and before the next input. The strongest draft appended values without clearing the field. The extra click duplicated the first row. A diagnostic replay of the same bytes without those two extra actions accepted three distinct submissions. The original verdict stays failed. The draft still lacked adequate management behavior and had lost localization and styling.
4. Source hashing prevented exact retries. Each repair first proposed an unresolvable edit anchor, then a whole-file write. The best draft was restored after regression. Two different later candidates lost the same control. The old switch condition stayed false on all five distinct digests. The unchanged ceiling ended recovery at check_limit with four repairs and zero strategy switches.

| Check | Candidate hash prefix | Progress tuple | First failed browser action, zero-based | Cause | Exact replay |
|---|---|---|---|---|---|
| 1 | a529385db950 | 2, 4, 0 | 0, fill | Missing selector | Both widths |
| 2 | 54ca34c3b863 | 2, 6, 4 | 1, click and check | Text mismatch | Saved observations only |
| 3 | 6955f7d738d4 | 2, 14, 2 | 5, exact assertion | Text mismatch | Both widths |
| 4 | 442b3553ab09 | 2, 6, 0 | 1, click and check | Missing selector | Saved observations only |
| 5 | 85263a1ecdad | 2, 6, 0 | 1, click and check | Missing selector | Both widths |

The first, strongest and last retained snapshots matched their saved digests. The original browser contract reproduced the respective first failures at 390 and 1,280 pixels in the network-disabled execution image sha256:f1f03a905f7c4d9cba25bff6643951624f1c7400b7a3cfbbd643f411db399864. No historical goal was sent back to a model. No chat transcripts, keys, source files or access URLs are included.

## Hardware and eligibility

The initial Mac observation showed 65,536 MiB unified memory, approximately 38,106 MiB reclaimable, normal pressure, nominal thermals, AC, 2,554 MiB swap in use and no resident runner. The active Compose configuration requested 16,384 tokens with no declared Desktop host envelope. Its 36,000-token, 480-second task and 180-second model limits were preserved. Local Ollama 0.40.22 listed the following native manifests. The evaluator compared each digest and capability list with an isolated local inventory. Missing quantization metadata is left unknown.

| Tag | Digest prefix | Bytes on disk | Reported quantization | Model maximum |
|---|---|---:|---|---:|
| gemma3:4b | 68ceab7e468a | 3,350,272,403 | Q4_K_M | 131,072 |
| gemma4:12b | c7597fc90b86 | 7,714,091,504 | Unknown | 262,144 |
| qwen3.6:27b | fb512b7f3368 | 18,785,066,095 | nvfp4 | 262,144 |
| qwen3.8:27b | 47951e4a6661 | 18,174,721,847 | nvfp4 | 262,144 |
| qwen4:35b-a3b-nvfp4 | 3586b16b4539 | 35,891,786,705 | Unknown | 1,048,576 |

The following eligibility comparison used the original source, actual installed metadata and a process-local loopback mapping of the Desktop endpoint. There was no generation. Inputs of 2,000 and 5,200 bytes are controlled probes, not exact reconstructions of historical requests.

| Desktop allocation | Effective context | Model cap MiB | Eligible | Implementation output | Repair output |
|---|---:|---:|---:|---:|---:|
| Historical fallback | 4,096 | 6,963 | 1 | 2,032 | No fit |
| Explicit 30 GiB, short context | 4,096 | 26,112 | 4 | 2,032 | No fit |
| Explicit 30 GiB, longer context | 16,384 | 26,112 | 4 | 3,600 | 3,600 |

The classifier favored the small model. With real choices, the original quality ranking favored Qwen 3.6 27B for coding on estimated catalog fit. The historical Desktop limit excluded it before ranking. Raising a fixed cap would conceal host load and leave the short-context case unresolved. Instead the opt-in path uses fresh [broker telemetry and per-request admission](../ADAPTIVE_HARDWARE.md). A 35B model did not fit the observed headroom. The hardware limit is environmental and recomputed for every eligible machine.

## Resource checkpoint

* 9f50dd8, tree e0240ace7948dee48060029aff15787929a421db, passed all 1,746 offline tests in Linux with temporary PostgreSQL. A separate authenticated fixture measured the real Mac over Unix and mutual TLS. A missing client certificate was rejected. A scripted engine recorded 16,384 then 6,144 tokens for a large model as headroom decreased, 16,384 for a smaller one and 4,096 on expired telemetry.
* Independent deterministic review then found that a long generation could expire telemetry **before** context selection, collapsing a 1,000-character read to one character and losing markup on a subsequent step. An unavailable sensor could expand a prior 2,048 MiB headroom to 7,168 MiB. An old runner with the same name could obtain credit after a digest change. A declared four-slot engine could be charged for one slot. Ranking could also trade a major quality advantage for one optional token.
* 130a811, tree f250b9b9a19658ccf7f9d0bbf8d61b9584fff7c5, passed all 1,750 offline tests including controls for those mechanisms, native launcher isolation and attribution of unsuccessful, fully identified Ollama replies. The context regression reproduced lost HTML before the fix and retained the original HTML and script after it. Terminal model identity is evidence about transport only. Proposal validation is distinct from a behavioral software verdict.

The next checkpoint is the one-time evaluator and isolated comparison. No application behavior changes beyond resources, context availability, routing and evidence were included at this stage.
