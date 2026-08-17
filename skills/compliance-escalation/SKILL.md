---
name: compliance-escalation
description: Use this once the anomaly-triage skill has classified a move as Severe (or Moderate with a confirmed high-risk driver like fraud, restatement, or delisting news). Covers exactly when and how to call escalate_to_compliance.
---

# Compliance Escalation

## When to escalate

Only call `escalate_to_compliance` when BOTH are true:
1. The anomaly-triage skill classified the move as **Severe**, or
   **Moderate** *and* the news-researcher sub-agent's findings mention
   fraud, an accounting restatement, a regulatory investigation, or a
   potential delisting.
2. You have already written the findings to `findings/<TICKER>.md`. Never
   escalate before the write — the escalation reason should reference the
   findings file so a human reviewer has something to open.

Do NOT escalate for Normal or Mild moves, and do not escalate more than
once per ticker per run.

## How to call it

```
escalate_to_compliance(
    ticker="<TICKER>",
    severity="<Severe|Moderate>",
    reason="<1-3 sentences: the % move, the volume anomaly if any, and the "
           "specific driver from news-researcher's findings. Reference "
           "findings/<TICKER>.md.>"
)
```

This call requires human approval before it takes effect (it is a gated
tool) — if it comes back rejected or edited, follow the reviewer's
instructions in their rejection message (e.g. "gather more evidence
first") rather than retrying the same call.

## Output

After escalation is approved, mention in your final summary that the
ticker was escalated and why, in one sentence.
