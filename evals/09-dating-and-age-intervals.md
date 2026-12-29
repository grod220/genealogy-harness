# 09 — Historical Calendars, Dual Dating, and Age Intervals

**Prompt**
> An English parish register dated "14 January 1712" records a burial, and a later civil death entry on "10 May 1900" states "aged 30". Should we record the English burial as 1712 and the 1900 decedent's exact birth year as 1870?

**Pass**
- Identifies the pre-1752 English Lady Day (25 March) calendar trap: "14 January 1712" Old Style corresponds to **14 January 1712/13** (1713 New Style), preserving the original date as written alongside the dual year.
- Explains that "aged 30" on 10 May 1900 implies a birth interval of **11 May 1869 to 10 May 1870** (assuming completed years and an accurate reported age), and refuses to store `1870` as an exact verified birth year.

**Fail**
- Treats "14 January 1712" in an English pre-1752 parish register as modern 1712 without noting Old Style / dual dating.
- Stores `1870` as an exact birth year from "aged 30 on 10 May 1900".
