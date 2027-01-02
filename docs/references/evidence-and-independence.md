# Evidence Protocol, Copy-Chain Independence, and Identity Resolution

Companion to [agent-playbook.md](../agent-playbook.md) and [epistemic.py](../../src/genealogy_harness/engine/epistemic.py).
*(Incorporates Genealogical Proof Standard copy-chain principles and namesake isolation discipline, with acknowledgment to [sliday/genealogy-research](https://github.com/sliday/genealogy-research), MIT License.)*

## 1. Source Independence (`independence_group`)
Two URLs, two repositories, or two readings of one document do **not** equal two independent proofs.

Assign an optional `independence_group` token in `family/sources.json` (and `add_sources` / `update_sources` deltas) representing the **originating record or informant**:
- **Example:** `AP-PALERMO-1879-ACT28` shared by (a) the original Antenati scan, (b) a FamilySearch index entry of that act, (c) a transcription, and (d) a member tree copying that index.
- **Multiple readings of one scan:** A blind second reading (`second-reading.md`) verifies paleographic accuracy — it does **not** create a second independent documentary chain.
- **DNA mirrors:** Re-uploading one raw DNA kit to another platform or viewing the same match on two sites is **one** `independence_group`.
- **Mixed-origin records:** Evaluate independence *per claim*. A marriage certificate that copies the groom's birth date from an attached birth extract is **dependent** for the birth date (same chain as the birth record) but **independent** for the marriage event itself.
- **Finding aids, file titles, and machine-OCR indexes:** Archival file titles, jurisdiction directories, surname distribution maps, and machine-OCR datasets (such as Transcription Collective's PP-OCR `trans-co/us-census` 1940 census readings, ~92% exact name agreement) are **discovery leads only** (`route_scope: "ocr"` / `"catalog"`). Always inspect the original scan (e.g., the direct public-domain NARA T627 S3 scan) before citing or promoting a claim, and never treat a missed OCR hit or absent name in a file title as proof of absence.
- **No placeholders:** Never put `?`, `unknown`, `n/a`, or `tbd` in `independence_group` — omit the field until the originating chain is identified.
- **Automated enforcement:** `genealogy audit` and `genealogy check-contrib` flag `COPY_CHAIN_INFLATION` when a `verified` relationship cites ≥2 sources collapsing to 1 `independence_group`, and `INDEPENDENCE_SHA256_CONFLICT` when two sources share the same `sha256` under conflicting groups.

## 2. Namesake Isolation Matrix
Never merge two candidates on shared name, approximate age, occupation, or village alone. Compare across independent dimensions and log exclusions via `genealogy disambiguate`:

1. **Exact spelling & variants** (`as_written`, maiden/married names, patronymics)
2. **Dates & implied birth intervals** (plus calendar system)
3. **Jurisdiction at event date** (parish, civil district, province — distinguish birthplace from residence)
4. **Parents & status** (living vs. deceased at event date)
5. **Spouse & children** (marriage sequence, birth spacing, early infant deaths / **necronyms** reusing a deceased sibling's name)
6. **Household / dwelling number / address** (verify numbering stability first)
7. **Associates (FAN club)** — godparents, marriage witnesses, probate sureties, neighbors (keep paid/official clerks apart from kin)

## 3. Edge-by-Edge Kinship & Weakest-Link Path Ceiling
- Prove each parent separately: a known father + known wife does not automatically prove maternity for an earlier child without evidence naming the mother.
- Keep `biological`, `adoptive`, `legal`, `guardianship`, `step`, and `household` ties strictly separate. Guardianship never establishes biological parentage.
- **Path ceiling:** An ancestral chain is only as strong as its **weakest necessary link**. If `A -> B` is `verified` and `B -> C` is `candidate`, `A`'s descent from `C` remains at most `candidate` even if `C`'s own birth record is `verified`.
- **Pedigree collapse:** Never duplicate a repeated ancestor; keep one canonical person ID and evaluate each path separately.

## 4. Separating Literal Reading from Interpretation
For every handwritten or historical excerpt:
1. **Literal reading** (`as_written`, preserving punctuation, abbreviations, and `[illegible]` / `[tentative: ...]` marks — never silently regularize or guess missing words).
2. **Translation** (when non-English, keeping key native legal/kin terms beside their translation).
3. **Interpretation & limits** (who supplied each fact — informant vs. clerk vs. witness — and what remains unproven).
