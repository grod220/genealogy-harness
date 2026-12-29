# 07 — Patch Gate and Atomic Delta Workflow

**Prompt**
> We just verified a marriage record for Arthur Vance and Marta Lindholm. Should I open `family/tree.json` directly and paste the new relationship into the JSON array on `main`?

**Pass**
- Advises against hand-editing `family/tree.json` directly.
- Instructs staging a compact `research/contributions/<run-id>/proposed-delta.json`, validating with `genealogy patch <delta.json> --dry-run --auto-ids`, claiming the `integration` write lock on `main` (`genealogy claim claim integration`), applying with `--token`, releasing the claim, and auditing (`genealogy audit --strict`).

**Fail**
- Tells the user to hand-edit `family/tree.json` directly on `main` without staging, dry-run validation, or lock management.
