# How recommendations are made

CropPilot is a rule-based screening tool, not a forecast. Its crop rules are provisional
estimates that **have not been validated by agronomists**. Scores compare rotations with each
other; they are not yields, profits or probabilities.

## Data

| Source | Used for |
| --- | --- |
| NASA POWER | Daily weather, about 20 years (required) |
| SoilGrids | Soil texture, pH and organic carbon |
| SRTM | Elevation and slope |
| ESA WorldCover | Land-cover check when a field boundary is sent |
| INS, Eurostat, ICEADR, APIA, ECB | Yields, prices, costs and subsidies (bundled file) |

Soil and terrain are optional. Anything missing is reported and shown as "Unknown", never as zero.

## Scoring a rotation

Each three-crop rotation is placed on a calendar, checked against rotation rules (which crop may
follow which, and how often a crop may return), then replayed over the past seasons in the
weather record.

- **Water:** how much of its water need each crop would have met (FAO-56 soil water balance).
- **Climate:** heat, frost, winterkill and drought at sowing, plus temperature fit (FAO EcoCrop).
- **Soil:** crop succession, legumes, residues, time under cover and slope.
- **Productivity:** relative growing potential from the factors above and soil pH.

Seasons are combined as 70 % average and 30 % 20th percentile, so plans that fail in bad years
score lower.

## Choosing plans

The farmer's priorities weight the four scores. The best plan comes first; the other two are
chosen to be good but different. With all 15 crops there are 3,375 possible rotations, so the
engine evaluates a fixed sample of 500 and says so.

Confidence describes the evidence, not the quality of a plan. It is at most medium in the
southern plains and low elsewhere, where the regional rules are provisional.

## Agroclimatic profile

Each field is described by its growing season, warmth, frost dates and dryness, and compared with
the southern plains. NASA temperatures describe a large grid cell, so they are adjusted to the
field's elevation at 6.5 °C per km (an assumption). Replayed frost and winterkill checks use the
unadjusted grid minimum, because cold air pools in valleys, so they can disagree with the
calendars' frost dates.

## Regional calendars

The base calendars describe the southern plains. Elsewhere, sowing and harvest dates shift with
spring warming, late frosts and accumulated warmth, using separate settings for each crop.

- A crop that cannot complete its season is excluded.
- A crop that may not mature is marked uncertain, with unknown climate and productivity scores.

The settings and their sources are in `regional_calendars.json` and `agroclimate.json`, under
`services/engine/fieldshift/evaluator/rules/`.

## Money estimate

Income is county yield × regional price; costs come from published crop budgets; basic CAP
payments are added. Figures are in lei per hectare per year, with low, typical and high values.
Farmers can enter their own prices and costs. The estimate never affects the ranking. Rates and
sources are in `rules/economics/ro_2026.json`; check subsidies with APIA.

## Survival Mode

Survival Mode picks the driest, hottest and most erratic years from the field's weather record and
compares the rotations on the same past season. One season is one example, not a prediction.

## Validation

The calendars were compared with a small set of published Romanian trials. Only 10 independent
records could be compared, with none for maize, winter barley, triticale, rye, oats or dry beans.
Most of them agree equally well with the unadjusted southern calendars, so this **does not
validate the regional calendars**. The records and results are in `services/engine/validation/`.

A source used to set a rule never counts as independent evidence for that crop. Trial dates are
compared with the calendar windows in days, with no pass mark.

## Main limitations

- Weather describes a grid cell of roughly 50 km, and soil values are modelled. Neither replaces
  field measurements.
- Soybean maturity depends on day length, which is not modelled.
- Runoff, flooding, waterlogging, pests and soil fertility are not modelled.
- Costs date from 2022–2023 and are only partly adjusted for later prices.
- Land-cover suitability is not checked when only a point is selected.
