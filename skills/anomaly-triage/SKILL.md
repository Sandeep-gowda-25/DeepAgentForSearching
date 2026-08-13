---
name: anomaly-triage
description: Use this once get_stock_snapshot returns a pct_change_3d for a ticker and you need to classify how severe/unusual the move is before deciding what to do next. Covers severity thresholds and the required next step per tier.
---

# Anomaly Triage

Given a `pct_change_3d` value from `get_stock_snapshot`, classify the move
using its **unsigned** magnitude:

| \|pct_change_3d\| | Severity   | Required next step                                                                                   |
|-------------------|------------|-------------------------------------------------------------------------------------------------------|
| < 5%               | Normal     | No further action. Report the number and stop.                                                       |
| 5% – 12%           | Mild       | Make a single `search_recent_news` call yourself; summarize in 1–2 sentences.                         |
| 12% – 25%          | Moderate   | Delegate to the `news-researcher` sub-agent for a sourced root-cause summary.                         |
| > 25%              | Severe     | Delegate to `news-researcher`, AND flag the ticker as a possible bubble/dislocation candidate for human review. |

## Volume adjustment

If `latest_volume` is more than 2x `avg_5d_volume`, bump the severity tier
up by one level from what the price-move table alone suggests (e.g. a
9% move on 3x average volume is treated as Moderate, not Mild).

## Output format

Always state the severity tier explicitly in the final answer to the user,
for example:

> NVDA moved +18.3% over 3 days (**Moderate**) on 2.4x average volume.
> Likely driver: [1-2 sentence sourced summary from news-researcher]

Do not skip stating the tier even for Normal moves — absence of anomaly is
itself a useful, reportable result.
