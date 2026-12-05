// Summarizes JUnit XML for the CI job summary. No test reads it.
const fs = require('node:fs');
const xml = fs.readFileSync(process.argv[2], 'utf8');
console.log(`tests: ${(xml.match(/<testcase /g) || []).length}`);
