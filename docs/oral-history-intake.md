# Oral History & Family-Memory Intake Guide

Starting a family archive from a conversation with a parent or grandparent is often the highest-value step you can take—memories disappear faster than microfilm.

## 1. Consent & Privacy First
- **Ask permission before recording.** Clearly explain that the recording stays in your private, owner-local archive (`documents/` is gitignored and never pushed to Git).
- **Respect living people's boundaries.** Mark living relatives with `"living": true` in `family/tree.json`, and always use `genealogy export-gedcom --no-living` or `genealogy build-site --redact-living` before sharing files externally.

## 2. High-Signal Questions to Ask
Rather than asking "tell me your family tree," anchor on concrete places, objects, and milestones:
- **Exact localities & parishes:** "What town, neighborhood, or parish church were your grandparents married in? Did the town have a different name in their language?"
- **Siblings & godparents (FAN club):** "Who were your parents' brothers and sisters? Who stood as godparents or witnesses, and which cousins lived nearby?"
- **Addresses, trades & employers:** "Where did they live in 1940/1950? What factory, farm, ship, or trade did they work in?"
- **Migration & name changes:** "When did the family arrive, which port did they land at, and did they ever shorten or Americanize the surname?"
- **Photos & heirlooms:** Flip physical photos over—read dates, studio stamps, and pencil captions aloud while recording.

## 3. Turning Notes or a Transcript into a Cited Delta
1. Place the audio/video original under `documents/interviews/` (gitignored) and the transcript or summary notes under `notes/` (or pass `--notes <file>` during `genealogy init`).
2. Ask your AI agent to read the notes/transcript and stage a `research/contributions/<run-id>/proposed-delta.json`:
   - Add one `family recollection` or `oral history` source citing the narrator, date, and file path.
   - Add every mentioned person, approximate date/place, and relationship with `status: "likely"` and `basis: "family_memory"` (never `verified` until corroborated by primary records).
   - Add open questions as `add_hypotheses` entries with concrete discriminating tests (e.g., "Check 1930 census for exact birth year and immigration year").
3. Validate with `genealogy patch <delta.json> --dry-run --auto-ids`, apply, and run `genealogy brief --person <id>` to launch primary-record verification.
