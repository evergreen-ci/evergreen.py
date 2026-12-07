# -*- encoding: utf-8 -*-
"""
Load project configuration files that use includes and cross-file YAML anchors.

Evergreen resolves YAML aliases against anchors defined in any earlier file of a
project configuration's include list (see the ``include`` project setting). A
file relying on such cross-file anchors cannot be parsed with a bare
``yaml.safe_load``: the PyYAML composer raises a ComposerError as soon as it
reaches an alias the file does not define itself. Parse those files with
:func:`load_included_file` instead, which mirrors Evergreen's own preprocessing:

- anchors defined in earlier included files are visible to later ones,
- a file's own definitions shadow ones inherited from earlier files,
- within one file, later definitions shadow earlier ones, as in plain YAML.
"""

from __future__ import annotations

import functools
from pathlib import Path
from typing import Any, Dict, Iterator, Optional, Union

import yaml
from yaml.events import AliasEvent

PathLike = Union[str, Path]


class _CrossFileLoader(yaml.SafeLoader):
    """
    SafeLoader whose anchor table survives composition.

    Composer.compose_document() resets self.anchors after every document, which
    would destroy the inherited anchor table, and raises on redefining an anchor
    an earlier include already defined. Both behaviors are incompatible with
    cross-file anchors, so this subclass overrides them.
    """

    def compose_document(self) -> Any:
        # Identical to Composer.compose_document, minus the `self.anchors = {}` reset.
        self.get_event()  # type: ignore[no-untyped-call]  # DocumentStart
        node = self.compose_node(None, None)
        self.get_event()  # type: ignore[no-untyped-call]  # DocumentEnd
        return node

    def compose_node(self, parent: Any, index: Any) -> Any:
        if not self.check_event(AliasEvent):  # type: ignore[no-untyped-call]
            # Let an anchor definition shadow one inherited from an earlier
            # include instead of raising 'found duplicate anchor'.
            anchor = self.peek_event().anchor  # type: ignore[no-untyped-call]
            if anchor is not None:
                self.anchors.pop(anchor, None)
        return super().compose_node(parent, index)


def _compose_anchors(path: Path, anchors: Dict[str, Any]) -> Dict[str, Any]:
    """Compose a file into the shared anchor table and return the updated table."""
    loader = _CrossFileLoader(path.read_text(encoding="utf-8"))
    loader.anchors = anchors
    loader.get_single_node()
    return loader.anchors


@functools.cache
def _seed_tables(project_config: Path, base_dir: Path) -> Dict[Path, Dict[str, Any]]:
    """
    Return, per included file, the anchor table visible to that file.

    The tables contain composed YAML nodes; constructing data from a node never
    mutates it, so handing nodes out of the cache is safe. Constructed Python
    objects are built fresh on every load_included_file() call.
    """
    tables: Dict[Path, Dict[str, Any]] = {}
    anchors: Dict[str, Any] = {}
    for path in iter_include_files(project_config, base_dir):
        tables[path.resolve()] = dict(anchors)
        anchors = _compose_anchors(path, anchors)
    return tables


def iter_include_files(
    project_config: PathLike, base_dir: Optional[PathLike] = None
) -> Iterator[Path]:
    """
    Yield the files a project configuration includes, in include order.

    :param project_config: Path to the project configuration file.
    :param base_dir: Directory that include paths are relative to. Defaults to
        the current working directory, matching the evergreen CLI, which is run
        from the repository root.
    :return: Iterator of paths to the included files.
    """
    root = yaml.safe_load(Path(project_config).read_text(encoding="utf-8")) or {}
    includes = root.get("include") or []
    if not isinstance(includes, list):
        raise ValueError(f"{project_config} has a non-list include statement.")
    base = Path(base_dir) if base_dir else Path()
    for entry in includes:
        path = base / entry["filename"]
        if not path.is_file():
            raise FileNotFoundError(f"{project_config} includes missing component {path}.")
        yield path


def load_included_file(
    path: PathLike, project_config: PathLike, base_dir: Optional[PathLike] = None
) -> Any:
    """
    Parse one included file of a project configuration, resolving cross-file anchors.

    Anchor definitions from every file earlier in the include list of the
    project configuration are visible, matching how Evergreen itself evaluates
    the project. Anchor tables are cached, but the returned object is
    constructed fresh on every call.

    :param path: Path to the included file.
    :param project_config: Path to the project configuration that includes it.
    :param base_dir: Directory that include paths are relative to; see
        iter_include_files.
    :return: Parsed contents of the file.
    """
    path = Path(path)
    tables = _seed_tables(Path(project_config), Path(base_dir or Path()))
    try:
        seed = tables[path.resolve()]
    except KeyError:
        raise ValueError(f"{path} is not included by {project_config}.") from None

    loader = _CrossFileLoader(path.read_text(encoding="utf-8"))
    loader.anchors = dict(seed)
    return loader.get_single_data()


def resolve_include_path(
    path: PathLike, project_config: PathLike, base_dir: Optional[PathLike] = None
) -> Optional[Path]:
    """
    Return the absolute path of an included file, if the project config includes it.

    :param path: Path to the included file.
    :param project_config: Path to the project configuration.
    :param base_dir: Directory that include paths are relative to; see
        iter_include_files.
    :return: Resolved path, or None if the project config does not include it.
    """
    tables = _seed_tables(Path(project_config), Path(base_dir or Path()))
    resolved = Path(path).resolve()
    return resolved if resolved in tables else None
