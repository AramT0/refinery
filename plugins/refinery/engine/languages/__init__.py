"""
The languages the engine knows.

To add one, put a file or a folder for it next to this one. It holds a
subclass of base.Language and sets LANGUAGE to an instance of it. It is
found by itself; no other file has to change.
"""

import importlib
import pkgutil
from pathlib import PurePosixPath

def load_languages():
    names = sorted(module.name for module in pkgutil.iter_modules(__path__) if module.name != "base")

    return [importlib.import_module(f"{__name__}.{name}").LANGUAGE for name in names]

def register(languages):
    """Replaces the known languages. Two of them cannot claim the same file, name or key."""

    claims = [
        claim for language in languages
        for claim in (("key", language.key), *(("name", name) for name in language.names),
                      *(("extension", extension) for extension in language.extensions))
    ]
    twice = sorted({f"{kind} {value}" for kind, value in claims if claims.count((kind, value)) > 1})

    if twice:
        raise ValueError(f"Two languages use the same {', '.join(twice)}.")

    LANGUAGES[:] = languages

def find_language(path):
    """The Language of a file by its extension, or None for other files."""

    suffix = PurePosixPath(path).suffix

    return next((language for language in LANGUAGES if suffix in language.extensions), None)

def get_language_by_key(key):
    language = next((language for language in LANGUAGES if language.key == key), None)

    if language is None:
        raise ValueError(f"Unknown language: {key}. Known: {', '.join(language.key for language in LANGUAGES)}.")

    return language

def get_language(path):
    """The file's language as reports name it, e.g. "typescript", or None."""

    language = find_language(path)

    return language.get_name(path) if language else None

def get_display_names():
    """Name in reports → name for people, in alphabetical order."""

    return dict(sorted(name for language in LANGUAGES for name in language.names.items()))

def join_names(names, word):
    """["A", "B", "C"], "or" → "A, B or C" """

    *first, last = names

    return f"{', '.join(first)} {word} {last}" if first else last

LANGUAGES = []
register(load_languages())
