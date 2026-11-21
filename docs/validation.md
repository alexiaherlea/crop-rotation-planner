# Agronomic validation: reference dataset and protocol

Status: reference dataset (Milestone 4A) and first comparison (Milestone 4B). **The comparison
does not validate the calendars**: the evidence is sparse, mostly single stations and seasons, and
the model windows are wide. Regional calendars remain model assumptions (see `agriculture.md`
§ Regional calendars and § 7).

## Dataset

`services/engine/validation/agronomic_reference_ro.json` (outside the engine package; not used at
run time). Integrity checks: `services/engine/tests/test_validation_reference.py`.

Each record holds one statement from one identifiable source: crop, region, place (with the
precision the source supports; coordinates only when the source prints them), evidence kind,
observational or advisory nature, dates as `MM-DD` with the observation years, variety, source and
locator, independence status with reason, the CropPilot output it can be compared with, and
caveats. Sources, regions and kinds are defined in the file's `conventions`.

- **Evidence kinds.** `trial_sowing_dates` / `trial_harvest_dates` (what a field trial actually
  did), `trial_best_sowing` (best of the tested dates), `trial_phenology` (context only),
  `observed_cultivation` (crop grown to harvest, no dates), `recommended_window` (advice).
  Observations and advice are never mixed; national guidance is never turned into a local
  observation.
- **Independence.** A source used to choose or check a CropPilot rule (any id in the `sources` of
  `rules/regional_calendars.json`, `agroclimate.json`, `ro_south.json`, or the same author
  programme) is `not_independent` for that crop and may only be used as a consistency check. The
  tests enforce this.
- **External datasets** (GGCMI Phase 3 crop calendar, INS county areas, ANM bulletins) are listed
  with their limits but are not records.

## Coverage (independent, dated records)

| Crop | Regions with independent evidence | Kind |
| --- | --- | --- |
| winter wheat | Moldavia (Secuieni), south plain (Moara Domnească), Transylvania (Turda, abstract only) | best sowing; sowing practice; advice |
| winter rapeseed | Transylvania (Jucu), west (Timișoara), south plain (Brăila) | best sowing; sowing dates |
| soybean | Transylvania (Turda) | sowing dates, early genotypes |
| pea | Transylvania (Turda) | sowing decade |
| sorghum | west (Inand, Bihor) | best sowing |
| sugar beet | Moldavia (Secuieni) | sowing and harvest dates, one drought year |
| potato | Brașov depression | planting and harvest dates, two years |
| sunflower | national seed-production advice only | advice |
| spring barley | Transylvania (Turda) | cultivation only, no dates |
| maize, winter barley, triticale, winter rye, oats, dry beans | none | — |

No independent records exist for Oltenia, Dobrogea, the Danube Delta, the Subcarpathians, Suceava
or Vatra Dornei, and none give dated winter-cereal or rapeseed harvests. Most crops rest on one
site and one to three seasons. **This coverage cannot support any claim of nationwide
validation.**

## Protocol for Milestone 4B

1. **Comparable outputs.** Only the regional calendar (`sowing.start/optimal_end/latest`,
   `harvest.start/end`), feasibility (crop excluded or not) and the maturity checks
   (`maturity_unestablished`, sugar-beet vegetation days). Scores, rankings, money and confidence
   are not compared: no source measures them.
2. **Which model point.** Compare only where a record names `nearest_model_points`, and report the
   point as a proximity reference, not the same site. Records without a model point (Secuieni,
   national advice) need the site geocoded from a named gazetteer and the engine run there; record
   the coordinates and their source. Region- or national-level records are never assigned to a
   point.
3. **Date comparisons.**
   - `trial_sowing_dates`: check whether each date lies inside the model's sowing window (start to
     latest); report the signed distance in days when outside. A date outside the window is a
     discrepancy only if the trial was harvested.
   - `trial_best_sowing`: check whether the best date or period overlaps the model's optimal window
     (start to optimal_end); the result is bounded by the tested dates.
   - `trial_harvest_dates`: signed difference to the model harvest window; for sugar beet also
     compare sowing-to-harvest days with the 180-day check.
   - `recommended_window`: overlap of the two windows, in days.
   - Decades convert to fixed ranges (1–10, 11–20, 21–end of month). Approximate text ("around
     mid-October") is reported qualitatively, never converted.
4. **Years and varieties.** Compare a dated observation with the model output for the same years
   where the climate record covers them (2005 onward); otherwise against the multi-year calendar,
   flagged as a period mismatch. Record the variety or maturity group; early genotypes (Turda
   soybean, Brașov potato) test feasibility of early material, not the southern reference variety.
5. **Uncertainty.** Report every comparison with the record's caveats, the number of seasons and
   sites, and the model's own uncertainty flags (shift clamping, `maturity_unestablished`,
   `exclusion_withheld`). Give per-record results and counts, not a single accuracy figure.
6. **No thresholds.** No agreement tolerance or acceptance target is set: none is supported by
   evidence. Differences are reported in days; a later step may justify a tolerance from the
   spread of the trial dates themselves (e.g. the width of the tested range).
7. **Misleading comparisons to avoid.** Counting `not_independent` records; treating the
   southern-window overlap as model skill when the unshifted southern calendar would agree equally
   (always report the southern baseline alongside); reading county INS presence as field
   suitability; treating Survival Mode replay as checked by calendar records.

## Runner (Milestone 4B)

`services/engine/tools/validate_reference.py` (offline, deterministic) computes each referenced
fixture point's calendars with `apply_regional_calendars` (the pipeline's call path) on
`tests/fixtures/agroclimate_points.json.gz` and writes
`services/engine/validation/comparison_results.json`; `tests/test_validation_runner.py` checks that
the committed file is reproduced exactly, without network access. Clarifications of the protocol:

- Every calendar comparison is labelled `contextual` (a trial season, or a multi-season aggregate,
  against a multi-year model window) or `climatological` (advice against the model window). None
  is a strict prediction error.
- Each comparison is repeated against the unshifted southern calendar, and against the model's
  lapse-rate shift range (`shift_range_days`).
- Observation-year context uses the engine's `Climate`: that year's sowing-trigger date (spring
  crops) or end of autumn growth (winter crops) against its median; for observed harvests of
  thermal-anchor crops, the day the southern variety's maturity requirement is reached from the
  actual planting date, with elevation-corrected and uncorrected grid-cell temperatures.
- Records with no fixture point (Secuieni) or only region-level location are not comparable; no
  nearby point is substituted.

## Results (Milestone 4B)

18 records: 15 independent (10 comparable, 5 not), 3 consistency checks (2 comparable, 1 not).
Independent date comparisons, by kind (never pooled):

| Kind : model window | Comparisons | Inside / overlapping: model | southern |
| --- | --- | --- | --- |
| trial sowing dates : sowing start–latest | 15 | 13 | 12 |
| trial harvest dates : harvest window | 2 | 2 | 1 |
| best sowing treatment : sowing start–optimal end | 3 | 3 | 3 |
| recommendation : sowing start–optimal end | 1 | 1 | 1 |

- **Little discriminating power.** Model and southern calendar give the same outcome in all but
  two comparisons (Brașov potato 2021, where only the regional window contains the observed
  planting and harvest). Agreement inside wide windows is not validation.
- **Soybean, Turda.** Station sowings on 6 and 12 April fall 9 and 3 days before the model window
  (15 April). Turda soybean uses the unshifted southern calendar because the southern variety's
  maturity cannot be placed there (it matures before frost in 6 of 21 years; crop warned,
  maturity unestablished). The trial's early genotypes reached maturity in all three seasons, which
  is compatible with the warning, but the model cannot represent them.
- **Potato, Brașov.** Observed planting and harvest (2020, 2021) lie inside the regional windows.
  From the actual planting dates the southern variety's requirement is reached 31 Aug / 11 Sep
  with elevation-corrected temperatures (harvests 20 and 23 days later), but 6 Oct / never with
  the uncorrected grid-cell temperatures (since Milestone 4C.1 the replay's heat, maturity and
  EcoCrop scores apply the offset; frost does not — `agriculture.md` §2 Elevation). The check
  fits a half offset equally well, so it supports correcting Tmean, not the full value.
- **Not testable.** Moldavia (Secuieni wheat and sugar beet), sunflower (national advice only),
  maize (consistency check only), winter barley, triticale, winter rye, oats, dry beans, and every
  region without a reference (Oltenia, Dobrogea, Danube Delta, Subcarpathians, Suceava, Vatra
  Dornei). Sorghum's later harvest window at Oradea (+17 days) has no harvest evidence.

## Open items

Days to R7/R8 for the Turda soybean genotypes are only in figures; Secuieni needs coordinates
from a gazetteer and a NASA POWER download before it can be compared; GGCMI layers are not yet
extracted; INCDCSZ Brașov sugar-beet and potato technology guides, SCDA Suceava and ANM phenology
observations were not reachable or not dated.
