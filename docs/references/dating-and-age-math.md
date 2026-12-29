# Historical Calendars, Dual Dating, and Age-Interval Math

Quick reference for evaluating historical dates, age statements, and DNA ranges in `genealogy-harness`.
*(Informed by standard BCG/GPS practice, the Shared cM Project 4.0, and methodology tables from [sliday/genealogy-research](https://github.com/sliday/genealogy-research), MIT License.)*

## 1. Old Style (Julian) vs. New Style (Gregorian)
Always preserve the **date as written** in the original record alongside any converted modern calendar date.

| Jurisdiction | Gregorian Adoption | Julian → Gregorian Offset |
|---|---|---|
| Catholic Italy, Spain, Portugal, Poland-Lithuania, France | Oct 1582 (France Dec 1582) | +10 days (1582–1699) |
| Protestant Germany & Denmark-Norway | Feb/Mar 1700 | +11 days (1700–1799) |
| England, Ireland, British North America | Sep 1752 | +11 days (1700–1799) |
| Sweden & Finland | Mar 1753 (1700–1712 unique Swedish calendar) | +11 days (1700–1799) |
| Russian Empire / Orthodox parish registers | Feb 1918 (civil) | +12 days (1800–1899), +13 days (1900–1918) |

## 2. Old New-Year Dates (Dual Dating)
Before civil adoption of January 1 as New Year's Day, several jurisdictions started the year on **25 March (Lady Day)** or **Easter**:
- **England, Ireland, and British colonies (until 1752):** Dates between **1 January and 24 March** belong to the *previous* calendar year in contemporary records. Example: `"14 January 1712"` (Old Style) = **14 January 1712/13** (1713 by modern reckoning).
- **Venice (until 1797):** *More Veneto* began the year on **1 March** (January–February carried the prior year).
- **Pre-1564 France / parts of medieval Europe:** *Easter Style* began the year on Easter Sunday (moving between 22 March and 25 April).
- **Rule:** Record the literal date and write dual years (`1712/13`) for January–March Old Style entries so chronological sorting and parent-age checks never drift by a full year.

## 3. Age-to-Birth-Interval Math
Never collapse a reported age into an exact birth year in `tree.json` or GEDCOM. Keep the literal age, the record date, and the implied **interval**:
- **Completed years rule:** `"Aged 30"` on **10 May 1900** implies birth between **11 May 1869 and 10 May 1870** (assuming exact completed years, accurate informant, and one calendar).
- **Rounded / heaped ages:** Ages ending in `0` or `5` (especially on censuses, passenger manifests, and death certificates) carry wider uncertainty (±2 to ±5 years); widen search windows accordingly.
- **Conflicting ages across records:** Retain every stated age and implied range; **never average conflicting birth years** into a synthetic exact date. A gap of >10 years between implied birth years is a strong namesake warning flag.

## 4. Plausibility Thresholds (Used in `genealogy audit`)
- **Same-mother sibling spacing:** Twins occur within `0–2` days; non-twin siblings should be `>= 210` days apart (accounting for up to `14` days of Julian/Gregorian offset). Gaps of `3–209` days trigger `SIBLING_SPACING_IMPLAUSIBLE`.
- **Burial & probate:** Burial >60 days after death (`LATE_BURIAL`) and probate before death (`PROBATE_BEFORE_DEATH`) flag transcription/identity checks.
- **Stated age at death:** A stated age at death differing by >3 years from recorded birth/death years flags `AGE_AT_DEATH_MISMATCH`.
- **Lifespan without death:** Life events >105 years after birth with no recorded death flag `EVENT_OVER_MAX_LIFESPAN`.

## 5. Shared cM Quick Reference (Shared cM Project 4.0)
A shared-cM value fits **multiple** relationships simultaneously — never claim a single relationship from cM alone without documentary correlation:

| Shared cM (approx.) | Plausible Relationships (non-exhaustive) |
|---|---|
| 3,400+ | Parent/Child |
| 2,200–3,400 | Full Sibling |
| 1,300–2,300 | Grandparent/Grandchild, Aunt/Uncle, Half-Sibling |
| 500–1,400 | 1st Cousin, Great-Grandparent, Great-Aunt/Uncle, Half-Aunt/Uncle |
| 150–600 | 1C1R, Half 1C, 2nd Cousin (upper), Great-Great-Aunt/Uncle |
| 40–300 | 2nd Cousin, 2C1R, Half 1C1R, 1C2R |
| 10–120 | 3rd Cousin, 2C2R, 3C1R, 4th Cousin (and distant endogamy) |
| < 1% / < 70 cM | Treat ethnicity percentages under ~1% as noise; never map % directly to exact ancestor fractions |
