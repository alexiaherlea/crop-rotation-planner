# Agronomic validation: reference dataset and protocol

Status: reference dataset assembled (Milestone 4A). **No comparison with CropPilot outputs has
been run yet, and nothing here is a validation result.** Regional calendars remain model
assumptions (see `agriculture.md` § Regional calendars and § 7).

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
   suitability; treating Survival Mode replay (uncorrected grid temperatures) as checked by
   calendar records.

## Open items

Days to R7/R8 for the Turda soybean genotypes are only in figures; GGCMI layers are not yet
extracted; INCDCSZ Brașov sugar-beet and potato technology guides, SCDA Suceava and ANM phenology
observations were not reachable or not dated.
