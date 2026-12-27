# BOM export regression check

Use these synthetic component rows with zero net deficit.

| Assembly line | Component | Hours to starvation |
|---|---|---|
| A | X1 | 4 |
| A | X2 | 48 |
| B | X1 | 3 |
| A | Y1 | 2 |

1. Open the BOM view in a development build. Expand and collapse both groups. React should emit no missing-key warning.
2. Filter to line A and SKU X. The CSV should contain X1 and X2 from A only.
3. Enable Critical / Deficit Only. Export again. Expect one data row, A / X1.
4. Collapse A and export again. The matching component should still be included.
5. Clear all filters. The CSV should contain all four components.
