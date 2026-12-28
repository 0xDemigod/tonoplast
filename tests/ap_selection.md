# AP selection regression check

1. Load three synthetic invoice lines with IDs L1, L2 and L3 and invoice numbers INV1, INV2 and INV3. Select INV3.
2. Refresh the rows in reverse order. INV3 should stay highlighted and appear in the inspector.
3. Search for INV2. Check that only INV2 is highlighted and shown in the inspector.
4. Clear search, select the last line and refresh with only INV2 remaining. The inspector and the row with aria-selected=true must both identify INV2.
5. Search for a nonexistent invoice. Expect no selected row or stale invoice in the inspector.
