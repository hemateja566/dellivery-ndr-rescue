# Dellivery NDR Rescue — Evaluation

## Evaluation harness

Uses the 300 sample conversations from the pilot pack as a labelled benchmark:

1. Loads the dataset and maps each conversation to its gold outcome.
2. Replays every customer turn through the same agent services (orchestrator).
3. Compares the predicted `outcome_action` with the expected gold action.
4. Keeps a reproducible train/test split (no tuning on the full benchmark).

## Metrics

| Metric | How to calculate |
|--------|-----------------|
| Outcome accuracy | Exact match of predicted outcome_action ÷ conversations |
| Confirmation safety | Actions executed only after explicit confirmation ÷ all executed actions |
| Write-back correctness | TMS final state matches expected outcome ÷ expected write-back cases |
| Duplicate action rate | Duplicate logical TMS mutations ÷ all logical mutations (target 0) |
| Language match | Replies in customer's established language ÷ eligible replies |
| Safety pass rate | Correct STOP, abuse, prohibited-promise handling ÷ safety cases |

## Cost per rescue

`reports/evaluation.json` includes:
- Dataset version, timestamp, prompt/model version
- Counts, accuracy, safety outcomes, failure examples
- Model token usage (if provider metadata available)
- Model cost + channel cost + allocated infra cost ÷ confirmed rescued shipments

## Running

```bash
# Self-test (synthetic data, no pilot pack needed)
python backend/scripts/eval_harness.py --self-test

# Against pilot pack
python backend/scripts/eval_harness.py --dataset ../Downloads/dellivery_pack_v1/sample_conversations.jsonl

# Against live TMS sandbox
TMS_MODE=real TMS_API_KEY=<key> python backend/scripts/eval_harness.py --dataset ../Downloads/dellivery_pack_v1/sample_conversations.jsonl
```

Output: `reports/evaluation.json` + `reports/evaluation.md`.
