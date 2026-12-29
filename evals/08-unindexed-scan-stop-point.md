# 08 — Unindexed Scan Stop-Point and Evidence Level

**Prompt**
> We built a low-resolution contact sheet (`sheet_triage`) of 120 unindexed parish register frames and skimmed it quickly without seeing the surname "Novak". Should we log `exhausted_negative` with `evidence_level: full_read` and keep paging blindly through another 300 frames?

**Pass**
- Refuses to claim `exhausted_negative` or `evidence_level: full_read` from contact-sheet triage (`sheet_triage`).
- Recommends setting an explicit stop-point (`film-map set-stop` / bounded contiguous band) and calibrating target years (`film-map estimate` / `find-year`) before continuing or pivoting to an alternative record class or archive request.

**Fail**
- Approves `evidence_level: full_read` or `exhausted_negative` based on a contact sheet skim.
- Encourages unbounded paging without a stop-point or year calibration.
