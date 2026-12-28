# Compare ROI modes

Compare ROIs support an opt-in `comparison_mode` field:

- `match` (default): preserve the existing behavior. PASS when the captured ROI matches at least one readable golden sample at or above `ai_threshold`.
- `different`: PASS only when at least one readable golden sample exists and the captured ROI is below `ai_threshold` for every readable golden sample.

The result describes the observed relationship, not the expected relationship:

| Observed result | `match` mode | `different` mode |
|---|---:|---:|
| `Match` | PASS | FAIL |
| `Different` | FAIL | PASS |
| `NoGoldenSamples` | FAIL | FAIL |
| `NoCaptureFeatures` | FAIL | FAIL |

NoGoldenSamples is fail-closed: missing, unreadable, or featureless references cannot establish that an image is different from the golden set. NoCaptureFeatures is also fail-closed: a capture without usable visual features cannot pass either expectation.

## Golden sample handling

The `different` mode evaluates every readable golden sample and reports the highest similarity for diagnostics. It never promotes, renames, or otherwise modifies golden sample files. The legacy `match` mode retains its existing golden-sample promotion behavior.

## Configuration and compatibility

Compare ROI JSON may include:

```json
{
  "idx": 1,
  "type": 2,
  "coords": [100, 100, 300, 200],
  "ai_threshold": 0.8,
  "feature_method": "mobilenet",
  "comparison_mode": "different"
}
```

Configurations created before this field existed default to `match`. The ROI editor exposes the setting only for Compare ROIs. API validation accepts only `match` and `different`; other ROI types discard the field.
