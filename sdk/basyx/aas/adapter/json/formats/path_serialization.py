# Copyright (c) 2026 the Eclipse BaSyx Authors
#
# This program and the accompanying materials are made available under the terms of the MIT License, available in
# the LICENSE file of this project.
#
# SPDX-License-Identifier: MIT
"""
Module for serializing Asset Administration Shell objects to the JSON format "Path" (content modifier ``$path``)
"""

from typing import Callable, Dict, Iterable, List, Tuple, Type

from basyx.aas import model
from basyx.aas.adapter import _generic, _ordering

from ..json_serialization import AASToJsonEncoder

# Types for which the $path content modifier returns the idShort of the requested element and a list
# of idShort paths to its child elements (AAS API Part 2).
_PATH_SUPPORTED_TYPES: Tuple[type, ...] = (
    model.Submodel,
    model.SubmodelElementCollection,
    model.SubmodelElementList,
    model.AnnotatedRelationshipElement,
    model.Entity,
)


class PathJsonEncoder(AASToJsonEncoder):
    """
    Custom JSONEncoder that serializes selected AAS objects as the list of idShortPaths reachable
    from them (``$path`` content modifier). Supported inputs are :class:`~basyx.aas.model.submodel.Submodel`,
    :class:`~basyx.aas.model.submodel.SubmodelElementCollection`,
    :class:`~basyx.aas.model.submodel.SubmodelElementList`,
    :class:`~basyx.aas.model.submodel.AnnotatedRelationshipElement`, and :class:`~basyx.aas.model.submodel.Entity`.
    Any other type raises :class:`TypeError`.

    The idShortPaths of children are listed in a canonical order: Elements of a SubmodelElementList in the order of
    the list, all other children sorted by their idShort.

    :param deep: If True (default), all descendants on all sublevels are included. If False, only
                 the requested element and its direct children are included. Compare to
                 SerializationModifier level.
    :raises TypeError: If the object is of an unsupported type
    :raises ValueError: If the object has no idShort (e.g. an element of a SubmodelElementList), so no idShortPath
                        can be computed for it
    """

    @classmethod
    def _get_aas_class_serializers(cls) -> Dict[Type, Callable]:
        # All other AAS classes are rejected
        serializers: Dict[Type, Callable] = {typ: cls._no_path for typ in super()._get_aas_class_serializers()}
        serializers.update({typ: cls._referable_to_path for typ in _PATH_SUPPORTED_TYPES})
        return serializers

    @classmethod
    def _get_aas_class_no_children_serializers(cls) -> Dict[Type, Callable]:
        return {typ: cls._referable_to_path_no_children for typ in _PATH_SUPPORTED_TYPES}

    @classmethod
    def _no_path(cls, obj: object):
        raise TypeError(
            f"Object of type {type(obj).__name__} has no $path representation; "
            f"supported types are: {', '.join(t.__name__ for t in _PATH_SUPPORTED_TYPES)}."
        )

    @classmethod
    def _referable_to_path_no_children(cls, obj: model.Referable) -> List[str]:
        return cls._referable_to_path(obj, deep=False)

    @classmethod
    def _referable_to_path(cls, obj: model.Referable, deep: bool = True) -> List[str]:
        if isinstance(obj, model.Submodel):
            # Submodel is Identifiable; its idShort is optional and never part of an idShortPath.
            paths: List[str] = []
            cls._append_children(paths, obj.submodel_element, [], deep)
            return paths
        # For the remaining supported types the idShort of the requested element is the root of
        # every returned idShortPath. If it is missing, no path can be computed from this element.
        id_short = _generic.serializable_id_short(obj)
        if id_short is None:
            raise ValueError(f"{obj!r} has no idShort, so no idShortPath can be computed for it!")
        prefix = [id_short]
        paths = [model.Referable.build_id_short_path(prefix)]
        if isinstance(obj, model.SubmodelElementList):
            cls._append_indexed_children(paths, obj.value, prefix, deep)
        elif isinstance(obj, model.SubmodelElementCollection):
            cls._append_children(paths, obj.value, prefix, deep)
        elif isinstance(obj, model.Entity):
            cls._append_children(paths, obj.statement, prefix, deep)
        elif isinstance(obj, model.AnnotatedRelationshipElement):
            cls._append_children(paths, obj.annotation, prefix, deep)
        return paths

    @classmethod
    def _append_children(
        cls, paths: List[str], children: Iterable[model.SubmodelElement], prefix: List[str], deep: bool
    ) -> None:
        for child in sorted(children, key=_ordering.referable_sort_key):
            if child.id_short is None:
                raise ValueError(
                    f"{child!r} has no idShort, so no idShortPath can be computed for it!"
                )
            child_prefix = prefix + [child.id_short]
            paths.append(model.Referable.build_id_short_path(child_prefix))
            if deep:
                cls._recurse(paths, child, child_prefix)

    @classmethod
    def _append_indexed_children(
        cls, paths: List[str], children: Iterable[model.SubmodelElement], prefix: List[str], deep: bool
    ) -> None:
        for index, child in enumerate(children):
            child_prefix = prefix + [str(index)]
            paths.append(model.Referable.build_id_short_path(child_prefix))
            if deep:
                cls._recurse(paths, child, child_prefix)

    @classmethod
    def _recurse(cls, paths: List[str], element: object, prefix: List[str]) -> None:
        # Only called with deep=True, as a shallow listing does not descend into the children
        if isinstance(element, model.SubmodelElementList):
            cls._append_indexed_children(paths, element.value, prefix, True)
        elif isinstance(element, model.SubmodelElementCollection):
            cls._append_children(paths, element.value, prefix, True)
        elif isinstance(element, model.Entity):
            cls._append_children(paths, element.statement, prefix, True)
        elif isinstance(element, model.AnnotatedRelationshipElement):
            cls._append_children(paths, element.annotation, prefix, True)
        # Leaf elements have no children to traverse into.
