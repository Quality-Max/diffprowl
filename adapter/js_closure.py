"""Static import closures of JavaScript and TypeScript files.

Every module a spec can load through a literal specifier is part of its closure:
`import ... from`, `export ... from`, `import type`, side-effect imports, `import()`
and `require()` with literal arguments, `import x = require()`, JSON modules, index
and extension resolution. Anything this cannot resolve exactly makes the closure
unresolved. Callers must then treat the spec as unobserved and always select it.

Resolution is deliberately wider than Node's: when several candidates exist (for
example `x.ts` and `x.js`), all of them are included.
"""

import os
import re
from pathlib import Path, PurePosixPath

SOURCE_SUFFIXES = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")
MODULE_SUFFIXES = (*SOURCE_SUFFIXES, ".json", ".node")
# Specifiers written with a JS extension may name a TypeScript source.
TS_ALTERNATIVES = {".js": (".ts", ".tsx"), ".jsx": (".tsx",), ".mjs": (".mts",), ".cjs": (".cts",)}
BUILTINS = frozenset(
    "assert async_hooks buffer child_process cluster console constants crypto dgram diagnostics_channel dns "
    "domain events fs http http2 https inspector module net os path perf_hooks process punycode querystring "
    "readline repl stream string_decoder sys timers tls trace_events tty url util v8 vm wasi worker_threads "
    "zlib".split()
)
REGEX_AFTER = set("(,=:[!&|?{;+-*%<>~^")
REGEX_KEYWORDS = {
    "return", "typeof", "instanceof", "in", "of", "new", "delete", "void",
    "throw", "case", "do", "else", "yield", "await",
}  # fmt: skip
STRING = "\x01"  # Placeholder for a string literal in the code-only text.
CALL = r"\s*\(\s*" + STRING + r"(\d+)" + STRING + r"\s*[,)]"
PATTERNS = {
    "from": re.compile(r"(?<![\w$.])from\s*" + STRING + r"(\d+)" + STRING),
    "side_effect": re.compile(r"(?<![\w$.])import\s*" + STRING + r"(\d+)" + STRING),
    "call": re.compile(r"(?<![\w$.])(?:module\s*\.\s*)?(?:require(?:\s*\.\s*resolve)?|import)" + CALL),
}
# Any other use of these names loads modules this analysis cannot see.
DYNAMIC = re.compile(
    r"(?<![\w$.])(?:module\s*\.\s*)?(?:require(?:\s*\.\s*resolve)?|import)\s*\("
    r"|(?<![\w$.])(?:module\s*\.\s*)?require(?![\w$])(?!\s*(?:\(|\.\s*resolve\s*\())"
    r"|\bcreateRequire\b|\brequire\s*\.\s*(?:cache|extensions|main)\b"
)


class Unresolvable(ValueError):
    """A module dependency that static analysis cannot establish."""


def lex(text):
    """Return code with comments removed and literals replaced, plus the literal strings.

    A template literal with substitutions becomes a non-literal placeholder, but the
    code inside its substitutions is kept. Unterminated constructs raise Unresolvable.
    """
    code, strings = [], []
    index, length = 0, len(text)
    braces = []  # For each open `${`, the brace depth at which its template resumes.
    depth = 0
    last = ""  # Last significant token: a punctuation character or a word.

    def template(start):
        # Scan a template literal from just after a backtick or a closing `}`.
        nonlocal index
        chunk = []
        position = start
        while position < length:
            char = text[position]
            if char == "\\":
                chunk.append(text[position : position + 2])
                position += 2
            elif char == "`":
                index = position + 1
                return "".join(chunk), True
            elif text.startswith("${", position):
                index = position + 2
                return "".join(chunk), False
            else:
                chunk.append(char)
                position += 1
        raise Unresolvable("unterminated template literal")

    def literal(value):
        strings.append(value)
        code.append(f"{STRING}{len(strings) - 1}{STRING}")

    while index < length:
        char = text[index]
        if text.startswith("//", index):
            end = text.find("\n", index)
            index = length if end < 0 else end
        elif text.startswith("/*", index):
            end = text.find("*/", index + 2)
            if end < 0:
                raise Unresolvable("unterminated comment")
            code.append(" ")
            index = end + 2
        elif char in "'\"":
            position, chunk = index + 1, []
            while True:
                if position >= length or text[position] == "\n":
                    raise Unresolvable("unterminated string")
                if text[position] == "\\":
                    chunk.append(text[position : position + 2])
                    position += 2
                elif text[position] == char:
                    break
                else:
                    chunk.append(text[position])
                    position += 1
            literal("".join(chunk))
            index = position + 1
            last = "literal"
        elif char == "`" or (char == "}" and braces and braces[-1] == depth):
            if char == "}":
                braces.pop()
            value, closed = template(index + 1)
            if char == "`" and closed:
                literal(value)
            else:
                code.append(" `dynamic` ")
                if not closed:
                    braces.append(depth)
            last = "literal"
        elif char == "/" and last == "}":
            raise Unresolvable("slash after a closing brace could be division or a regular expression")
        elif char == "/" and (last in REGEX_AFTER or last in REGEX_KEYWORDS or not last):
            position, in_class = index + 1, False
            while True:
                if position >= length or text[position] == "\n":
                    raise Unresolvable("unterminated regular expression")
                if text[position] == "\\":
                    position += 2
                    continue
                if text[position] == "[":
                    in_class = True
                elif text[position] == "]":
                    in_class = False
                elif text[position] == "/" and not in_class:
                    break
                position += 1
            index = position + 1
            while index < length and (text[index].isalnum() or text[index] in "_$"):
                index += 1
            code.append(" /regex/ ")
            last = "literal"
        elif char.isalnum() or char in "_$":
            end = index
            while end < length and (text[end].isalnum() or text[end] in "_$"):
                end += 1
            word = text[index:end]
            code.append(word)
            index = end
            last = word
        else:
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
            code.append(char)
            index += 1
            if not char.isspace():
                last = char
    if braces:
        raise Unresolvable("unterminated template substitution")
    return "".join(code), strings


def specifiers(text):
    """Return the literal module specifiers of a source file and every string literal."""
    code, strings = lex(text)
    found = set()
    spans = []
    for pattern in PATTERNS.values():
        for match in pattern.finditer(code):
            specifier = strings[int(match.group(1))]
            if "\\" in specifier:
                raise Unresolvable("escaped module specifier")
            found.add(specifier)
            spans.append(match.span())
    for match in DYNAMIC.finditer(code):
        if not any(start <= match.start() < end for start, end in spans):
            raise Unresolvable("module loaded through a computed specifier")
    return found, strings


class Graph:
    """Resolve closures over the tracked files of one Git root."""

    def __init__(self, root, tracked):
        self.root = Path(root).resolve()
        self.tracked = set(tracked)
        self.cache = {}

    def read(self, name):
        if name not in self.cache:
            try:
                self.cache[name] = specifiers((self.root / name).read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError) as error:
                self.cache[name] = Unresolvable(type(error).__name__)
            except Unresolvable as error:
                self.cache[name] = error
        if isinstance(self.cache[name], Exception):
            raise self.cache[name]
        return self.cache[name]

    def resolve(self, specifier, importer, *, optional=False):
        """Return the tracked files a specifier may load; empty for packages and builtins."""
        if specifier.startswith(("./", "../")) or specifier in {".", ".."}:
            base = os.path.normpath(str(PurePosixPath(importer).parent / specifier)).replace(os.sep, "/")
            if base == ".." or base.startswith("../") or os.path.isabs(base):
                raise Unresolvable("import leaves the repository")
            candidates = [base, *(base + suffix for suffix in MODULE_SUFFIXES)]
            stem, suffix = os.path.splitext(base)
            candidates += [stem + alternative for alternative in TS_ALTERNATIVES.get(suffix, ())]
            candidates += [str(PurePosixPath(base, f"index{suffix}")) for suffix in MODULE_SUFFIXES]
            manifest = PurePosixPath(base, "package.json")
            manifest_path = self.root / manifest
            if str(manifest) in self.tracked or manifest_path.exists() or manifest_path.is_symlink():
                raise Unresolvable("directory import through package.json")
            found = {c for c in candidates if c in self.tracked}
            for candidate in candidates:
                path = self.root / candidate
                if candidate not in found and (path.is_file() or path.is_symlink()):
                    raise Unresolvable("relative import may load an untracked file")
            if not found and not optional:
                raise Unresolvable("relative import of a missing file")
            return found
        if specifier.startswith("node:") or specifier.split("/")[0] in BUILTINS:
            return set()
        if specifier.startswith(("/", "#", "file:")) or "?" in specifier or "!" in specifier or ":" in specifier:
            raise Unresolvable("unsupported specifier")
        parts = specifier.split("/")
        package = "/".join(parts[:2] if specifier.startswith("@") else parts[:1])
        directory = (self.root / importer).parent
        for folder in (directory, *directory.parents):
            candidate = folder / "node_modules" / package
            if candidate.exists():
                real = candidate.resolve()
                try:
                    inside = real.relative_to(self.root)
                except ValueError:
                    return set()  # An installed package: the lockfile stays a shared input.
                if "node_modules" in inside.parts:
                    return set()
                raise Unresolvable("workspace package linked into the repository")
        # A path alias or a missing package.
        raise Unresolvable("bare specifier without an installed package")

    def closure(self, start, extra=()):
        """Return (files, problem). `extra` are specifiers resolved relative to `start`."""
        files, pending = set(), [start]
        try:
            for specifier in extra:
                pending.extend(self.resolve(specifier, start, optional=True))
            while pending:
                name = pending.pop()
                if name in files:
                    continue
                files.add(name)
                suffix = PurePosixPath(name).suffix
                if suffix == ".json":
                    continue
                if suffix and suffix not in SOURCE_SUFFIXES:
                    raise Unresolvable("unsupported module file type")
                found, _ = self.read(name)
                for specifier in found:
                    pending.extend(self.resolve(specifier, name))
        except Unresolvable as error:
            return frozenset(files), str(error)
        return frozenset(files), None

    def config_closure(self, config):
        """Config files name global setup and teardown as plain strings: include every
        relative string literal that resolves to a tracked module."""
        try:
            _, strings = self.read(config)
        except Unresolvable as error:
            return frozenset({config}), str(error)
        relative = [s for s in strings if s.startswith(("./", "../")) and "\\" not in s]
        return self.closure(config, extra=relative)
