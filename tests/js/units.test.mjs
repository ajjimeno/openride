// Units in openride/web/i18n.js under node (run by tests/test_units.py): fmt.distance, fmt.speed...
// in metric and imperial, the locale default, and form fields that never drift.
import assert from 'node:assert/strict';

const i18n = await import(new URL('../../openride/web/i18n.js', import.meta.url));
const { fmt, _install, _installUnits, toUnit, fromUnit, unitInput, readUnitInput, localeUnits, resolveUnits, unitSystem,
  M_PER_MI, M_PER_FT, KG_PER_LB } = i18n;

// the exact definitions (the same as openride/units.py)
assert.equal(M_PER_MI, 1609.344);
assert.equal(M_PER_FT, 0.3048);
assert.equal(KG_PER_LB, 0.45359237);

// metric is the default
_install({}, 'en');
assert.equal(unitSystem(), 'metric');
assert.equal(fmt.distance(12345), '12.3 km');
assert.equal(fmt.distance(12345, 2), '12.35 km');
assert.equal(fmt.km(12345, 2), '12.35 km', 'the old name still works');
assert.equal(fmt.speed(32.44), '32.4 km/h');
assert.equal(fmt.elevation(1234.4), '1,234 m');
assert.equal(fmt.weight(75), '75.0 kg');
assert.equal(fmt.temp(20), '20 °C');
assert.equal(fmt.climbRate(1000), '1,000 m/h');
assert.equal(fmt.distanceAuto(450), '450 m');
assert.equal(fmt.distanceAuto(1500), '1.5 km');
assert.equal(fmt.value('distance', 12345, 2), '12.35');
assert.equal(fmt.unit('speed'), 'km/h');
assert.equal(fmt.distance(null), '-- km');

// imperial
_installUnits('imperial');
assert.equal(unitSystem(), 'imperial');
assert.equal(fmt.distance(1609.344), '1.0 mi');
assert.equal(fmt.distance(160934.4, 0), '100 mi');
assert.equal(fmt.distance(100000, 0), '62 mi');
assert.equal(fmt.speed(40), '24.9 mph');
assert.equal(fmt.elevation(1000), '3,281 ft');
assert.equal(fmt.elevation(8848), '29,029 ft');
assert.equal(fmt.weight(75), '165.3 lb');
assert.equal(fmt.temp(20), '68 °F');
assert.equal(fmt.temp(-40), '-40 °F');
assert.equal(fmt.climbRate(1000), '3,281 ft/h');
assert.equal(fmt.distanceAuto(100), '328 ft');
assert.equal(fmt.distanceAuto(304), '997 ft');
assert.equal(fmt.distanceAuto(1609.344), '1.0 mi');
assert.equal(fmt.unit('distance'), 'mi');
assert.equal(fmt.unit('height'), 'ft');
assert.equal(fmt.unit('weight'), 'lb');
assert.equal(fmt.value('speed', 32.18688, 1), '20.0');

// Spanish formatting with imperial units
_install({}, 'es');
assert.equal(fmt.distance(16093.44, 1), '10,0 mi');
assert.equal(fmt.elevation(10000), '32.808 ft');
_install({}, 'en');

// conversions both ways
const close = (a, b, eps = 1e-9) => assert.ok(Math.abs(a - b) < eps, `${a} != ${b}`);
close(toUnit('distance', 1609.344), 1);
close(fromUnit('distance', 1), 1609.344);
close(toUnit('distanceKm', 1.609344), 1);
close(fromUnit('speed', 10), 16.09344);
close(fromUnit('weight', 1), 0.45359237);
close(fromUnit('temp', 212), 100);
close(toUnit('distance', 5000, 'metric'), 5);
close(fromUnit('distance', 5, 'metric'), 5000);

// form fields: lb shown with one decimal, read back in kg; an untouched field never drifts
assert.equal(unitInput('weight', 75, 1), '165.3');
assert.equal(readUnitInput('weight', '165.3', 75, 1), 75, 'untouched: the exact kg come back');
close(readUnitInput('weight', '165', 75, 1), 165 * 0.45359237);
for (let lb = 80; lb <= 400; lb += 0.1) {    // typed, saved in kg, shown again: the same number
  const shown = Number(lb.toFixed(1));
  const kg = readUnitInput('weight', String(shown), null, 1);
  assert.equal(Number(unitInput('weight', kg, 1)), shown);
  assert.equal(readUnitInput('weight', unitInput('weight', kg, 1), kg, 1), kg, 'save after reload keeps it');
}
for (let kg = 40; kg <= 150; kg += 0.37) {       // many saves of an untouched field: no drift
  let v = kg;
  for (let i = 0; i < 5; i++) v = readUnitInput('weight', unitInput('weight', v, 1), v, 1);
  assert.equal(v, kg);
}
assert.ok(Number.isNaN(readUnitInput('weight', '', 75)));
// the field was drawn in other units than the ones now in use
_installUnits('metric');
assert.equal(readUnitInput('weight', '165.3', 75, 1, 'imperial'), 75);
assert.equal(unitInput('weight', 75.04, 1), '75');
assert.equal(readUnitInput('weight', '75', 75.04, 1), 75.04);
assert.equal(readUnitInput('weight', '76', 75.04, 1), 76);
assert.equal(readUnitInput('distance', '12.3', null, 1), 12300);

// the default from the locale; an explicit choice wins
assert.equal(localeUnits(['en-US', 'en']), 'imperial');
assert.equal(localeUnits(['en_US']), 'imperial');
assert.equal(localeUnits(['en-GB', 'en-US']), 'metric');
assert.equal(localeUnits(['es-US']), 'metric');
assert.equal(localeUnits(['es-ES']), 'metric');
assert.equal(localeUnits(['en']), 'metric');
assert.equal(localeUnits([]), 'metric');
assert.equal(resolveUnits('auto', ['en-US']), 'imperial');
assert.equal(resolveUnits('metric', ['en-US']), 'metric');
assert.equal(resolveUnits('imperial', ['es-ES']), 'imperial');
assert.equal(resolveUnits('bogus', ['de-DE']), 'metric');

console.log('units: ok');
