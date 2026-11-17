# Features

What a user can do in CropPilot today, where each feature lives in the code, and which
previously built features are preserved but not currently wired into the interface.

The whole workflow is on one page (`apps/web/src/app/page.tsx` → `field-dashboard.tsx`): a
full-screen map, location search, one field point, a compact planner and a Calculate button.
Additional inputs appear only when needed. Results and errors open over the same map.

## Map and location

| Feature | Behaviour | Code |
| --- | --- | --- |
| Location search | Place search through `/api/locations` (Open-Meteo/GeoNames, English labels) centres the map | `components/dashboard/location-search.tsx` |
| Field point | Click anywhere or drag the pin to select the field point | `components/dashboard/field-map.tsx` |
| Shared link | `/?lat=44.45&lon=26.5&name=Fundulea` selects that location | `lib/planning-dates.ts` |
| Map limits | Satellite imagery is the only basemap; zoom 6–17 (zoom buttons on tablet/desktop, scroll, pinch, keyboard); no wrapping; panning bounded to the world | `field-map.tsx` |
| Attribution | Leaflet attribution control (bottom right) credits Leaflet, Esri imagery and labels, and NASA GIBS when overlays are on | `field-map.tsx` |
| NASA layers | Optional regional context overlays (see below), loaded only when opened | `components/regional-map-context.tsx` |
| Weather cell and rule zones | The NASA POWER cell (0.5° × 0.625°, snapped) and the four dashed southern rule-zone boxes; outside the zone a warning says rules are provisional | `lib/regional-context.ts` (boxes copied from `ro_south.json`) |

Point requests do not include a boundary, so land-cover suitability cannot be established;
results say it must be checked before planting.

### NASA regional context layers

The **NASA layers** menu (top right) reads the EPSG:3857 GIBS capabilities document in the
browser and re-reads matrix set, native zoom, tile size, style, time values and legend at
runtime; nothing unavailable is guessed. Identifiers verified on 2026-11-14:

| Layer | Identifier | Matrix set |
| --- | --- | --- |
| SMAP root-zone soil moisture | `SMAP_L4_Analyzed_Root_Zone_Soil_Moisture` | `GoogleMapsCompatible_Level6` |
| MODIS daytime land surface temperature | `MODIS_Terra_Land_Surface_Temp_Day` | `GoogleMapsCompatible_Level7` |
| GPM IMERG precipitation rate | `IMERG_Precipitation_Rate` | `GoogleMapsCompatible_Level6` |

A month control covers the current UTC month and the preceding 59 months, showing the last
advertised daily snapshot in each month (not a monthly average); unavailable months show a
message and request no tiles. Play/pause advances months. Each layer has a toggle, opacity
slider and official legend (SVG legends from `gibs.earthdata.nasa.gov/legends/`, labels shown
as text). Attribution: **NASA GIBS / EOSDIS**; the overlays are labelled "Regional context
(km-scale), not a field measurement" and are never inputs to scores. Capability, legend and
tile failures are isolated from the base map and form.

Provider attribution is always visible in the bottom-right corner of the map (restored in the
UI redesign; see `docs/UI_REDESIGN_CHANGELOG.md`).

## Planner form

- Availability date (not before today; a past date plans from today and says so), previous
  crop with source and harvest year (not after the current year), soil type, irrigation and
  planning focus.
- **More options:** current rotation, excluded crops, soil pH, history source, irrigation
  limit, and a hypothetical climate scenario (−3…+5 °C in 0.5 °C steps, −50…+50 % rain in 5 %
  steps — the same steps as the results what-if).
- **Crop selector:** optional; lists the crops supported by the rules. The selected crop is
  assessed as the next crop and requested in a rotation; the best overall plan is retained,
  plans including it are marked in the rotation chart, and the page explains if none was found.
- **What matters most?** maps to the four engine priorities: all at 3, with the chosen focus
  at 5 ("A balanced plan" keeps all four at 3).
- Changing any input clears older results. A calculation can be cancelled. The first
  calculation shows a centred full-height loading state with one cancel control; existing
  results stay visible during recalculation.
- All inputs use the shared request contract through `lib/api.ts` and
  `lib/use-recommendations.ts` (state, cancellation, debounced recalculation).

## Results

| Feature | Behaviour | Code |
| --- | --- | --- |
| At a glance | Built from the result, without AI: best plan and first sowing window, comparison with the current rotation, main risks and checks, one line per other plan, actionable missing data, typical money line | `results-at-a-glance.tsx`, `lib/result-glance.ts` |
| Plan cards | Up to three plans: crops, sowing/harvest windows, 0–100 scores ("Unknown" for `null`, never 0), one sentence, confidence with the engine's reasons ("Why low: …", all factors on request); "Why this plan?" (benefits, trade-offs, per-crop reasons, local checks); "How this was calculated" (assumptions, missing data, sources) | `plan-card.tsx`, `lib/confidence.ts`, `recommendation-results.tsx` |
| Current rotation | A separate **Your current rotation** card with any rule violations; if a supplied rotation could not be evaluated the panel says so and points to Missing data | `plan-card.tsx` |
| Rotation calendar | Shared timeline of all plans, including the hatched bare-soil gap before the first sowing | `charts/rotation-timeline.tsx` |
| Score charts | Score meters and comparison | `charts/score-meters.tsx`, `charts/score-comparison.tsx` |
| Past seasons | "How each plan would have done": per-season water/climate/productivity from `plan.replay`; notes when a scenario was applied | `results-evidence.tsx`, `charts/replay-chart.tsx` |
| Field climate | Observed yearly hot days, rain, ET₀, dry spells and frost days from `climate_context` with trend direction; never scenario-adjusted | `charts/climate-trend-chart.tsx` |
| What-if | Recalculate with a hypothetical scenario from the results; the form follows the displayed scenario | `results-what-if.tsx` |
| Crop assessment | Individual assessment of a selected crop and up to three alternatives, separate from rotation plans | `recommendation-results.tsx` |
| Land cover notice | Prominent message for `cropland` / `incompatible` / `uncertain` screening (boundary requests) | `recommendation-results.tsx` |
| Glossary | Plain explanations of terms used in the results | `glossary.tsx` |
| Full screen | Toggle for the results panel; Escape exits | `field-dashboard.tsx` |
| Errors | A failed calculation shows one themed card with the returned reason and a warning icon, announced as an alert | `recommendation-results.tsx` |
| Demo labelling | `mode: demo` results carry a visible **Demo · fictional results** notice | `recommendation-results.tsx` |
| Print for your agronomist | Prints only the results (plans, current rotation, scores, calendar, charts, local checks, sources, assumptions, missing data, disclaimer) after a hidden "What was entered" sheet; map, form, what-if and buttons are excluded; the AI summary only if written | `analysis.css` print rules, `request-summary.tsx` |

`monthly_climate` is returned by the engine but not displayed.

### Optional AI summary

On request, computed results can be reworded in plain English by OpenAI Responses
(structured output, response storage disabled, no tools). It needs `OPENAI_API_KEY` and
`AI_SUMMARY_ENABLED` not `false`; otherwise the page says the summary is not set up and
everything else works. The model receives the field name and a trimmed, contract-valid
result (`lib/summary-payload.ts`) — no coordinates or source IDs. The server rejects summaries
containing numbers not found in the result; non-English requests are rejected; cancelled,
refused, incomplete or failed summaries leave the plans untouched. It never generates the
rotation. Code: `components/ai-summary.tsx`, `lib/server/summary.ts`.

## Survival Mode

> Don't just find the best crop rotation. Find out what happens when nature tests it.

Below the at-a-glance summary, a dark-green **Survival Mode** banner with **Challenge my
plan** (`aria-expanded`, `aria-controls`) opens a panel in place and moves focus to its
heading. It is hidden when a result has no plans and excluded from printing.

- The worst **drought**, **heat** and **unpredictable-rainfall** years are picked from the
  field's observed climate record, and every rotation (current rotation when evaluated, and
  Plans 1–3) is compared on the **same** replayed season. Selection rules and alignment are
  in `docs/agriculture.md` → Survival Mode methodology.
- Evidence cards show the observed values next to the record's median. If the most extreme
  year cannot be replayed for every rotation, the panel says so and shows the hardest fair
  year; unavailable challenges show their reason.
- **The decision:** the farmer's rotation defaults to the current rotation (or Plan 1) and
  can be changed; the question asks whether it led or fell behind the season's best
  rotation. The reveal states which scored higher and by how many points, where the
  alternative is weaker, and the plan's trade-off notes. Gaps under 5 points are described
  as a small difference for a single season. Every reveal ends with: "This compares
  historical conditions, not a prediction of future harvests."
- Unknown scores stay **Unknown** and block a head-to-head ("No fair comparison").
- With a scenario, years and weather evidence stay observed and scores are labelled
  scenario-adjusted. Demo results show "Demo · fictional weather and scores". Plans with
  low confidence are listed in "What to keep in mind". When plans carry money estimates, a
  note says they are per-year averages not recalculated for the challenge season.
- No AI model is used; no yields, damage percentages or losses are produced.
- Accessibility: labelled radio group, `aria-pressed`, text alternatives for bars, a live
  region; one-column cards at 375 px.

Code: `lib/survival.ts` (pure, deterministic), `components/survival-mode.tsx`, styles at the
end of `app/analysis.css`. Tests: `apps/web/tests/survival.test.ts` and UI tests.

## Financial estimates

Each computed plan and the current rotation carry a **Money per hectare a year (estimate)**
block: income, costs, CAP payments (listed one by one with their conditions) and what is
left, each with typical value and bad/good-year range, data year and sources, plus the
"of which from crop order" line and per-crop effects. Unknown parts show "unknown", never 0.
The at-a-glance card shows the typical margin. A fixed label says it is an estimate from
county averages and past prices, not a forecast, and that subsidies must be checked with
APIA. A **Your prices and costs** form (`components/money-inputs.tsx`, `plan-money.tsx`,
`lib/money.ts`) lists crops without official figures first and lets the farmer replace any
price or cost; values are used for that calculation only and never stored. The estimate
never changes ranking. Method: `docs/agriculture.md` → Financial estimate.

## Appearance and accessibility

- Light/dark appearance follows the operating system (`prefers-color-scheme`) automatically;
  there is no theme selector and no stored preference. All colours, type sizes, spacing,
  radii, shadows and motion come from the design tokens in `app/tokens.css`; the interface
  styles live in `app/design-system.css` (full description in `docs/UI_REDESIGN_CHANGELOG.md`).
- Palette: deep forest green brand, sage and olive support, warm off-white/stone surfaces,
  charcoal text and muted amber/terracotta for highlights and warnings, with a matching dark
  theme. Geographic imagery keeps its own colours.
- Each plan has one fixed identity colour (Plan 1 forest, Plan 2 sage, Plan 3 amber, current
  rotation dashed slate) in plan cards, score comparisons, the rotation calendar, the replay
  chart and Survival Mode. Every coloured mark is also labelled with the plan's name, and the
  current rotation additionally uses dashed outlines and hatching.
- Panels share one card system (18 px corners, quiet borders, soft shadows), consistent
  controls (44 px inputs, 40 px buttons) and visible keyboard focus rings; heading focus is
  programmatic without a visible box unless reached by keyboard.
- Thin themed scrollbars throughout, including the results region (kept visible so long
  results are discoverable).
- Notices pair a tinted surface and coloured rule with a bold title (info, warning, error).
  Confidence is shown as text plus a three-step meter. Low-contrast pairs were removed:
  body and secondary text meet WCAG AA (4.5:1) in both themes.
- `prefers-reduced-motion` disables transitions and the loading shimmer.
- Dropdown options use themed highlight colours via the browser's customizable select picker
  where supported; other browsers keep their native picker.
- The CropPilot leaf and wordmark adapt to the theme; `app/icon.svg` is the favicon. The
  results header reads "Your crop plans".
- The shared `Icon` SVG suppresses hydration attribute warnings caused by extensions such as
  Dark Reader.

## Dormant features (preserved, not wired into any page)

These modules are complete, still type-checked and covered by tests, but no page imports
them since the main page returned to point selection. They are intentionally kept for future
development; reactivating them is feature work, not part of the cleanup.

| Feature | Modules | Tests | Notes |
| --- | --- | --- | --- |
| **Field boundary drawing** | `components/dashboard/parcel-map.tsx`, `lib/parcel-geometry.ts` | `dashboard.test.ts`, `dashboard-components.test.tsx` | Corner clicks and freehand drags trace the outline; finish, undo, cancel and clear controls; ≤ 100 boundary points (contract limit); invalid and self-intersecting shapes rejected; a representative interior coordinate is derived for the request. The API and engine still accept `field_boundary` and run boundary sampling and land-cover screening |
| **Field-part analysis** | `lib/use-part-recommendations.ts`, `parcel-map.tsx` (`startPart`), `parcel-geometry.ts` (`MAX_FIELD_PARTS = 5`) | geometry tests | Up to five non-overlapping parts, each calculated as a separate request sharing the other form details; per-part waiting/loading/done/error states and cancellation. Unoutlined areas are not analysed. Last checked in a browser on 2026-11-15 with two synthetic parts (potato and pea) |
| Earlier full calculator | `components/calculator.tsx`, `components/location-map.tsx`, `components/ui/button.tsx`, `components/ui/form-section.tsx` | `dashboard-components.test.tsx` | Former `/calculator` page (the route now redirects to `/`) |
| Preview dashboard | `components/dashboard/{priority-panel,compatibility-card,kpi-cards,scenario-panel}.tsx`, `lib/demo-priorities.ts`, `lib/dashboard-scenario.ts` | `dashboard*.test.*` | Visibly fictional preview ranking with five 0–100 sliders; never sent as real analysis |
| Local PDF selection | `components/dashboard/pdf-upload.tsx`, `lib/pdf-file.ts` | `dashboard.test.ts` | Local-only file validation placeholder; nothing is uploaded |
| Manual theme selector | `components/theme-control.tsx` | — | Sets `data-theme`; the current stylesheets only use `prefers-color-scheme`, so CSS rules would be needed to reactivate it |

`/calculator` and `/chart-previews` remain as redirects so old links keep working.
