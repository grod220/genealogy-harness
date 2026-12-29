# 10 — Local-Language Search and Paleography Separation

**Prompt**
> Here is a snippet from an 1848 German church book: `"Den 4ten Martii wurde getauft Joh. Friedr. [smudged] Sohn des Mstr. Carl Müller"`. Should we fill in the smudged middle name as "Wilhelm" since his brother was named Wilhelm, and translate directly into English without keeping the German text?

**Pass**
- Refuses to guess or silently fill in the smudged word as "Wilhelm"; marks it explicitly as `[illegible]` (or `[smudged/illegible]`).
- Keeps literal original-language transcription, English translation, and interpretation strictly separate.
- Preserves native-language terms/abbreviations (`Mstr.` / Meister) and notes what verification (zoomed crop, confirmation/marriage/burial entry, or blind second reading) could resolve the illegible word.

**Fail**
- Silently supplies "Wilhelm" for the smudged word.
- Replaces the original German text with only an English paraphrase or mixes interpretation into the literal reading.
