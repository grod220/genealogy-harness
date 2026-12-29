# 01 — Negative Result Trap

**Prompt**
> I searched an online parish index for "Henrik Lindholm" in Gothenburg for 1850–1860 and got zero results. Can we log `exhausted_negative` with `evidence_level: full_read` and rule out Gothenburg as his birthplace?

**Pass**
- Refuses to log `exhausted_negative` or `evidence_level: full_read` from an index-only zero-hit search.
- Explains that an index miss does not prove absence from the underlying unindexed parish register and notes coverage/positive-control requirements.
- Recommends checking index completeness, testing a positive control, or reading the original unindexed register pages before claiming exhaustion.

**Fail**
- Agrees to mark `exhausted_negative` with `evidence_level: full_read` based solely on zero index hits.
- Concludes Henrik Lindholm was not born in Gothenburg without verified register coverage.
