# Agriculture, data and methodology

This is the scientific reference for CropPilot: where data comes from, how fields and
rotations are evaluated, how plans are chosen, how money is estimated, and what all of it
cannot claim.

**Status.** CropPilot is a transparent, rule-based, non-ML screening tool for Romania. The
code and fixtures are tested; the agronomy is **not validated**. Crop calendars, suitability
parameters, hazard thresholds, rotation guidance and economic factors are expert or project
estimates that require review by Romanian agronomists. Scenarios are hypothetical, not
forecasts. Scores are relative indices, not yields, profits or probabilities.

Rules for anyone changing this area:

- Change parameters in the JSON rule files, not in code, and record the source.
- Unknown never means zero: missing scores stay `null` and are shown as "Unknown".
- Keep observations, estimates and hypothetical scenarios separate.
- `computed` mode must fail explicitly when required data or modules are unavailable.
- The money estimate never changes the ranking.

---

## 1. Data sources

| Source | Endpoint | Used for | Required? | Sent to the provider |
| --- | --- | --- | --- | --- |
| NASA POWER (daily point API) | `power.larc.nasa.gov/api/temporal/daily/point` | Daily temperature, precipitation, humidity/dewpoint, wind, radiation; elevation | **Yes** in computed mode | Representative point |
| ISRIC SoilGrids v2.0 | `rest.isric.org/soilgrids/v2.0/properties/query` | Clay, sand, silt, pH, organic carbon (0–30 cm, depth-weighted) | Optional (gap if missing) | Sample points |
| SRTMGL1 v003 via OpenTopoData | `api.opentopodata.org` (`srtm30m`) | Elevation 3×3 neighbourhoods → slope | Optional | Sample points |
| ESA WorldCover 2021 via Microsoft Planetary Computer | `planetarycomputer.microsoft.com/api/data/v1/item/statistics` | Land-cover screening of a boundary (10 m, 2021) | Optional, boundary requests only | Field boundary |
| geoBoundaries ADM0 (ROU) | bundled `romania_boundary.geojson` | Coordinate validation (Romania only) | Offline | nothing |
| Open-Meteo geocoding (GeoNames) | `geocoding-api.open-meteo.com/v1/search` | Location search (English labels) | Search only | Search text |
| NASA GIBS (WMTS) | `gibs.earthdata.nasa.gov` | Visual map overlays only | No | Tile requests from the browser |
| OSM / Esri imagery tiles | `tile.openstreetmap.org`, `server.arcgisonline.com` | Base map | No | Tile requests from the browser |
| OpenAI Responses | via the `openai` SDK | Optional English rewording of a computed result | No | Field name + trimmed result (no coordinates, no source IDs) |
| INS TEMPO, Eurostat, ECB, ICEADR, APIA | offline (builder script) | Economics data file | Offline | nothing at runtime |

Environmental datasets give regional or modelled context, not field measurements.

### NASA POWER and daily processing

- `HISTORY_YEARS` (default 20) of daily data are requested; values are cleaned into °C and
  mm/day, missing values stay `None`, and metadata (sources, retrieval time, cache state)
  is kept.
- Reference evapotranspiration uses FAO-56 Penman-Monteith when humidity, wind, radiation and
  elevation are available, otherwise Hargreaves. `quality` counts daily rows, missing source
  values and ET₀ methods per method; it describes coverage, it does not validate.
- POWER describes the grid cell around the point (about 0.5° × 0.625°), not the field.
- Daily data are kept for crop-specific windows: annual averages do not replace exposure in
  sensitive periods.

### Soil (SoilGrids)

- Modelled 0–30 cm profile estimates. Texture and estimated available water capacity
  (pedotransfer; organic carbon influences it) feed the water balance; pH feeds relative
  productivity. Organic carbon does not feed a soil-fertility-change score.
- User-entered soil replaces the estimate and keeps its source.
- SoilGrids is frequently slow; it runs with `SOILGRIDS_TIMEOUT_S` (default 8 s) and is
  reported as a data gap when late or empty. It does not replace laboratory analysis.

### Terrain (SRTM)

- One 3×3 SRTM neighbourhood per sample point (about 30 m), Horn slope estimate in percent,
  passed as `static.slope_pct` to the erosion component of the soil score.
- The neighbourhood's centre elevation at the representative point is kept as
  `static.point_elevation_m` (absent when SRTM fails). It sets the lapse-rate temperature
  offset used by the agroclimatic profile and regional calendars (§2) and by three replay
  scores (§2 Elevation); the replayed weather, ET₀ and its air pressure keep NASA POWER's
  grid-cell values and `elevation_m`.
- SRTMGL1 covers 60°S–60°N, including Romania (checked at eight locations).
- OpenTopoData's public limits are 1 request/s and 1,000/day; samples are batched into one
  request. This suits a prototype, not production-scale traffic.

### Field boundaries (API capability)

For an optional GeoJSON boundary, SoilGrids and SRTM sample up to three distributed interior
points and average available values (soil properties are averaged before deriving texture
and available water); NASA POWER stays at the representative point's cell. This is sparse
sampling, not parcel-wide raster statistics, and the response says so. The current main
page sends a point only; boundary drawing exists as dormant UI (see `docs/features.md`).

### Land-cover screening

Computed boundary requests are screened with ESA WorldCover 2021. If the available pixels
uniformly show tree cover, built-up land, water, wetland, snow/ice, mangroves or moss/lichen,
the result is `insufficient_data` with no plans. Mixed classes, missing data, tile crossings,
very small fields and fields too large to screen at full resolution (max 1024 px per side)
are `uncertain`. Point requests cannot establish land-cover suitability, and results say it
must be checked before planting. The 2021 classification is not current ground truth, a soil
assessment or a legal land-use determination; no alternative land use is inferred.

### Fetching, deadlines and caching

- POWER, SoilGrids and SRTM are fetched in parallel under `DATA_DEADLINE_S` (60 s). Late soil
  or slope becomes a data gap; a late or failed POWER answer fails the request (503, no demo).
- Public data can be cached in two optional layers: a local disk cache
  (`CROPPILOT_CACHE_DIR`, 30-day TTL) and the PostgreSQL cache behind the web app's internal
  API. Only public data is cached; a failing cache behaves like a miss.
- `python -m fieldshift.warm lat,lon …` pre-downloads points (SoilGrids gets a longer timeout).

### Climate context (`result.climate_context`)

`data_service.climate_context(daily, source_ids)` builds one row per complete calendar year
(the pipeline prefers it and keeps the evaluator version as a fallback for older fixtures).
Values are observed only; scenarios never touch them; annual fields stay `null` when the
input series has missing days.

| Field | Meaning |
| --- | --- |
| `rain_mm`, `et0_mm` | Yearly rain and reference evapotranspiration (FAO-56) |
| `tmean_c` | Mean temperature |
| `hot_days_gt32` | Days with a maximum above 32 °C |
| `frost_days` | Days with a minimum at or below 0 °C |
| `heavy_rain_days_gt20mm` | Days with more than 20 mm of rain |
| `dry_spell_max_days_apr_sep` | Longest run of days with < 1 mm rain, April–September |
| `last_spring_frost_doy`, `first_autumn_frost_doy` | Last frost before July, first from July; `null` = none |

`trends` gives the mean and a linear slope per decade per field when there are at least 10
years. Over short records slopes swing with the end years: show them as a direction, not a
rate. On the Bărăgan test point (NASA POWER 2005–2025): temperature +1.0 °C/decade, days
above 32 °C +14/decade, rain −79 mm/decade, ET₀ +82 mm/decade.

Computed responses also include monthly temperature summaries (`monthly_climate`) and, for
selected crops, historical counts of days above screening thresholds in estimated sensitive
months. These explanatory thresholds do not change ranking and are not damage predictions.

---

## 2. Regional rules and crop catalog

- **Described zone** (`evaluator/rules/ro_south.json`, id `ro-south`): the southern and
  south-eastern plains — Oltenia plain, Muntenia plain, Bărăgan and lower Siret plain,
  Dobrogea (four lat/lon boxes, also drawn on the map).
- **Rest of Romania** (`crop_rules.json`, `ro-romania`): the point is validated against the
  geoBoundaries ADM0 boundary; a provisional thermal band is chosen from the mean
  April–September NASA POWER temperature — warm ≥ 18 °C, temperate ≥ 16 °C, otherwise cool —
  and calendars are shifted (temperate: sensitive months +1; cool: spring sowing +1 month,
  autumn sowing −1 month, sensitive months +1). These bands are project estimates, not official
  zoning. Such rules carry `region.provisional: true`; the recommender caps confidence at
  "low" and adds a local check. Every crop group now has a regional calendar (below), so the
  band's calendar shifts are replaced for all 15 crops; the band itself still names the region
  and its provisional flag.
- Points outside Romania are rejected (422). Elevations above 800 m are disclosed.

**15 crops:** winter wheat, winter barley, winter rapeseed, maize, sunflower, soybean, pea,
oats, grain sorghum, dry beans, sugar beet, spring barley, triticale, winter rye, potato.
The rules also list cover-crop suggestions for bare-soil gaps (overwinter legume mix,
overwinter cereal cover, overwinter rye, short summer cover).

**Review status** (`review_status` in `ro_south.json`):

- *Verified against the source (2026-11-14):* FAO-56 Table 11 stage lengths, Table 12 Kc
  mid/end, Table 19 available water, Table 22 root depth and depletion fraction, Table 24 Ky;
  FAO-56 potato values; FAO EcoCrop temperature and pH ranges for the original seven crops.
- *Expert estimates pending agronomist review:* regional sowing/harvest windows; successor
  matrix and return intervals; heat, frost and sowing-drought thresholds and severities;
  soil-index components and weights; succession and late-sowing yield factors; Kc ini for
  barley, maize, sunflower, pea, soybean and rapeseed (FAO-56 crop-group values); Ky = 1.0
  assumed for spring barley, barley and rapeseed; winter-wheat stage fractions for winter
  barley and rapeseed; all Romanian parameters for the eight later crops (oats, sorghum, dry
  beans, sugar beet, spring barley, triticale, winter rye, potato); winter-wheat proxies for
  triticale and rye; cover-crop suggestions and timing.

### Agroclimatic profile

Code: `evaluator/agroclimate.py`, parameters `evaluator/rules/agroclimate.json`. The pipeline
attaches `environment["agroclimate"]` to every computed request. Only the regional calendars
read it (its elevation offsets and status); it is not part of the API result and does not
change confidence.

- **Indicators**, per usable calendar year (≥ 98 % of days observed; ≥ 10 years or the point
  is `unclassified`), summarised as median / 20th / 80th percentile: days and thermal sum
  above 5 °C, degree days above 10 °C (April–September, capped at 30 °C), dates when the
  5-day mean temperature first reaches 5 / 8 / 10 °C (from 1 February) and last stays at or
  above 10 / 5 °C, frost dates (≤ 0 °C and ≤ −2 °C) and the frost-free period, winter
  minimum, days with Tmax ≥ 32 °C in June–August, precipitation, ET₀, April–September water
  balance and agricultural-year (September–August) precipitation.
- **Elevation.** NASA POWER temperature describes the grid cell at its mean elevation.
  Temperature indicators are moved to the SRTM point elevation at 6.5 °C/km, with a
  4–7 °C/km range kept as an uncertainty interval (model assumption). Precipitation and ET₀
  are not adjusted. Without a point elevation the thermal descriptors are `uncertain`. The
  evaluator replays past seasons on the grid-cell weather as delivered (Tmin, Tmean and Tmax
  together); the same central offset (`agroclimate.temperature_offsets`) is added only inside
  three scores: heat stress (Tmax), maize maturity heat units and the EcoCrop temperature fit
  (Tmean). These feed the climate and productivity criteria and the Survival Mode seasons.
  Frost and winterkill use the grid-cell Tmin. Raw records are never rewritten, so no offset is
  applied twice; `climate_context` and `monthly_climate` describe the grid-cell record.
  Provisional: the 6.5 °C/km rate is an assumption; applying the full offset to Tmean while Tmin
  is uncorrected is a provisional choice (the Brașov potato check fits half and full offsets);
  frost uses uncorrected Tmin because night-time minima in valleys and basins follow cold-air
  pooling rather than a fixed rate. The calendars' frost dates use the offset Tmin, so calendar
  frost estimates and replay frost assessments are inconsistent (Brașov potato: 0 vs 5 of 20
  seasons with seedling frost); resolving this needs independent station minima.
- **Established thresholds** (environmental descriptors only; they do not validate crop
  calendars or suitability): EU Regulation 1305/2013 Annex III low temperature (≤ 180 days
  or ≤ 1,500 °C·day above 5 °C), dryness (P/PET ≤ 0.5) and steep slope (≥ 15 %); UNEP (1992)
  aridity classes from long-term mean P / mean ET₀. FAO-56 ET₀ stands in for PET, so class
  edges transfer only approximately.
- **Model assumptions:** the baseline envelope, the 10th–90th percentile range of the
  indicators over the 24 NASA POWER cells inside the southern rule boxes
  (`rules/agroclimate_baseline_ro.json`, built by `tools/build_agroclimate_ro.py`). A point
  is `within`, `cooler` or `warmer`; `beyond_baseline` gives the signed distance outside it per
  indicator. The southern calendars are unvalidated, so "within" means "similar climate to
  where the provisional calendars are applied", not "calendars correct here". Also assumed:
  "near threshold" = within 20 % of an Annex III limit; "near envelope edge" = within one
  standard error of the point's long-term mean.
- **Status:** `classified`; `transitional` (near a threshold or envelope edge); `uncertain`
  (elevation unknown, or the 4–7 °C/km range changes a thermal descriptor); `unclassified`.
  Every descriptor states its `basis`; `legacy` records the rules actually applied today.

On the 17 real test locations (2005–2025) the descriptors follow the expected gradients:
the southern plain points lie within the envelope; Transylvania, Moldavia, the Subcarpathians
and the mountains are cooler; Vatra Dornei is near the low-temperature threshold. Râmnicu
Sărat sits inside the Bărăgan box yet is cooler than the baseline. With FAO-56 ET₀ the
Bărăgan, Adamclisi and Danube Delta cells are semi-arid (P/ET₀ < 0.5). These are software
and consistency checks, not validation against independent agronomic evidence.

### Regional calendars

Code: `evaluator/regional_calendars.py`, parameters `evaluator/rules/regional_calendars.json`,
thermal-time baseline `evaluator/rules/regional_calendar_baseline_ro.json` (built offline from
the 24 southern grid cells). Applied by the pipeline after the rules are loaded. Crop groups:
winter cereals; winter rapeseed; warm-season spring crops (maize, sunflower, soybean, sorghum,
dry beans); cool-season spring crops (pea, oats, spring barley, sugar beet, potato). All four
are implemented. When a crop's dates cannot be placed, the calendar the engine used before is
kept (southern dates in the rule boxes, thermal-band shifts elsewhere).

**Winter cereals** (winter wheat, winter barley, triticale, winter rye). All of it is a model
assumption on top of the provisional southern calendars, not a sourced regional calendar:

- Harvest dates: the thermal time above 0 °C from 1 January that the southern cells have
  accumulated by each southern harvest date; the field's date is when it reaches the same
  amount in its median year (at the lapse-rate-corrected field elevation). The 0 °C base is an
  assumption: it matches the cardinal temperatures reported for wheat development (Porter and
  Gawith 1999, read through citing papers) and is applied unverified to the other three cereals.
- Sowing dates: the thermal time above 0 °C left between each southern sowing date and the end
  of autumn growth (5-day mean last ≥ 5 °C); the field's date leaves the same amount. The
  principle that autumn establishment depends on thermal time before dormancy is documented
  (Kanapickas et al. 2024, Lithuania); no Romanian thermal-time sowing rule was found.
- A date moves only by the days it lies outside the 10th–90th percentile range of the same
  date across the southern cells: southern-plain calendars stay unchanged, and dates change
  continuously with climate, not at the rule-box edges. A cooler point therefore lands a few
  days (about half the range) before the median thermal time. The lapse-rate range is
  reported as a shift range.
- A cereal is climatically unsuitable when its latest harvest thermal time is reached before
  the first frost after harvest (first frost on or after 1 July of the harvest year; autumn and
  winter frosts during the normal cycle do not count) in fewer than half of the years (the
  50 % share is an assumption), or when a sowing or harvest date cannot be placed in more than
  a third of the years. Every plan with it is infeasible, the crop screen marks it "not
  recommended" with the reason, and its calendar stays the southern one. It stays in the
  catalog.
- Unclassified locations (too little weather) use the southern calendars unchanged; a missing
  field elevation uses the grid-cell temperature. Both are disclosed as data gaps. The region
  and its provisional flag are unchanged, so confidence is unchanged.

Effect on the 17 test locations: southern and western plain points unchanged; winter wheat
in Transylvania and northern Moldavia sown about a week earlier and harvested 8–15 days later
(Cluj 6–28 July); Brașov harvested 14 July – 6 August instead of the cool band's 25 May –
15 June; Vatra Dornei 31 July – 26 August. Later harvests move the existing heat hazard
(which counts heat in the mid and late stages) and the longer season's water need into late
July, which lowers winter-cereal climate and water scores in cooler regions. The FAO-56 stage
fractions scaled over the adapted season keep the start of the late stage at a similar thermal
time (≈ 1,460–1,560 °C·day from 1 January) in all regions. The replay's heat, maturity and
EcoCrop scores use the same elevation offset (§2 Elevation); remaining difference: the
calendars' frost dates use the offset minimum temperature, the replay's frost hazards the
grid-cell minimum. The winter-cereal calendars have not been independently validated in any
region.

**Winter rapeseed.** Same construction and rules as the winter cereals (harvest and sowing
anchors, 10th–90th percentile clamp, unsuitability, fallbacks), with a base temperature of
3 °C, again an assumption: Junk et al. (2024) cite 3 °C as the optimal base for rapeseed
emergence, and published phenology studies use roughly 0–5 °C. Using 0 °C or 5 °C instead
moves the test locations' dates by at most 3 days. Effect: southern and western plain points
unchanged; Transylvania and Moldavia sown 7–13 days earlier (Cluj optimal window 14 August –
1 September) and harvested 4–12 days later; Brașov sown 12 August – 12 September and harvested
9–27 July instead of the cool band's 25 July and 20 May; Vatra Dornei sown from 26 July and
harvested 25 July – 15 August, so the crop occupies the field almost all year. Rapeseed after a
winter cereal depends on both adapted calendars (at Vatra Dornei the wheat harvest ends after
the rapeseed optimal window). The elevation inconsistency above applies equally: at Brașov the
calendar assumes the warmer basin while winterkill and flowering frost are scored on the colder
grid cell.

**Warm-season spring crops** (maize, sunflower, soybean, sorghum, dry beans). Different
construction, crop-specific parameters, all model assumptions on the provisional southern
calendars (`crop_parameters` in the rules file):

| Crop | Base (°C) | Sowing trigger, 5-day mean air (°C) | Basis of the values |
| --- | --- | --- | --- |
| Maize | 10, daily mean capped at 30 | 10 | 10/30 corn degree-day method; Turda sowing trials (10 °C soil) |
| Sunflower | 6 | 7 | Kiniry et al. 1992 (base); Dobrogea sowing study (7 °C soil) |
| Soybean | 10 | 10 | Common choice, literature 2.5 °C upwards; extension rule of thumb |
| Sorghum | 10 | 13 | Literature 7–13.5 °C; NSW DPI guidance (13 °C, via a search summary) |
| Dry beans | 10 | 12 | Literature 8–15 °C; Scarisbrick et al. 1976 (12–13 °C soil, England) |

- Sowing: the window moves by the days the crop's trigger date lies outside the southern
  cells' range, and never earlier than the shift of the crop's last spring frost at its
  existing seedling-frost threshold (maize −1, sunflower −4, soybean −1, sorghum +4, dry beans
  −1 °C). Air temperature stands in for soil temperature.
- Maturity (the start of the harvest window) follows thermal time from the middle of the
  adapted optimal sowing window; the harvest window keeps its southern length. Late harvest
  dates are not thermal-time anchors: above these bases thermal time barely accumulates in
  October. Soybean maturity depends mainly on day length, so its estimate is the weakest.
- Varieties: the southern calendar implies one variety. Where it would mature before the first
  autumn frost in fewer than half of the years, maize uses the existing 1,400 °C·day maturity
  check as its earliest hybrid. The other four have no stated minimum.
- Suitability: unsuitable (plans infeasible, crop screen "not recommended") when the sowing
  trigger is not reached before July in more than a third of the years; for maize, when even
  the earliest hybrid matures before the frost in fewer than half of the years; for the other
  four, only when the southern variety would not have matured before the frost in any past year.
  An unsuitable crop (any crop group) shows no growing-potential score on the crop screen.
  Otherwise a short season gives a medium-severity warning. Without the field elevation,
  unsuitability is shown as a warning, never an exclusion.
- Maturity not established: for a warned crop, every rotation containing it reports climate and
  productivity as unknown (plan and replayed seasons), because both assume a completed season;
  water and soil stay. The recommender's existing rules then keep it from ranking on unknown
  evidence (and from being recommended when less than half of the priority weight can be
  scored), but a farmer can still get it as the preferred crop, and the crop screen shows it as
  "uncertain". It is not excluded: INS county statistics show commercial soybean in several
  Transylvanian and Moldavian counties where the southern variety would not mature in time.
- When a date cannot be placed, the calendar the engine used before is kept (southern dates in
  the boxes, thermal-band shifts elsewhere).

Effect on the 17 test locations: southern and western plain points unchanged; Transylvanian
maize sown 1–3 days later with the earliest hybrid assumed; Suceava maize and sunflower sown
10–11 days later (late frosts); sunflower and dry beans mature 2–4 weeks later in Transylvania;
soybean and sorghum keep their previous calendars with a warning in Transylvania; maize is
unsuitable at Brașov and Vatra Dornei, soybean and sorghum at Brașov, sorghum at Suceava, and
all five at Vatra Dornei. Warned crops (soybean and sorghum in Transylvania, sorghum at Iași and
Râmnicu Vâlcea, soybean at Suceava, sunflower and dry beans at Brașov) no longer appear in
default recommendations at the test locations; they remain available as a preferred crop with
climate and productivity unknown. The elevation inconsistency above applies to these crops too.

**Cool-season spring crops** (pea, oats, spring barley, sugar beet, potato). Same sowing
construction as the warm-season crops with early-spring parameters, all model assumptions on
the provisional southern calendars:

| Crop | Base (°C) | Sowing trigger, 5-day mean air (°C) | Late-frost threshold (°C, existing rule) | Basis of the values |
| --- | --- | --- | --- | --- |
| Pea | 0 | 5 | −6 | Bases 0–7 °C reported; Romanian first sowing period, germination from 1–2 °C (Borcean 2013) |
| Oats | 0 | 5 | none (no rule) | As winter cereals; soil 2–3 °C and rising (BASF România) |
| Spring barley | 0 | 5 | −4 | As winter barley; germination from 3–4 °C (Borcean 2013) |
| Sugar beet | — | 5 | −3 | Soil 4–5 °C for 2–3 days (Borcean 2013); 180–220-day vegetation (KWS) |
| Potato | 2 | 6 | −2 | LINTUL-POTATO base ≈ 2 °C; soil minimum 5–6 °C at 10 cm (Corteva România) |

- Sowing: as for warm-season crops (the window moves by the days the trigger date lies outside
  the southern cells' range, never earlier than the shift of the last spring frost at the crop's
  existing seedling-frost threshold). Oats have no seedling-frost rule, so only the trigger
  applies. Soil workability (snow melt, wet soil) is not modelled. The 5 °C threshold sits at
  the upper end of the reported soil minima and is the most sensitive parameter: 4 °C or 6 °C
  move the test locations' sowing by up to 13 days.
- Maturity (pea, oats, spring barley, potato): thermal time from the middle of the adapted
  sowing window to the start of the harvest window; the window keeps its southern length. Pea
  and the spring cereals mature in summer, long before the autumn frost, at every test location.
  Potato uses the warm-season rules for crops without a stated minimum (warning when the
  southern variety would mature before the first autumn frost in fewer than half of the years,
  exclusion when in none).
- Maturity is not the harvest: frost kills potato foliage, after which tubers stop growing but
  can still be lifted once the skin has set and before the soil freezes (neither is modelled).
  The evaluator replays each season up to the middle of the harvest window. When that midpoint
  falls after the median first autumn frost, the late part of the window has no basis: the dates
  are kept (no sourced cut-off exists), the crop gets a medium-severity warning and its season is
  treated as not established (climate and productivity unknown).
- Sugar beet has no maturity stage: the root grows until lifting and the harvest follows the
  sugar factories' campaign, so its provisional harvest window is kept everywhere. A
  thermal-time harvest would have placed it after the autumn frost in most years at Cluj,
  Târgu Mureș, Brașov and Suceava, all in sugar-beet counties. Instead, fewer than 180 calendar
  days from the middle of the adapted sowing window to the end of the harvest window give a
  medium-severity warning (KWS gives 180–220 days; calendar days do not measure warmth).
  Unsuitable only when the spring does not warm to the trigger before July in more than a third
  of the years.
- Warned crops get the same treatment as warned warm-season crops (climate and productivity
  unknown for rotations containing them); a missing field elevation turns an exclusion into a
  warning.

Effect on the 17 test locations: southern and western plain points sow on the southern dates
(harvest within 2 days); Adamclisi oats and the Danube Delta crops sow 1–4 days earlier,
Timișoara and Oradea sugar beet 3 days later (late frost). Transylvania and Moldavia sow 7–19
days later (Cluj pea 13 March – 17 April, harvest 23 June – 13 July; Iași sugar beet from
3 April; Suceava 19 days later) and harvest 4–17 days later. Sugar-beet sowing starts 27 March –
1 April in Transylvania and Brașov and 3–8 April in Iași and Suceava, close to the published
"last ten days of March outside the south and west" (Borcean 2013; a comparison, not a
validation). Brașov sows 12–14 days later than the south, earlier than the cool band's month
(the calendar uses the lapse-corrected basin temperature; the range across the lapse rate is 9–26
days). Vatra Dornei sows 31–35 days later and has the only two warnings: sugar beet (171 days)
and potato, whose southern variety would mature in early October (median 5 October; median
first frost 10 October; before it in 13 of 21 years at a 2 °C base, 6 of 21 at 4 °C), with a
harvest window from 1 October
to 30 November and a replayed season to 31 October; its dates are flagged as not established
(Brașov, the next closest, has its window midpoint a month before its frost). No cool-season
crop is excluded at the test locations. The elevation inconsistency above applies.

---

## 3. Evaluator

Code: `services/engine/fieldshift/evaluator/`. `load_rules(location)` returns zone rules
(or no crops outside covered zones); `evaluate(rotation, request, environment, rules)` never
reads `priorities`.

1. **Calendar.** Each crop is placed in the first regional sowing window (adapted to the
   location for implemented crop groups, see §2) still open after
   the field is free (`available_from` for the first crop, then harvest + 7 days), using the
   optimal window or the late window with a warning. Autumn crops cross the year.
2. **Rules.** Successor matrix (good / ok / poor / forbidden, with reasons such as white
   mould, cereal diseases, Fusarium, legume after legume), return intervals (sunflower 6
   years, rapeseed and pea 4, soybean 3), maximum consecutive seasons, and excluded crops.
   The last history crop counts for the first step. A forbidden succession, interval or
   exclusion makes the plan `infeasible`, listed in `violations`.
3. **Replay.** The whole plan is moved back over every past season that fits in the weather
   record (18 seasons with 21 years of data). Per season:
   - **FAO-56 daily soil water balance**: Kc curve by growth stage, depletion fraction p,
     stress coefficient Ks. A 1.5 m profile carries water from crop to crop in two layers —
     the root zone (the only usable water; stress comes from it alone; it deepens from 0.3 m
     at sowing to the crop's FAO-56 Table 22 rooting depth by mid-season) and the soil below
     (storage recharged by drainage). Between crops the top 0.3 m dries by evaporation and
     rain refills it first.
   - **Crop hazards**: heat at flowering and grain fill, winterkill, frost at flowering or on
     seedlings, drought at sowing, maize degree days.
   - **EcoCrop temperature fit.**
   - **What-if scenario**: shifts every day's temperature and scales its rain; reference ET
     is recomputed (Penman-Monteith), so warmer air also means more demand.
4. **Scores** 0–1, higher is better. Seasons combine as 0.7 × mean + 0.3 × 20th percentile,
   penalising plans that fail in dry years.

| Criterion | Method | Basis |
| --- | --- | --- |
| `water` | Water-limited relative yield 1 − Ky (1 − ETa/ETc) (FAO-33 Ky), rainfed | derived |
| `climate` | (1 − combined hazard risk) × EcoCrop temperature fit | derived |
| `soil` | Index from succession, families and legumes, months with a main crop, residues; erosion when slope is known; time from `available_from` to the first sowing counts as bare soil (`initial_bare_days`) | estimated |
| `productivity` | Irrigated yield if irrigated × (1 − climate risk) × previous-crop factor × sowing-date factor × pH fit | estimated |

Missing weather gives `null` for water, climate and productivity. Missing texture, pH or
slope is listed in `data_gaps` and `local_checks`; unknown texture uses a loam assumption.

**Output read by the recommender:** `feasibility`, `violations`,
`criteria.{water,soil,climate,productivity}` (score, basis, summary, source_ids),
`calendar`, `warnings` (with severity), `data_gaps`, `local_checks`, `assumptions`,
`sources`, `source_ids`, `scenario_applied`, `fixture: false`. Also `details[]` per step
(water need and season rain, mean and worst WRSI, severe-shortage seasons, hazard counts,
temperature fit, irrigation need, succession class, late sowing), `replay[]` per past season
(scores, per-crop values, `field_free_from`), and `soil_inputs` / `soil_components`
(provenance of soil values; not in the public contract).

**Required environment** (from `build_environment`): `daily[]` with `date`, `tmin`, `tmax`,
`tmean`, `precip` (≥ ~6 complete years, 20 preferred); recommended humidity, dewpoint, wind,
radiation, `et0`, `static.elevation_m`, `static.soil`; optional `static.slope_pct`;
`sources[]` with `id` and `title`; top-level `data_gaps[]`; `quality`.

Not used yet: SMAP soil moisture (initial soil water), CMIP6 deltas (scenario presets), GAEZ
attainable yields, Sentinel-2 crop history.

---

## 4. Recommendation engine

Code: `services/engine/fieldshift/recommender/`. Deterministic; identical requests give
identical results apart from `generated_at`.

**Generation (`generation.py`).** Crops come only from `rules["crops"]`; excluded crops are
removed first. Candidates are all ordered triples with replacement in lexicographic order;
repeats and seasonal clashes are left to the evaluator. When n³ exceeds `max_candidates`
(**500** in `config.py`), a deterministic sample — the sequences with the smallest SHA-256
digests — is evaluated and the truncation is reported in `data_gaps`. With 15 crops
(3,375 triples) the search is therefore sampled. No three-year horizon or cyclic repetition
is assumed.

**Feasibility.** Each candidate is evaluated once per climate condition. Classes:
`feasible` (no violations and the calendar passes temporal checks), `infeasible` (a listed
violation always wins), `unknown` (malformed reply, missing status or calendar — never
treated as passing), `calendar_invalid`. Evaluator exceptions propagate (API → 503/502),
never replaced by synthetic results. A feasible candidate is **eligible** only if known
scores cover at least `min_coverage` = 50 % of the normalized priority weight and it cites
at least one resolvable source.

**Calendar checks (`validation.py`).** Exactly three steps matching the rotation; strict ISO
dates; window start ≤ end; sowing end ≤ harvest start; harvest end of step i strictly before
sowing start of step i+1; the first sowing window must not close before `available_from`
(if it opens earlier, its start is moved to `available_from` with a note). History entries
with a future `harvest_year` or crops missing from the rules are reported as gaps.

**Ranking (`ranking.py`).** Weights = priorities ÷ their sum; negative, non-numeric, boolean
or missing priorities are errors; all-zero priorities are rejected. Unknown scores produce an
interval: `lower = Σ_known wᵢsᵢ`, `upper = lower + Σ_unknown wᵢ`, `coverage = Σ_known wᵢ`.
Ranking key `(−lower, −coverage, −upper, sequence)`, so missing data never helps a plan.

**Pareto (`pareto.py`).** Objectives are positively weighted criteria; dominance is decided
only when both candidates know every objective. Statuses: `nondominated`, `dominated` (with
dominators), `undetermined`. Never presented as global optimality. Pruning by coordinate sum
gives results identical to the naive pairwise check.

**Diverse selection (`selection.py`).** Plan 1 is the top eligible candidate. Later slots use
a greedy MMR step with disclosure tiers: `diverse` (distance ≥ 0.4 and guaranteed-score gap ≤
0.15), `score_gap` (diverse but lower; gap stated in trade-offs), `low_diversity` (nearest plan
and distance stated). Within a tier: not dominated by a selected plan; utility
`(1 − λ)·lower + λ·distance + bonus` with λ = 0.3 and bonus 0.05 when the plan's strongest
criterion is new; nondominated first; rank. Distance = ½ · positional Hamming/3 + ½ · (1 −
Jaccard of crop sets) — structural only, unaware of crop families. Fewer than three eligible
candidates → fewer plans, status `limited` / `insufficient_data`, and a gap stating that no
options were invented. A `preferred_crop` may replace a non-top plan (see `docs/api.md`).

**Climate scenarios (`scenarios.py`).** `temp_change_c` and `rain_change_pct` reach the
evaluator unchanged; the recommender never adjusts scores itself. If the scenario is non-zero
and every evaluated sequence confirms `scenario_applied`, candidates are ranked on scenario
evaluations and the same candidates are re-evaluated under the **reference climate** (both
deltas 0), reporting per plan the reference feasibility, both ranks and score changes. Sequences
the evaluator could not evaluate (e.g. crops without rules) do not disable this. Otherwise
robustness is `unsupported`, a gap says the ranking does not reflect the scenario, and
confidence is capped at medium. Scenario assumptions always state that it is hypothetical,
not a NASA forecast. The reference-climate pass doubles evaluator calls.

**Current rotation → `baseline` (`rotation.py`).** The cycle continues from the history
(ordered by `harvest_year` when all entries have one, otherwise list order), at the position
with the longest consecutive match against recent history; with no match it starts from the
first crop (disclosed, local check, confidence ≤ medium; ties reported as ambiguous). It is
evaluated with the same request, never enters selection or `status`, may repeat a plan, and is
shown even with excluded crops (disclosed). An infeasible rotation is shown with its
`violations` only if the evaluator returned a valid calendar and a resolvable source;
otherwise the baseline is omitted and a gap explains why. Plans state "Higher", "Lower" or
"Not clearly different" versus the current rotation (intervals when data is missing).

**History source.** `typed`, `apia`, `spray_records` count as documented; `satellite` on the
most recent entry caps confidence at medium with a gap and a local check; `unknown`/absent
does not lower confidence but adds a gap and asks the farmer to confirm the previous crop.
Only the most recent entry's source affects confidence.

**Explanations and confidence (`explanations.py`).** All text is deterministic English built
only from evaluator fields and recommender comparisons: benefits (criteria at or above the
pool median, the evaluator's summary, non-dominance, staying feasible without the scenario),
trade-offs (criteria below median, unknown criteria, warnings, gap/similarity/dominance
disclosures, scenario changes), and an explanation (selection reason, score or interval with
weights, Pareto status, scenario status, gap counts, local checks, confidence reasons). Numbers
are printed with enough decimals (up to 4) to show real differences.

Confidence is a qualitative evidence grade, **not a probability**:

- **low** — fixture evaluation; weighted coverage < 100 %; a weighted criterion based on
  `assumed` evidence or without a source; provisional regional rules.
- **medium** — an unweighted criterion is unknown; some `estimated` evidence; no crop history;
  soil not lab-measured; scenario not applied; feasibility differs between scenario and
  reference; a high-severity warning; evaluator data gaps.
- **high** — none of the above. In practice the evaluator always marks soil and productivity
  as estimated and adds a winterkill gap, so "high" is not reached.

Confidence grades the **evidence**, not the plan's quality, and it never affects scores,
ranking or selection. Most conditions are properties of the field and the request (rules zone,
crop history, soil source, missing data), so in practice every plan of one result receives the
same grade and the same reasons. The decisive "low" condition for ordinary fields is location:
outside the four southern-plains rule boxes the engine uses provisional thermal-band rules,
which caps every plan at "low". Inside them, the floor is "medium" (soil and productivity are
always estimates). Checked with the real engine on the offline fixture: Fundulea → medium for
all plans; Cluj-Napoca → low for all plans, with "provisional regional rules" as the only
additional reason (2026-11-17).

The reasons are written into the last sentence of each plan explanation
(`"<Level> confidence (<reason>; …): a qualitative grade of the evidence, not a probability of
success."`), low-level reasons first. The web app reads that sentence (`apps/web/src/lib/
confidence.ts`) and shows the first reason under the confidence label, with all reasons on
request; `test_explanations_end_with_the_confidence_sentence_the_interface_reads` guards the
format. No structured `confidence_reasons` field exists in the contract.

Plan `source_id`s always resolve to `sources`; unresolved IDs are dropped and reported.
`scores` always carry all four criteria (`null` when unknown). `local_checks` lists the
recommender's checks then the evaluator's. `violations` appears only on `baseline`.

**Performance.** Evaluator replay dominates (> 98 % of time). Measured cold timings on the
test fixture (one process): rainfed 1.4 s, rainfed + scenario 7.4 s, irrigated 8.3 s,
irrigated + scenario + current rotation 14–16 s — about 18 % of the 90 s `ENGINE_TIMEOUT_MS`.
An integration test fails if a cold full request exceeds 25 % of the timeout.

**Example (fixture, Bărăgan, equal water/soil/climate priorities, after maize, rainfed):**
pea → winter rapeseed → winter barley (water 0.789, soil 0.863, climate 0.518, productivity
0.398); sunflower → winter wheat → winter wheat; soybean → winter barley → sunflower; the
current rotation maize/winter wheat as baseline scored lower on all four. Water-only and
productivity-only priorities, and a +2 °C / −20 % scenario, each changed plan 1. These are
software results with no agronomic claim.

---

## 5. Financial estimate (`plan.economics`)

Code: `services/engine/fieldshift/evaluator/economics.py`, run at the end of the computed
pipeline (any failure leaves the plans unchanged and adds a data gap). Data:
`evaluator/rules/economics/ro_2026.json` and `ro_counties.json`, built offline by
`services/engine/tools/build_economics_ro.py`. A rough estimate in lei per hectare per year;
not a forecast, yield or price prediction, or advice. It never changes the ranking; unknown
values are `null`, never zero.

### Calculation

Per crop (one season): `income = expected yield × price`; `costs = indexed crop budget −
nitrogen saved by a preceding legume`. Per plan: `per year = Σ over the 3 crops ÷ years
covered`; `margin = income − costs + subsidies`. Every figure is a range (bad / typical / good
year); the typical value is shown in bold.

**Plan length:** `(last harvest end − first sowing start) ÷ 365.25`, at least 0.5 years. Bare
months are inside the period and earn nothing.

**Yield (t/ha).** INS TEMPO AGR108A/AGR109A (area and production by county and holding type)
and AGR110A. County = the county containing the point (offline Eurostat GISCO boundaries).
**Commercial farms** = (total − individual holdings) production ÷ area; years with under
200 ha or under 10 % of the county's area of that crop are dropped, and with fewer than 5
years left all farms are used (labelled). Last 10 years (2016–2025); bad/typical/good = 20th
percentile / median / 80th percentile; drought years are kept on purpose. No county series →
Eurostat apro_cpsh1 national yield (labelled; triticale everywhere, e.g. sugar beet in
non-growing counties). Spring barley = "barley and two-row barley" minus "barley". At least 5
values or unknown. Irrigated: × (ICEADR irrigated ÷ rainfed yield).

**Previous-crop effect.** The rules rate each previous → crop pair good / ok / poor /
forbidden with factors 1.0 / 0.95 / 0.85 / 0.75. County averages are treated as "ok":
good → × 1.0/0.95 (≈ +5 %), ok → unchanged, poor → × 0.85/0.95 (≈ −10 %). The first crop uses
the last history crop; with no history no effect is applied. Project assumptions pending review.

**Price (lei/t).** INS TEMPO PPA102C regional farm-gate prices (lei/kg × 1,000); the field's
development region, else the national average (labelled). Median of the last 3 data years
(2023–2025); older official prices up to 5 years back are used with their year shown. The
3-year price range is listed but does not widen the income range. The farmer's own price
replaces it. Order: recent official price → labelled market estimate → official price ≤ 5
years old → unknown.

| Market estimate | Low / typical / high (lei/t) | Basis |
| --- | --- | --- |
| Field pea | 1,100 / 1,300 / 1,800 | Feed-pea sale listings for the 2026 harvest (INS stopped dry pea prices in 2007) |
| Grain sorghum | 900 / 1,000 / 1,200 | 2026 county reference price 1.00 lei/kg; listings 1.10–1.20 |
| Winter rye | 750 / 850 / 1,000 | Derived from bread wheat (850–1,017 lei/t, July 2025), which rye trades below |
| Sugar beet | 140 / 160 / 190 | Factory contracts 2025–2026: 26.2 EUR/t base, up to ~36 EUR/t with bonuses |

**Costs (lei/ha).** ICEADR conventional budgets for production year 2022–2023 (wheat, barley,
maize, sunflower, rapeseed, soybean, potato, sugar beet): budget cost per tonne × planned yield,
rainfed or irrigated. Indexed with Eurostat apri_ap_ina: nitrogen fertiliser (mean of ammonium
nitrate 33 % and urea, per kg N) share 37.3 %, mechanised work following diesel 38.2 %, the
remaining 24.5 % unchanged (shares from the ICEADR rainfed wheat budget). 2024 index: nitrogen
+8.4 %, diesel −7.9 % → factor **1.001**. Stand-in budgets (labelled, pending review): oats and
spring barley ← winter barley; triticale and rye ← winter wheat; sorghum ← maize; dry beans and
pea ← soybean. If yields are under 70 % of the budget's yield, the card warns the margin is
probably too low for a commercial farm. Not counted: rent, loans, taxes, storage, drying,
transport, own labour beyond the budgets. The farmer's own cost replaces the budget.

**Nitrogen credit.** After pea, soybean or dry beans, a non-legume's cost is reduced by
`kg N × 5.34 lei/kg N` (Eurostat 2024), with 20 / 35 / 50 kg N/ha (low / typical / high; typical
≈ 187 lei/ha). Basis: Romanian practice of 30–50 kg N/ha less after soybean or pea, and Soon
(2005) ≈ 20 kg N/ha for wheat after pea. None for legume after legume or a first crop without
history. Low cost pairs with the high saving.

**Subsidies (CAP 2023–2027, APIA).** Euro rates converted at the ECB EUR/RON rate of 30
September of the campaign year (**5.2788** for 2026).

| Payment | Rate | Counted |
| --- | --- | --- |
| BISS basic income support (PD-01) | 101.03 €/ha | Always, every plan (≈ 530 lei) |
| Soybean coupled support (PD-09) | 141.98 €/ha (2025 claim year) | Per soybean season ÷ plan years |
| Eco-scheme arable land (PD-04) | 56.28 €/ha | High estimate only (depends on the whole farm); the card says whether the plan has a legume or 3 different crops |
| Legumes for processing (PD-11) | 209.70 €/ha (2025) | Dry beans, high estimate only (needs a processing contract) |
| Sugar beet coupled support (PD-16) | 818.19 €/ha (reported for 2025; sources disagree) | Per sugar-beet season ÷ years (grown only under contract) |
| Redistributive CRISS (PD-02) | farm-size dependent | Listed, never counted |

Young-farmer support and one-off aids (drought aid, fertiliser grants) are excluded.
**GAEC 7:** the same crop twice in a row triggers a warning that payments may be reduced; no
amount is deducted. "Reported" rates come from the farming press and APIA instructions and
must be checked against the ministerial order.

**Putting it together.** Income per crop = yield (after previous-crop factor) × typical price;
costs = indexed budget − nitrogen saving. Per year: margin low = income low − costs high +
subsidies low; typical = typical − typical + typical; high = income high − costs low +
subsidies high (with eco-scheme). If any crop's income or costs is unknown, the plan's
income, costs and margin are unknown (never partly summed); subsidies are still shown.
"Of which from crop order" = Σ [(yield with factor − yield without) × typical price + typical
nitrogen saving] ÷ years; it is already inside the margin. Rounding: per crop 10 lei, per year
50 lei, yields 0.01 t/ha.

**Worked example (Călărași, rainfed, 2026 data).** Winter wheat after maize: 5.56 t/ha ×
940 lei/t (Sud-Muntenia median) ≈ 5,230 lei income; cost 5,417 × 1.001 ≈ 5,420 lei. After pea:
5.86 t/ha → ≈ 5,510 lei income; cost ≈ 5,230 lei after the 187 lei saving; crop-order effect
≈ +470 lei for the season.

**Coverage (2026 file).** Wheat, barley, maize, sunflower, rapeseed, soybean: county
(commercial) yield, regional price, ICEADR cost. Pea: county yield, market price, soybean
proxy. Oats: county, national price, barley proxy. Spring barley: derived county yield,
regional price, barley proxy. Triticale: national yield, national price (2025 only), wheat
proxy. Rye: county (mostly all farms), market price, wheat proxy. Sorghum: county (mostly all
farms), market price, maize proxy. Dry beans: county (all farms), national price, soybean
proxy. Sugar beet: county where grown else national, market price, ICEADR. Potato: county
(mostly all farms), regional price, ICEADR.

**Data provenance of the 2026 file:** INS TEMPO AGR110A county yields 2016–2025 (updated
29-06-2026); INS TEMPO PPA102C regional prices 2021–2025 (updated 11-11-2026); Eurostat GISCO
NUTS 2021 county boundaries; ECB EUR/RON 30-09-2026 (5.2788); ICEADR 2022–2023 budgets.

### Limits of the money estimate

- County and regional averages, not the field; use your own prices and costs where known.
- Market estimates are not statistics (asking prices run above farm-gate prices; rye is derived).
- Costs date from 2022–2023, indexed only for nitrogen and diesel to 2024; 2026 fertiliser
  increases (press reports of +40 %) are not reflected.
- A farmer-entered cost that already assumes a legume predecessor is reduced a second time by
  the nitrogen credit; enter costs as for a field without a legume before it.
- Price and yield are not linked (drought years usually raise prices).
- 2026 subsidy rates are as reported; eligibility is decided by APIA for the whole farm.
- Previous-crop factors and the nitrogen credit need agronomist confirmation.
- Romania only.

### Source research notes (for future data updates)

| Need | Source | Status at last review (2026-11-15) |
| --- | --- | --- |
| Yearly prices | INS producer prices, republished on MADR crop pages | madr.ro blocks automated access (HTTP 403); copy by hand |
| Weekly prices | European Commission Agri-food data portal API (`api.tech.ec.europa.eu/agrifood`) | Rate-limited; Romania oilseed series exists; cereal parameters to confirm; reference only |
| MADR weekly market bulletins | "Prețul cerealelor pe piețele reprezentative" | Latest files from 2017; not usable |
| County lease reference prices | County councils (fiscal values) | Often below market; cross-check only |
| Crop costs | ICEADR budgets; RICA/FADN farm accounts | 2025/2026 per-ha tables not found; use RICA to validate totals |
| Other coupled support | PD-10 alfalfa, PD-11 eligibility of field pea for grain | To verify before counting |
| Payment rates and eco-scheme thresholds | Yearly OMADR order (Monitorul Oficial); APIA 2026 Annex 2; MADR 2026 eco-scheme guide | 2026 rates seen only via press (OMADR 288/2026: BISS 101.03, CRISS 55.69, young farmer 55.36, PD-04 56.28 €/ha; 2025: BISS 89.34, CRISS 53.52; soybean PD-09 155 €/ha in 2024 under OMADR 185/2025; PD-11 230 €/ha in 2024; 2024 rate 4.9753 lei/€). PD-04 requires ≥ 85 % of arable land covered; optional diversification and nitrogen-fixing requirements; thresholds must be read from the guide, not press articles |

Press figures for orientation only (not data): wheat cost ≈ 800–950 lei/t; maize ≈ 6,500
lei/ha in 2026; one worked farm example ≈ 6,085 lei/ha across five crops.

Design principles kept from the original proposal: ranges never single numbers; every figure
cites a dated source; subsidies phrased as what a plan *helps* with because eligibility is
farm-wide; money stays outside the ranking until the numbers are trusted; stale data must be
labelled after its season. Ideas not implemented: farm-size, young-farmer and field-area
inputs; an "income" priority; adjusting yields with the replay; a per-field total for N
hectares.

---

## 6. Survival Mode methodology

Survival Mode reads existing results only; it computes no new agronomy (see
`docs/features.md` for the interface). Challenge years are chosen from observed
`climate_context` among years every replayed rotation covers from the same historical start:

| Challenge | Ranking (higher = harder) | Tie-breaks |
| --- | --- | --- |
| Worst drought | Climatic water deficit ET₀ − rain for the calendar year (mm) | less rain, then earlier year |
| Extreme heat | Days above 32 °C | higher mean temperature, then earlier year |
| Unpredictable rainfall | Percentile rank of the longest Apr–Sep dry spell + percentile rank of days > 20 mm | longer dry spell, then earlier year |

The selected year is the first April–September season after the field became free in that
replay. Rotations are compared only on replays with the same `field_free_from` (pairing by
`season_start_year` would compare different weather, since autumn and spring first crops start
in different years); older results without the field are aligned from the calendar and request
date, and the panel says so. The challenge score is the evaluator's season score for the
matching criterion (water for drought and erratic rain, climate for heat), shown 0–100.
"Most affected crop" considers only crops whose calendar overlaps April–September of that
year; heat exposure uses each crop's own flowering/grain-fill threshold days. Differences use
displayed whole numbers; gaps under 5 points (`SMALL_DIFFERENCE_POINTS`) are worded as small.
With a scenario, years and weather evidence stay observed and scores are scenario-adjusted.
Money estimates are not recomputed per season.

---

## 7. Assumptions and limitations

**Data.** NASA POWER is grid-cell context (≈ 0.5°), not the field. Its temperatures are moved
to the field's elevation by a fixed lapse rate (model assumption; in the replay only for heat,
maize maturity and EcoCrop temperature, never for frost), which ignores basin inversions and
slope aspect; the 4–7 °C/km range affects the calendars'
uncertainty but not the replayed scores. SoilGrids values are
modelled pedotransfer estimates, not measurements. Slope is a point-neighbourhood estimate.
Boundary sampling is sparse (≤ 3 points). Land cover is a 2021 classification. Effective
rainfall partition and runoff are not modelled; validate them against independent observations
before adding a runoff estimate. Dense parcel-wide raster statistics are future work.
OpenTopoData public limits do not support production traffic.

**Evaluation.** Calendars, successions, thresholds, soil weights and yield factors await
agronomist review; outside the southern plains, calendars are thermal-time adaptations of the
provisional southern calendars (§2, "Regional calendars"), not validated regional calendars.
Water and climate scores are correlated, not independent predictions. The soil score is a
structural proxy (families, legumes, cover months, residues, erosion), not a fertility model.
No flooding, waterlogging or erosion events are modelled; heavy-rain days are observed weather
only. No yield or profit forecast exists; `productivity` is relative potential.

**Recommendation.** Search is exhaustive only up to 500 sequences per climate condition;
beyond that a disclosed deterministic sample. No prefix pruning (the evaluator scores full
rotations only). Selection thresholds (`min_coverage` 0.5, `max_score_gap` 0.15,
`min_distance` 0.4, λ 0.3, bonus 0.05) are untuned heuristics. Diversity ignores crop
families. Robustness and score intervals appear in plan text only (no structured fields).
Current-rotation alignment matches crop IDs only (cannot distinguish winter/spring sowing
without distinct IDs; numeric APIA codes must be mapped to crop IDs first). User text is
English only; the Romanian-text detection tests are heuristic.

**Survival Mode.** One past season is one sample. A season score covers all three crops of
that replay, so later crops influence it.

**Software.** The engine keeps computing after a client cancels (no cooperative cancellation).
The evaluator's weather cache is keyed on `id(environment)`; reuse of a freed object's id with
different dates could in theory serve stale weather (30 attempts failed to trigger it).
`details`, `soil_inputs` and `soil_components` are computed but have no contract fields.

**Open questions inherited from earlier reviews.**

- Excluded crops in the current rotation: an earlier review found them reported as
  baseline `violations`; this was fixed so `violations` contains agronomic rules only and
  exclusions are reported separately (`tests/test_app_audit_fixes.py`).
- Per-sequence season counts ("18 past seasons" / "17 past seasons") appear as separate
  assumptions; could be worded per plan.
- The local gateway's 5 calculations/minute limit also counts what-if recalculations.
- Should the evaluator expose crop families for the diversity metric, and return a calendar
  and sources for every infeasible sequence?

**Next validation work.** Live POWER and SoilGrids checks across Romanian agricultural
locations and against weather stations; agronomist review of all rules and the provisional
bands; end-to-end comparison against field observations (baseline comparisons, scenarios,
score interpretation); review of the 15-crop catalog before adding crops; verification of
CAP rates against the official order.

---

## 8. References

- Allen, R. G. et al. (1998). *FAO Irrigation and Drainage Paper 56: Crop evapotranspiration*.
- Doorenbos, J. & Kassam, A. H. (1979). *FAO Irrigation and Drainage Paper 33: Yield response
  to water* (Ky factors).
- Frère, M. & Popov, G. F. (1986). FAO Water Requirement Satisfaction Index (WRSI).
- FAO EcoCrop database (temperature and pH ranges); FAO GAEZ (concepts for attainable yield).
- Crop temperature thresholds: Porter & Gawith (1999), Hatfield et al. (2011) and the
  crop-specific heat reviews listed in `crop_rules.json` (pea, maize, wheat, barley,
  sunflower/Terres Inovia).
- NASA POWER (power.larc.nasa.gov); NASA GIBS (gibs.earthdata.nasa.gov); SRTMGL1 v003
  (via opentopodata.org); ISRIC SoilGrids (isric.org); ESA WorldCover 2021 (esa-worldcover.org)
  via Microsoft Planetary Computer; geoBoundaries ADM0 ROU (pinned commit URL in
  `crop_rules.json`).
- INS TEMPO tables AGR108A, AGR109A, AGR110A, PPA102C (statistici.insse.ro).
- ICEADR, *Ghid practic tehnico-economic … estimări pentru anul de producție 2022–2023*
  (iceadr.ro/wp-content/uploads/2024/02/2023_ghid-veget.pdf); ICEADR 2022 crop guide
  (iceadr.ro/wp-content/uploads/2024/02/2022_ghid-veget.pdf).
- Eurostat apri_ap_ina, apro_cpsh1, GISCO NUTS 2021; ECB EUR/RON reference rate.
- APIA 2026 application instructions, Annex 2 (apia.org.ro/wp-content/uploads/2026/03/Anexa-2.pdf);
  MADR 2026 eco-scheme guide (madr.ro, agro-mediu 2026); Monitorul Oficial Annex 0/2026 (PD-04).
- Press sources used for reported rates: Revista Ferma (2026 advance rates; 2024 coupled-support
  order; 2026 fertiliser grant), Agrointel (2026 advance calculation; worked farm cost
  example), BZI (coupled support rates; nitrogen need of maize), Agro TV (maize and wheat
  costs), Focus Press (Constanța 2027 reference prices), Puterea (GAEC 7 rules).
- MADR wheat page (yearly INS prices); MADR RICA standard results (2019 report); INS Vrancea
  AGR110A publication; European Commission Agri-food data portal cereals API documentation.
- Soon, Y. K. (2005). Field pea–wheat rotation and soil nitrogen balance.
- Full per-source citations with URLs and retrieval dates are in the rule files'
  `sources` arrays (`ro_south.json`, `crop_rules.json`, `economics/ro_2026.json`).
