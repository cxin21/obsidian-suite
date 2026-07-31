"""Internal library shared by hook scripts, the writer, and tests.

This package is installed editable (``pip install -e .[dev]``) so hook scripts
and tests can do ``from hooks.lib import canonical_path`` regardless of the
current working directory. ``pyproject.toml`` lists ``hooks`` and ``hooks.*``
under ``[tool.setuptools.packages.find]`` to register this package.

Modules:

- ``canonical_path`` — path normalization, containment, and vault classification
  (single source of truth for path semantics; no substring vault checks
  anywhere else in the plugin).
"""
