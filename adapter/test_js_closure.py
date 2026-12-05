import os
from pathlib import Path
import tempfile
import unittest

from js_closure import Graph, Unresolvable, lex, specifiers


class Specifiers(unittest.TestCase):
    def found(self, text):
        return specifiers(text)[0]

    def test_every_literal_import_form(self):
        text = """
import { a } from './a';
import type { T } from "./types";
import './side-effect';
export * from './reexport';
export { b as c } from './b';
export type { U } from './u';
const legacy = require('./legacy');
const moduleMethod = module.require('./module-method');
const path = require.resolve('./resolved');
import fixture = require('./fixture.json');
const lazy = await import('./lazy');
const tpl = require(`./template`);
"""
        self.assertEqual(
            self.found(text),
            {
                "./a",
                "./types",
                "./side-effect",
                "./reexport",
                "./b",
                "./u",
                "./legacy",
                "./module-method",
                "./resolved",
                "./fixture.json",
                "./lazy",
                "./template",
            },
        )

    def test_comments_strings_and_regexes_do_not_hide_or_invent_imports(self):
        text = """
// import { x } from './commented';
/* require('./block-comment') */
const message = "require(variable) and import('./in-string')";
const re = /["'`]/g; const half = total / 2 / 3;
const quote = '\\'';
import { real } from './real'; // trailing
"""
        self.assertEqual(self.found(text), {"./real"})

    def test_template_substitutions_are_still_scanned(self):
        self.assertEqual(self.found("const s = `a ${require('./inner')} b ${`${x}`}`;"), {"./inner"})
        with self.assertRaises(Unresolvable):
            self.found("const s = `${require(name)}`;")

    def test_computed_and_indirect_loads_are_unresolvable(self):
        for text in [
            "require(name)",
            "require('./a' + suffix)",
            "require(`./${name}`)",
            "await import(path)",
            "const r = require; r('./a')",
            "const { createRequire } = require('node:module'); createRequire(__filename)('./a')",
            "delete require.cache[key]",
            "module.require(name)",
            "const load = module.require.bind(module); load('./a')",
            "const ratio = { valueOf: () => 10 } / require('./divisor') / 2;",
            r"const setup = require('./set\u0075p');",
            r"const setup = require(`./set\u0075p`);",
        ]:
            with self.subTest(text):
                with self.assertRaises(Unresolvable):
                    self.found(text)

    def test_unterminated_constructs_are_unresolvable(self):
        for text in ["const a = 'open", "/* open", "const t = `open", "const r = /open"]:
            with self.subTest(text):
                with self.assertRaises(Unresolvable):
                    lex(text)


class Closures(unittest.TestCase):
    FILES = {
        "tests/a.spec.ts": "import { h } from './helpers/one';\nimport data from './data.json';\n",
        "tests/helpers/one.ts": "export * from './two';\nimport type { T } from '../types';\n",
        "tests/helpers/two.ts": "import { cycle } from './cycle-a';\nexport const two = 2;\n",
        "tests/helpers/cycle-a.ts": "import './cycle-b';\nexport const cycle = 1;\n",
        "tests/helpers/cycle-b.ts": "import './cycle-a';\n",
        "tests/types.ts": "export type T = string;\n",
        "tests/data.json": "{}\n",
        "tests/b.spec.ts": "const util = require('./util');\nimport { test } from '@playwright/test';\nimport fs from 'node:fs';\nimport path from 'path';\n",
        "tests/util/index.ts": "export const util = 1;\n",
        "tests/extensionless.spec.ts": "const loader = require('./loader');\n",
        "tests/loader": "module.exports = require('./types');\n",
        "tests/esm.spec.ts": "import { two } from './helpers/two.js';\n",
        "tests/alias.spec.ts": "import { x } from '@app/helpers';\n",
        "tests/missing.spec.ts": "import { x } from './nowhere';\n",
        "tests/ignored.spec.ts": "import { x } from './generated';\n",
        "tests/outside.spec.ts": "import { x } from '../../elsewhere';\n",
        "tests/workspace.spec.ts": "import { w } from 'local-workspace';\n",
        "playwright.config.ts": (
            "import { defineConfig } from '@playwright/test';\n"
            "export default defineConfig({ testDir: './tests', globalSetup: './tests/global-setup',\n"
            "  globalTeardown: require.resolve('./tests/global-teardown') });\n"
        ),
        "tests/global-setup.ts": "import { seed } from './seed';\n",
        "tests/seed.ts": "export const seed = 1;\n",
        "tests/global-teardown.ts": "export default async () => {};\n",
        "packages/local-workspace/index.js": "module.exports = {};\n",
    }

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        for name, text in self.FILES.items():
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_text(text)
        (self.root / "tests/generated.ts").write_text("export const x = 1;\n")  # Exists, untracked.
        (self.root / "node_modules/@playwright/test").mkdir(parents=True)
        os.symlink(self.root / "packages/local-workspace", self.root / "node_modules/local-workspace")
        self.graph = Graph(self.root, self.FILES)

    def test_helper_chains_reexports_type_imports_json_index_and_cycles(self):
        files, problem = self.graph.closure("tests/a.spec.ts")
        self.assertIsNone(problem)
        self.assertEqual(
            files,
            {
                "tests/a.spec.ts",
                "tests/helpers/one.ts",
                "tests/helpers/two.ts",
                "tests/helpers/cycle-a.ts",
                "tests/helpers/cycle-b.ts",
                "tests/types.ts",
                "tests/data.json",
            },
        )
        self.assertEqual(self.graph.closure("tests/b.spec.ts"), ({"tests/b.spec.ts", "tests/util/index.ts"}, None))
        files, problem = self.graph.closure("tests/esm.spec.ts")
        self.assertIsNone(problem)
        self.assertIn("tests/helpers/two.ts", files)

    def test_aliases_missing_untracked_outside_and_workspace_imports_are_unresolved(self):
        for spec in ["alias", "missing", "ignored", "outside", "workspace"]:
            with self.subTest(spec):
                _, problem = self.graph.closure(f"tests/{spec}.spec.ts")
                self.assertIsNotNone(problem)

    def test_ignored_candidates_cannot_shadow_a_tracked_module(self):
        for name in ("tests/util.js", "tests/util/package.json"):
            with self.subTest(name):
                path = self.root / name
                path.write_text("{}")
                try:
                    _, problem = self.graph.closure("tests/b.spec.ts")
                    self.assertIsNotNone(problem)
                finally:
                    path.unlink()

    def test_extensionless_javascript_is_scanned_for_transitive_imports(self):
        files, problem = self.graph.closure("tests/extensionless.spec.ts")
        self.assertIsNone(problem)
        self.assertEqual(files, {"tests/extensionless.spec.ts", "tests/loader", "tests/types.ts"})

    def test_config_closure_follows_setup_named_as_plain_strings(self):
        files, problem = self.graph.config_closure("playwright.config.ts")
        self.assertIsNone(problem)
        self.assertEqual(
            files,
            {"playwright.config.ts", "tests/global-setup.ts", "tests/seed.ts", "tests/global-teardown.ts"},
        )
