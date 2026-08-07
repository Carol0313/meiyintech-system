/**
 * 排料引擎冒烟测试（Node，不依赖 CEP）
 */
var fs = require('fs');
var path = require('path');
var vm = require('vm');

var root = { console: console };
root.window = root;
root.this = root;

['js/rules.js', 'js/maxrects.js', 'js/packer.js'].forEach(function (rel) {
  var code = fs.readFileSync(path.join(__dirname, '..', rel), 'utf8');
  vm.runInNewContext(code, root);
});

var items = [];
for (var i = 0; i < 12; i++) {
  items.push({
    id: 'p' + i,
    width: 80 + (i % 5) * 10,
    height: 50 + (i % 3) * 15,
    allowRotate: true,
    locked: false,
    thickness: '3.0',
    material: '镁'
  });
}

var spec = root.ShandianRules.PLATE_SPECS[0];
var spacing = root.ShandianRules.defaultSpacingForItems(items);
var result = root.ShandianPacker.packItems(items, spec, spacing);

console.log('plates', result.plate_count);
console.log('unplaced', result.unplaced.length);
result.plates.forEach(function (p, i) {
  console.log(' plate', i, 'count', p.placed_count, 'usage', p.usage_rate + '%');
  var issues = root.ShandianPacker.detectConflicts(
    p.rectangles,
    p.plate_width,
    p.plate_height,
    spacing
  );
  console.log('  conflicts', issues.length);
});

var labels = root.ShandianPacker.buildLabels(
  result.plates[0].rectangles,
  spec.width,
  spec.height,
  '广州-0807002'
);
console.log('labels sample', labels.slice(0, 3).map(function (l) { return l.text; }));
console.log('prefix parse', root.ShandianRules.parseBatchPrefix('D:/job/广州-0807002-阳片'));

if (result.unplaced.length) {
  console.error('FAIL: unexpected unplaced');
  process.exit(1);
}
if (!labels.length || labels[0].text.indexOf('广州-0807002-') !== 0) {
  console.error('FAIL: labels');
  process.exit(1);
}
console.log('OK');
