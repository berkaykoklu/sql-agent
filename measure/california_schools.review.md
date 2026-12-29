# Review of the new catalog

This page names closed columns. Do not send it to a model.

## Decide: open these columns?

They are closed now. If the agent must search or show them, add them to `open`.

- [ ] `frpm.CDSCode`: a key that looks like phone numbers; the agent cannot join its tables while it is closed
- [ ] `frpm.Academic Year`: text that can hold names or free words
- [ ] `frpm.County Code`: text that can hold names or free words
- [ ] `frpm.School Code`: text that can hold names or free words
- [ ] `frpm.County Name`: text that can hold names or free words
- [ ] `frpm.District Name`: text that can hold names or free words
- [ ] `frpm.School Name`: text that can hold names or free words
- [ ] `frpm.District Type`: text that can hold names or free words
- [ ] `frpm.School Type`: text that can hold names or free words
- [ ] `frpm.Educational Option Type`: text that can hold names or free words
- [ ] `frpm.NSLP Provision Status`: text that can hold names or free words
- [ ] `frpm.Charter School Number`: text that can hold names or free words
- [ ] `frpm.Low Grade`: text that can hold names or free words
- [ ] `frpm.High Grade`: text that can hold names or free words
- [ ] `satscores.cds`: a key that looks like phone numbers; the agent cannot join its tables while it is closed
- [ ] `satscores.sname`: text that can hold names or free words
- [ ] `satscores.dname`: text that can hold names or free words
- [ ] `satscores.cname`: text that can hold names or free words
- [ ] `schools.CDSCode`: a key that looks like phone numbers; the agent cannot join its tables while it is closed
- [ ] `schools.NCESDist`: text that can hold names or free words
- [ ] `schools.NCESSchool`: text that can hold names or free words
- [ ] `schools.County`: text that can hold names or free words
- [ ] `schools.District`: text that can hold names or free words
- [ ] `schools.School`: text that can hold names or free words
- [ ] `schools.Ext`: text that can hold names or free words
- [ ] `schools.CharterNum`: text that can hold names or free words
- [ ] `schools.DOCType`: text that can hold names or free words
- [ ] `schools.SOCType`: text that can hold names or free words
- [ ] `schools.EdOpsCode`: text that can hold names or free words
- [ ] `schools.EdOpsName`: text that can hold names or free words
- [ ] `schools.EILCode`: text that can hold names or free words
- [ ] `schools.EILName`: text that can hold names or free words
- [ ] `schools.GSoffered`: text that can hold names or free words
- [ ] `schools.GSserved`: text that can hold names or free words
- [ ] `schools.AdmFName1`: text that can hold names or free words
- [ ] `schools.AdmLName1`: text that can hold names or free words
- [ ] `schools.AdmFName2`: text that can hold names or free words
- [ ] `schools.AdmLName2`: text that can hold names or free words
- [ ] `schools.AdmFName3`: text that can hold names or free words
- [ ] `schools.AdmLName3`: text that can hold names or free words

## Closed, because they look sensitive

Open one only if its values may go to the model provider.

- [ ] `schools.Street`: contact data
- [ ] `schools.StreetAbr`: contact data
- [ ] `schools.City`: the same values as schools.MailCity
- [ ] `schools.Zip`: contact data
- [ ] `schools.State`: the same values as schools.MailState
- [ ] `schools.MailStreet`: contact data
- [ ] `schools.MailStrAbr`: contact data
- [ ] `schools.MailCity`: contact data
- [ ] `schools.MailZip`: contact data
- [ ] `schools.MailState`: contact data
- [ ] `schools.Phone`: contact data
- [ ] `schools.Website`: phone numbers
- [ ] `schools.AdmEmail1`: contact data
- [ ] `schools.AdmEmail2`: contact data
- [ ] `schools.AdmEmail3`: contact data

## Check these guesses

The agent does not see them. Correct each one, and copy it to the note of the column in the catalog.

- [ ] frpm.Charter School (Y/N): 1 likely means yes and 0 means no.
- [ ] frpm.IRC: Likely an independent reporting charter flag: 1 = yes, 0 = no.
- [ ] frpm.Free Meal Count (K-12): Likely counts K–12 students eligible for free meals, not meals served.
- [ ] frpm.FRPM Count (K-12): Likely counts K–12 students eligible for either free or reduced-price meals.
- [ ] frpm.Free Meal Count (Ages 5-17): Likely counts students ages 5–17 eligible for free meals, not meals served.
- [ ] frpm.FRPM Count (Ages 5-17): Likely counts students ages 5–17 eligible for either free or reduced-price meals.
- [ ] frpm.2013-14 CALPADS Fall 1 Certification Status: The only observed code is 1, which likely means certified.
- [ ] satscores.rtype: Likely identifies the reporting level: D = district and S = school.
- [ ] satscores.enroll12: Likely counts students enrolled in grade 12, not just SAT takers.
- [ ] satscores.NumTstTakr: Likely counts SAT test takers rather than test attempts.
- [ ] satscores.AvgScrRead: Likely the mean SAT reading section score, in points.
- [ ] satscores.AvgScrMath: Likely the mean SAT math section score, in points.
- [ ] satscores.AvgScrWrite: Likely the mean SAT writing section score, in points.
- [ ] satscores.NumGE1500: Likely counts test takers with a combined reading, math, and writing score of at least 1500 points.
- [ ] schools.Charter: 1 likely means charter and 0 means non-charter; some records have no value.
- [ ] schools.DOC: Likely the district ownership code. It is stored as text with values such as '00' and '02'.
- [ ] schools.SOC: Likely the school ownership code. It is stored as text with values such as '08' and '09'.
- [ ] schools.Virtual: Likely describes virtual instruction: F = fully virtual, N = not virtual, P = primarily virtual.
- [ ] schools.Magnet: 1 likely means magnet and 0 means non-magnet; some records have no value.

## Open now

The agent can read these columns, and their values can go to the model provider. Close each one that must stay secret.

- [ ] `frpm`: District Code, Charter School (Y/N), Charter Funding Type, IRC, Enrollment (K-12), Free Meal Count (K-12), Percent (%) Eligible Free (K-12), FRPM Count (K-12), Percent (%) Eligible FRPM (K-12), Enrollment (Ages 5-17), Free Meal Count (Ages 5-17), Percent (%) Eligible Free (Ages 5-17), FRPM Count (Ages 5-17), Percent (%) Eligible FRPM (Ages 5-17), 2013-14 CALPADS Fall 1 Certification Status
- [ ] `satscores`: rtype, enroll12, NumTstTakr, AvgScrRead, AvgScrMath, AvgScrWrite, NumGE1500
- [ ] `schools`: StatusType, OpenDate, ClosedDate, Charter, FundingType, DOC, SOC, Virtual, Magnet, Latitude, Longitude, LastUpdate

## Questions for the company

Write each answer as one short sentence in `rules` of the catalog. The agent reads them before each question.

- [ ] For the standard FRPM rate, should we use `FRPM Count (K-12)` and `Enrollment (K-12)` or the `Ages 5-17` pair?
- [ ] Which schools count in FRPM totals when `StatusType` differs from their status at the time of reporting?
- [ ] Should a row's enrollment count in the FRPM rate denominator when its `FRPM Count (K-12)` or `FRPM Count (Ages 5-17)` is missing?
- [ ] For a district SAT summary, should we use the `rtype = 'D'` row or aggregate the `rtype = 'S'` rows?
- [ ] Is the standard `NumGE1500` rate based on `NumTstTakr` or `enroll12`?
- [ ] Should rolled-up `AvgScrRead`, `AvgScrMath`, and `AvgScrWrite` be weighted by `NumTstTakr`?
- [ ] Should rows with missing `NumGE1500` contribute `NumTstTakr` to the SAT threshold-rate denominator?
- [ ] Which columns should join `frpm` and school-level `satscores` rows to `schools` without duplicating records?
- [ ] What reporting period do `enroll12` and `NumTstTakr` cover?
- [ ] Which codebook defines the values of `DOC`, `SOC`, `Virtual`, and `IRC`?

## PostgreSQL: give the login of the agent these rights only

```sql
GRANT SELECT ("District Code", "Charter School (Y/N)", "Charter Funding Type", "IRC", "Enrollment (K-12)", "Free Meal Count (K-12)", "Percent (%) Eligible Free (K-12)", "FRPM Count (K-12)", "Percent (%) Eligible FRPM (K-12)", "Enrollment (Ages 5-17)", "Free Meal Count (Ages 5-17)", "Percent (%) Eligible Free (Ages 5-17)", "FRPM Count (Ages 5-17)", "Percent (%) Eligible FRPM (Ages 5-17)", "2013-14 CALPADS Fall 1 Certification Status") ON "frpm" TO agent_login;
GRANT SELECT ("rtype", "enroll12", "NumTstTakr", "AvgScrRead", "AvgScrMath", "AvgScrWrite", "NumGE1500") ON "satscores" TO agent_login;
GRANT SELECT ("StatusType", "OpenDate", "ClosedDate", "Charter", "FundingType", "DOC", "SOC", "Virtual", "Magnet", "Latitude", "Longitude", "LastUpdate") ON "schools" TO agent_login;
```
