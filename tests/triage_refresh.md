# Override inspector refresh regression check

1. Select a synthetic ASN with part P1, quantity 5, unit EA and a known ETA. Approve an override that changes each field.
2. Revert without changing the selected ASN. Check that the four inputs match the refreshed server row.
3. Repeat with Reset Approvals. Check the same inputs even if the ASN remains selected.
4. Type an unsaved part number and refresh with identical row values and approval status. The draft must survive.
5. Refresh with the same field values but a change from PLANNER_VERIFIED to an automatic match. The inspector should now show the server values.
