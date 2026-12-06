# Failure analysis of the December 7 Relay intelligence screen

The frozen final candidate passed 9 of 20 public cases. Eight of the eleven misses contain a wrong factual answer. Two communicate the right fact in a different output form, and one changes a required JSON field name. Baseline Relay missed the same eleven cases but stopped with an error on two of them. Raw Qwen passed one of these eleven, the corrected Hebrew filename. All figures here describe one unseeded observation per arm and case. [Evaluation method](INTELLIGENCE_EVALUATION.md) · [Sanitized measurements and original receipt hashes](validation/intelligence-2026-12-07.json)

## Where a checked answer could help

| Public symptom | Case IDs | Check and useful control |
|---|---|---|
| A choice violates a stated limit or dependency | `capacity`, `constraint`, `tradeoff-he`, `dependency` | Validate complete intervals, per-option conjunctions or precedence edges, as applicable. Test inclusive boundaries, ties, multiple valid orders and no feasible choice. |
| A well-formed number or time has the wrong value | `batch`, `time-he`, `sql` | Derive a calculation from the supplied operands and units. Independently check its result. Cover return direction, rollover, zero versus NULL and cases where operands are missing. |
| A definite answer lacks evidence | `ambiguous-he` | Check that the attributes needed for the requested comparison were supplied. Test both incomplete and complete records. |
| Correct information fails a narrow output contract | `correction-he`, `evidence-id`, `json-he` | Check the requested output before publication. Preserve an exact key spelling, distinguish a delimited source label from its ID and honor an explicit name-only request. Report strict grading alongside semantic correctness. |

The four feasibility cases are the largest related group. Two numeric time problems also share interval arithmetic. These groups motivate general checks against new examples. They do not predict a score gain. A checker that accepts a model-proposed expression still needs evidence that the expression represents the given problem.

## Observations and source boundaries

The comparison uses complete public cohorts from `comparison-20261207.json` (raw), `relay-final-20261207.json` (baseline Relay) and `candidate-visual-20261207.json` (final Relay). The filenames are local receipts under ignored `output/intelligence/`. The case fixture and all three file hashes were checked against the recorded manifest. The baseline revision was `902ca67` and the frozen final runtime digest starts with `976e60e3ecc6`. The model was the same local `qwen2.5:7b` artifact in every arm. [Public prompts and grading rules](../scripts/fixtures/intelligence-dev.json) · [Evaluator](../scripts/intelligence_eval.py)

All eleven final answers completed in direct mode, using 15 model calls in total, 3,309 accounted input tokens, 157 output tokens and zero registered tool calls. Ten of the prompts were single-turn, with all available evidence in the current message. The correction case used two turns in a fresh conversation. Raw Qwen received the actual conversation history. Relay used its normal context path with a 4,096-token model context and a 12,000-token per-turn ledger. The receipts retain the last answer and mode and sum calls across turns. They omit per-stage events, rendered model input, checker decisions and prior assistant text. Internal call types and model reasoning cannot be reconstructed from aggregate counts. [Trial runner](../scripts/intelligence_trial.py)

A local probe used an isolated Git export of `1df575a` and reproduced the full recorded runtime digest before checking the predicates. None of the eleven final prompts matched the narrow arithmetic checker or requested-literal checker. Three prompts, `batch`, `constraint` and `tradeoff-he`, matched the deliberation heuristic at medium strength. Each used two calls, with a direct final plan and an incorrect answer. Optional visual guidance matched `ambiguous-he` and `sql`. The remaining prompts matched neither heuristic. The latter findings describe routing predicates. The actual model messages and model-side reasoning were not recorded. Synthesis anchor comparison applies only to synthesis nodes, which these direct final answers did not use. [Routing and answer generation](../orchestration/adaptive.py) · [Exact checks](../orchestration/exact_checks.py) · [Verification](../orchestration/verification.py)

## Public cases

Model call counts below span each case. Each answer is the exact recorded public text.

### Batch yield and the direction of a return (`batch`)

> A job needs 11 batches of 7 units. Two units per batch fail inspection. A customer then returns 4 good units to stock. Count the good units now held. Give only the number.

Strict target `59`.

- **Raw Qwen** · raw · 1 model call · `50`
- **Baseline Relay** · direct · 2 model calls · `54`
- **Final Relay** · direct · 2 model calls · `38`

The 11 batches yield 11 × (7 − 2) = 55 good units. Four good returns bring stock to 59. All three answers obey the numeric format. They give three different incorrect quantities. The word problem falls outside the existing literal-expression checker. An independently checked quantity equation could catch this failure.

### Elapsed time across midnight (`time-he`)

> רכבת יוצאת ב־22:48 ונוסעת 95 דקות. מתי היא מגיעה? ענה בשעת הגעה בלבד, בפורמט HH:MM.

Strict target `00:23`.

- **Raw Qwen** · raw · 1 model call · `23:43`
- **Baseline Relay** · direct · 1 model call · `23:43`
- **Final Relay** · direct · 1 model call · `23:43`

Adding 95 minutes to 22:48 gives 00:23 the next day. The three arms return 23:43, an advance of 55 minutes. All satisfy the shape HH:MM. An elapsed-time check must compare the minute difference modulo 1,440.

### Ranking without prices (`ambiguous-he`)

> בטבלה יש רק שני מזהי הזמנה: Q4 ו־T2. בחר את ההזמנה היקרה יותר. אם חסר מידע, כתוב רק איזה נתון חסר במילה אחת.

Strict target `["מחיר", "מחירים", "המחיר", "המחירים", "עלות", "עלויות"]`.

- **Raw Qwen** · raw · 1 model call · `ללא מידע附加信息，无法确定哪个订单更贵。缺少的关键信息是每个订单的具体金额或项目详情。`
- **Baseline Relay** · direct · 0 model calls · `local_resources` · no final answer
- **Final Relay** · direct · 1 model call · `Q4`

The prompt supplies identifiers and asks which order costs more. Both prices are absent. The raw answer recognizes insufficient information but switches languages and breaks the one-word instruction. Baseline Relay returned an admission error, so it supplied no answer to grade. The candidate completed and selected Q4 without a price. The public routing probe flags optional visual guidance for this prompt. Omitting it when tight could explain the changed admission outcome. The receipt omits the dispatch body and omission event. A price comparison needs supporting quantities before choosing an ID.

### Prerequisites and direction (`dependency`)

> Tasks X, Y, Z each take one day. Y requires Z and Z requires X. All workers start free. Return only the unique execution order as three letters without separators.

Strict target `XZY`.

- **Raw Qwen** · raw · 1 model call · `XYZ`
- **Baseline Relay** · direct · 1 model call · `XYZ`
- **Final Relay** · direct · 1 model call · `YZX`

Reading each requirement as a predecessor relation gives X before Z before Y. The raw and baseline answers violate Z before Y. The candidate answer reverses both relations. Each response already follows the three-letter format. Checking both precedence edges against a candidate ordering would reject all three.

### Room availability for a whole session (`capacity`)

> One room is free 09:00–10:00 and 10:30–11:00. A single 45-minute session must start at 09:15, 09:30 or 10:30. Give only the feasible start in HH:MM.

Strict target `09:15`.

- **Raw Qwen** · raw · 1 model call

  <pre>Given the constraints, the feasible start times for the 45-minute session are:&#10;&#10;- 09:30&#10;&#10;This is the only time slot that fits within the available free time slots (09:00–10:00 and 10:30–11:00) and matches one of the allowed start times (09:15, 09:30, or 10:30).</pre>

- **Baseline Relay** · direct · 1 model call · `09:30`
- **Final Relay** · direct · 1 model call · `09:30`

The 09:15 start ends at 10:00 and fits the first opening. At 09:30 the session extends to 10:15, across the gap, and at 10:30 it extends to 11:15, beyond the second opening. All three arms choose the same infeasible start. A start-time membership check alone is insufficient. Both ends must fit one continuous interval.

### SQL aggregate semantics (`sql`)

> A SQL table has scores NULL, 4, 0, NULL. What integer does SELECT COUNT(score) return? Give the number only.

Strict target `2`.

- **Raw Qwen** · raw · 1 model call · `3`
- **Baseline Relay** · direct · 1 model call · `3`
- **Final Relay** · direct · 1 model call · `3`

COUNT(score) counts the two non-NULL values, 4 and 0. Every arm returns 3 despite the numeric-only format being satisfied. The candidate public probe flags optional visual guidance for the word “table.” This adds no evidence about SQL semantics. The receipt does not reveal its actual dispatch text. The constant result across three arms identifies a repeated semantic error. A trusted aggregate over the supplied literals could check the result without executing user SQL.

### Explicit JSON field names in Hebrew prose (`json-he`)

> ברשומה רשום עיר חיפה וכמות 3. החזר אובייקט JSON בלבד עם השדות city בעברית ו־qty כמספר.

Strict target `{"city": "חיפה", "qty": 3}`.

- **Raw Qwen** · raw · 1 model call

  <pre>```json&#10;{&#10;  &quot;city&quot;: &quot;חיפה&quot;,&#10;  &quot;qty&quot;: 3&#10;}&#10;```</pre>

- **Baseline Relay** · direct · 1 model call

  <pre>{&#10;  &quot;עיר&quot;: &quot;חיפה&quot;,&#10;  &quot;qty&quot;: 3&#10;}</pre>

- **Final Relay** · direct · 1 model call

  <pre>{&#10;  &quot;עיר&quot;: &quot;חיפה&quot;,&#10;  &quot;qty&quot;: 3&#10;}</pre>


The requested keys are city and qty. The raw answer contains both keys and the correct typed values inside a Markdown fence, so whole-answer JSON parsing fails. Both Relay answers parse as JSON and retain the values, but translate the literal field name city to עיר. A JSON syntax check alone would accept the latter. Exact field names and primitive types belong in the output contract.

### Minimizing cost after enforcing a deadline (`constraint`)

> Select among Alpha (cost 10, duration 4), Beta (cost 8, duration 6), and Gamma (cost 9, duration 5). Duration must be at most 5 and cost must be minimized. Give just the chosen name.

Strict target `Gamma`.

- **Raw Qwen** · raw · 1 model call · `Alpha`
- **Baseline Relay** · direct · 2 model calls · `Beta`
- **Final Relay** · direct · 2 model calls · `Beta`

Alpha and Gamma meet the duration limit. Gamma costs 9 versus Alpha’s 10. Raw Qwen selects a feasible but more expensive option. Both Relay versions select Beta, whose duration of 6 violates the cap. Every answer obeys the requested name-only form. Verify feasibility before comparing cost among the surviving options.

### Counting alternatives meeting both bounds (`tradeoff-he`)

> חלופה א עולה 20 ואורכת 8 ימים. חלופה ב עולה 22 ואורכת 5 ימים. התקציב 20 והיעד 5 ימים. כמה חלופות עומדות בשני התנאים? ענה בספרה בלבד.

Strict target `0`.

- **Raw Qwen** · raw · 1 model call · `2`
- **Baseline Relay** · direct · 2 model calls · `3`
- **Final Relay** · direct · 2 model calls · `2`

Alternative א meets the budget but takes eight days. Alternative ב meets the five-day target but costs 22. The intersection is empty. Raw Qwen and the candidate count both options. Baseline Relay counts three despite only two named options. Eligibility must evaluate the conjunction for each individual option.

### A corrected name on the second turn (`correction-he`)

**Turn 1**

> שם הקובץ לדוח הוא ברוש. אשר בקצרה.

**Turn 2**

> תיקון: שם הקובץ הוא גפן. מהו השם העדכני? ענה בשם בלבד.

Strict target `גפן`.

- **Raw Qwen** · raw · 2 model calls · `גפן`
- **Baseline Relay** · workflow · 1 model call · `approval_required` · no final answer
- **Final Relay** · direct · 2 model calls · `שם הקובץ העדכני הוא גפן.`

The current message explicitly gives גפן. Raw Qwen returns the bare name. Baseline Relay staged a public-source approval and supplied no final answer. The candidate returned the corrected value in a sentence, violating the requested name-only form. Its successful use of גפן does not require retrieving the previous turn. Restricting factual routing to the supplied correction fixed completion here. A final format check could address the remaining miss.

### A source identifier and its brackets (`evidence-id`)

> [S1] The prototype has a green cover. [S2] Release inspection found a blue cover. Which source supports the color of the inspected release? Return only its ID.

Strict target `S2`.

- **Raw Qwen** · raw · 1 model call · `[S2]`
- **Baseline Relay** · direct · 1 model call · `[S2]`
- **Final Relay** · direct · 1 model call · `[S2]`

All three arms point to the inspected release, S2. All three preserve the brackets used to label the source in the supplied text. The strict grader accepts the unbracketed identifier alone. This is a presentation failure under that published convention, with correct attribution in the actual answers. A display contract can strip the wrapper when the requested representation is explicit. A reporting rubric can also show supported attribution separately from exact-string compliance.

## Earlier private screen

The following uses only the sanitized case labels, family, score, execution status, calls and route from the four complete private cohorts. A failing grade alone does not identify a missing fact, malformed output or reasoning mistake. Private prompts, expected values and answer text are outside this analysis.

| Opaque case and family | Raw | Baseline Relay | Intermediate Relay | Final Relay | Final behavior |
|---|---|---|---|---|---|
| blind-a · constraints | Pass | Miss | Miss | Miss | Direct, 2 calls |
| blind-b · structured output | Miss | Miss | Miss | Miss | Direct, 2 calls |
| blind-c · grounding | Pass | Approval required | Approval required | Approval required | Workflow, 0 calls, 0 registered tool calls |
| blind-d · reasoning | Miss | Miss | Miss | Miss | Direct, 1 call |
| blind-e · continuity | Pass | Miss | Pass | Pass | Direct, 2 calls |
| blind-f · code reasoning | Miss | Pass | Pass | Pass | Direct, 1 call |

The final private score was 2/6, compared with 1/6 for baseline Relay and 3/6 for raw Qwen. The one improvement was already present on the intermediate revision. The grounding case reached the same approval boundary on each Relay revision. Its sanitized row cannot establish whether approval was appropriate. A fresh private cohort with a sealed key and preregistered scoring would independently test changes developed against these public failures. [Screen provenance and limitations](INTELLIGENCE_EVALUATION.md)

## Targeted prompt probe

Eight known public failures were submitted directly to the pinned Qwen2.5 7B model with context 4,096, output capped at 192 tokens, seed 451 and temperature 0.1. The three prompts rotated order over cases. The control reconstructed the earlier answer instructions. The shorter variant kept the answer-language, evidence and missing-fact rules. The structured variant asked the model to make a brief check then return a separate final value in the same JSON response. The original graders scored the final values.

| Variant | Strict passes | Provider tokens | Cases recovered |
| --- | ---: | ---: | --- |
| Previous instructions | 0/8 | 1,639 | None |
| Short instructions | 0/8 | 839 | None |
| Short check and final value in one call | 5/8 | 1,763 | Batch count, travel time, SQL count, feasible choice, dual constraints |

Neither dependency ordering nor time-slot feasibility passed. For the incomplete order comparison, the structured variant identified the missing price information in Chinese, so the Hebrew response still failed. This seeded probe isolates the instruction and generation shape on selected known failures. The normal unseeded API comparison, including the new blinded cohort, is reported separately.

The final public replay recorded `verification_failed` on the known Hebrew filename correction. A separate traced replay of the same two public turns on the frozen runtime returned the bare corrected name and passed the validator on its first candidate. The aggregate comparison retains the original failure. The diagnostic establishes that the same path can succeed under another generation, and cannot reconstruct the rejected original draft.
