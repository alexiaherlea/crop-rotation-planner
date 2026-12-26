import assert from "node:assert/strict";
import { test } from "node:test";
import { requestSchema } from "@croppilot/contracts";
import {
  addCorner,
  addFreehand,
  createParcel,
  MAX_BOUNDARY_POINTS,
  validateFieldPart,
  tracePoints,
  type Coordinate,
  type DrawSegment,
} from "../src/lib/parcel-geometry";

const rectangle: Coordinate[] = [
  [26, 44],
  [26.001, 44],
  [26.001, 44.001],
  [26, 44.001],
];

test("WGS84 polygon gives hectares and a centre in latitude/longitude contract order", () => {
  const field = createParcel(rectangle);
  assert.ok(field.areaHectares! > 0.88 && field.areaHectares! < 0.9);
  assert.ok(Math.abs(field.location.latitude - 44.0005) < 1e-8);
  assert.ok(Math.abs(field.location.longitude - 26.0005) < 1e-8);
  assert.deepEqual(field.boundary?.[0], field.boundary?.at(-1));
  assert.deepEqual(rectangle.length, 4);
});

test("a drawn field can be sent in the recommendation request", () => {
  const field = createParcel(rectangle);
  assert.ok(field.boundary);
  const request = requestSchema.parse({
    location: field.location,
    field_boundary: { type: "Polygon", coordinates: [field.boundary] },
    available_from: "2026-11-15",
    priorities: { water: 3, soil: 3, climate: 3 },
    constraints: { irrigated: false, excluded_crops: [] },
    scenario: { temp_change_c: 0, rain_change_pct: 0 },
  });
  assert.deepEqual(request.field_boundary?.coordinates[0], field.boundary);
  assert.deepEqual(request.location, field.location);
});

test("field parts must stay inside the field and not overlap", () => {
  const field = createParcel(rectangle);
  const left = createParcel([[26, 44], [26.0005, 44], [26.0005, 44.001], [26, 44.001]]);
  const right = createParcel([[26.0005, 44], [26.001, 44], [26.001, 44.001], [26.0005, 44.001]]);
  const overlapping = createParcel([[26.0004, 44], [26.0009, 44], [26.0009, 44.001], [26.0004, 44.001]]);
  const outside = createParcel([[25.9998, 44], [26.0002, 44], [26.0002, 44.001], [25.9998, 44.001]]);
  assert.doesNotThrow(() => validateFieldPart(field, left, []));
  assert.doesNotThrow(() => validateFieldPart(field, right, [left]));
  assert.throws(() => validateFieldPart(field, overlapping, [left]), /cannot overlap/);
  assert.throws(() => validateFieldPart(field, outside, []), /inside the field/);
  assert.throws(() => validateFieldPart(field, right, Array(5).fill(left)), /at most 5/);
});

test("concave field boundaries keep the NASA representative point inside the parcel", () => {
  const field = createParcel([
    [26, 44],
    [26.004, 44],
    [26.004, 44.001],
    [26.001, 44.001],
    [26.001, 44.004],
    [26, 44.004],
  ]);
  const [longitude, latitude] = [
    field.location.longitude,
    field.location.latitude,
  ];
  assert.ok(longitude > 26 && longitude < 26.004);
  assert.ok(latitude > 44 && latitude < 44.004);
  assert.ok(latitude < 44.001 || longitude < 26.001);
});

test("field boundaries respect the request contract's point limit", () => {
  const detailed = Array.from(
    { length: MAX_BOUNDARY_POINTS + 1 },
    (_, index) => {
      const angle = (2 * Math.PI * index) / (MAX_BOUNDARY_POINTS + 1);
      return [
        26 + 0.001 * Math.cos(angle),
        44 + 0.001 * Math.sin(angle),
      ] as Coordinate;
    },
  );
  assert.throws(
    () => createParcel(detailed),
    new RegExp(`at most ${MAX_BOUNDARY_POINTS} points`),
  );
});

test("clockwise and counterclockwise outlines measure the same field", () => {
  const first = createParcel(rectangle);
  const reversed = createParcel([...rectangle].reverse());
  const closed = createParcel([...rectangle, rectangle[0]]);
  assert.ok(Math.abs(first.areaHectares! - reversed.areaHectares!) < 1e-8);
  assert.equal(first.areaHectares, closed.areaHectares);
});

test("crossed, touching, collapsed, incomplete, and invalid-coordinate outlines are rejected", () => {
  assert.throws(
    () =>
      createParcel([
        [26, 44],
        [26.002, 44.002],
        [26, 44.002],
        [26.002, 44],
      ]),
    /crosses itself/,
  );
  assert.throws(
    () => createParcel([...rectangle, rectangle[1]]),
    /touches itself/,
  );
  assert.throws(
    () =>
      createParcel([
        [26, 44],
        [26.001, 44],
        [26.002, 44],
      ]),
    /no usable area/,
  );
  assert.throws(() => createParcel(rectangle.slice(0, 2)), /at least three/);
  assert.throws(() =>
    createParcel([
      [181, 44],
      [26, 44],
      [26, 45],
    ]),
  );
});

test("freehand simplification preserves the straight corners and the curve endpoints", () => {
  let trace: DrawSegment[] = [];
  trace = addCorner(trace, [26, 44]);
  trace = addCorner(trace, [26.001, 44]);
  const straightCorners = tracePoints(trace);
  const curve: Coordinate[] = [
    [26.001, 44],
    [26.00101, 44.0002],
    [26.00099, 44.0004],
    [26.00101, 44.0006],
    [26.001, 44.001],
  ];
  trace = addFreehand(trace, curve, 0.00005);
  assert.deepEqual(
    trace.slice(0, 2).flatMap((segment) => segment.points),
    straightCorners,
  );
  assert.deepEqual(trace.at(-1)?.points[0], curve[0]);
  assert.deepEqual(trace.at(-1)?.points.at(-1), curve.at(-1));
  assert.ok(trace.at(-1)!.points.length < curve.length);
  trace = addCorner(trace, [26, 44.001]);
  assert.ok(createParcel(tracePoints(trace)).areaHectares! > 0);
  assert.deepEqual(tracePoints(trace.slice(0, -2)), straightCorners);
});

test("repeated clicks are deduplicated and a curve can start a fresh outline", () => {
  const trace = addCorner([], [26, 44]);
  assert.equal(addCorner(trace, [26, 44]), trace);
  assert.equal(
    tracePoints(
      addFreehand(
        [],
        [
          [26, 44],
          [26.001, 44.001],
        ],
        0.00001,
      ),
    ).length,
    2,
  );
  assert.deepEqual(addFreehand([], [], 0.00001), []);
});

test("autumn sowing hint covers 6 November to the end of February only", async () => {
  const { afterAutumnSowing } = await import("../src/lib/planning-dates");
  assert.equal(afterAutumnSowing("2026-11-05"), false);
  assert.equal(afterAutumnSowing("2026-11-06"), true);
  assert.equal(afterAutumnSowing("2027-02-28"), true);
  assert.equal(afterAutumnSowing("2027-03-01"), false);
  assert.equal(afterAutumnSowing("2026-09-20"), false);
  assert.equal(afterAutumnSowing("not a date"), false);
});

test("a page link can center the map inside Romania only", async () => {
  const { fieldFromQuery } = await import("../src/lib/planning-dates");
  assert.deepEqual(fieldFromQuery("?lat=44.45&lon=26.5&name=Example%20field"), { name: "Example field", latitude: 44.45, longitude: 26.5 });
  assert.equal(fieldFromQuery("?lat=44.45&lon=26.5")?.name, "Your field");
  assert.equal(fieldFromQuery("?lat=40&lon=26.5"), null);
  assert.equal(fieldFromQuery("?lat=abc&lon=26.5"), null);
  assert.equal(fieldFromQuery(""), null);
});
