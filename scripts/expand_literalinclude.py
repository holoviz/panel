"""
Replaces the literalinclude directives in the markdown copies of the docs
with the code they include, since the build copies the MyST source verbatim.
"""
import ast
import re
import sys

from pathlib import Path

ROOT = Path(__file__).parent.parent
DOC_DIR = ROOT / "doc"
MARKDOWN_DIR = ROOT / "builtdocs" / "markdown"

LITERALINCLUDE_RE = re.compile(
    r"^(`{3,})\{literalinclude\}\s+(\S+)\s*\n((?::\w[\w-]*:.*\n)*)\1[ \t]*$", re.M
)


def include(source_file, match):
    fence, path, option_lines = match.groups()
    options = dict(re.match(r":([\w-]+):\s*(.*)", line).groups() for line in option_lines.splitlines())
    unsupported = set(options) - {"language", "pyobject"}
    if unsupported:
        raise ValueError(f"{source_file}: unsupported literalinclude options {unsupported}")
    code = (source_file.parent / path).read_text(encoding="utf-8")
    if "pyobject" in options:
        tree = ast.parse(code)
        node = next(n for n in tree.body if getattr(n, "name", None) == options["pyobject"])
        code = ast.get_source_segment(code, node, padded=True)
    return f"{fence}{options.get('language', '')}\n{code.rstrip()}\n{fence}"


def main(markdown_dir=MARKDOWN_DIR):
    for md in sorted(Path(markdown_dir).rglob("*.md")):
        text = md.read_text(encoding="utf-8")
        if "{literalinclude}" not in text:
            continue
        source = DOC_DIR / md.relative_to(markdown_dir)
        md.write_text(LITERALINCLUDE_RE.sub(lambda m: include(source, m), text), encoding="utf-8")


if __name__ == "__main__":
    main(*sys.argv[1:])
