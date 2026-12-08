# Copyright (c) 2026 the Eclipse BaSyx Authors
#
# This program and the accompanying materials are made available under the terms of the MIT License, available in
# the LICENSE file of this project.
#
# SPDX-License-Identifier: MIT
"""
Applying PATCH request bodies to the patched object (the target).

A PATCH runs in two passes, so that its runtime depends on the size of the body, not on the size of the target:

1. Planning: the body is walked side by side with the target, which results in one planned update per element whose
   attributes the body changes. For each such element, it is serialized in the format "Normal" without its children,
   the body is merged into that serialization, and the result is decoded into a new element without children.
   Decoding validates the new element. Elements the body only passes through on the way to their children are not
   touched. The constraints of SubmodelElementLists, which span several elements, are checked on the planned result as
   well. The target isn't changed by this pass.
2. Applying: deepest first, the children of each changed element are moved into its new version, which then replaces
   it in its parent. As planning has already checked everything applying can raise, a valid request can't fail here.

The walk is the same for all formats, only the way an element of the body is read differs: :class:`PatchMerger` reads
bodies in the format "Normal", subclasses override its hooks :meth:`~PatchMerger._read_body_attributes` and
:meth:`~PatchMerger._read_body_children` for the other formats.
"""

import json
from dataclasses import dataclass
from typing import Any, Generic, Iterable, Optional, TypeVar, Union, Type

import werkzeug
from basyx.aas import model
from basyx.aas.adapter.json import AASToJsonEncoder
from werkzeug.exceptions import BadRequest, InternalServerError

from . import Content
from .jsonization import ServerAASToJsonEncoder, ServerStrictAASFromJsonDecoder

__all__ = ["PatchMerger", "MetadataPatchMerger", "pick_merger"]

PathSegment = Union[str, int]
_R = TypeVar("_R", bound=model.Referable)

# JSON key holding the children per modelType, e.g. "submodelElements" for "Submodel"
_CHILDREN_KEYS: dict[str, str] = {
    typ.__name__: key for typ, key in AASToJsonEncoder._get_aas_class_children_keys().items()
}

# Attribute holding the children per class, the counterpart of _CHILDREN_KEYS in the model
_CHILDREN_ATTRIBUTES: dict[type, str] = {
    model.AnnotatedRelationshipElement: "annotation",
    model.Entity: "statement",
    model.Submodel: "submodel_element",
    model.SubmodelElementCollection: "value",
    model.SubmodelElementList: "value",
}

# Keys identifying an element, which a PATCH can't change
_IDENTITY_KEYS = ("modelType", "id", "idShort")

# Keys the format "Metadata" omits per class, i.e. the keys holding the value or the children of an element. This
# repeats what basyx.aas.adapter.json.MetadataJsonEncoder removes in its serializers. Both should use one table, which
# needs a change of the SDK encoder and is out of scope for now.
_METADATA_MISSING_KEYS: dict[type, tuple[str, ...]] = {
    model.AnnotatedRelationshipElement: ("first", "second", "annotations"),
    model.AssetAdministrationShell: ("assetInformation", "submodels"),
    model.BasicEventElement: ("observed",),
    model.Blob: ("value", "contentType"),
    model.Entity: ("statements", "globalAssetId", "specificAssetIds"),
    model.File: ("value", "contentType"),
    model.MultiLanguageProperty: ("value", "valueId"),
    model.Property: ("value", "valueId"),
    model.Range: ("min", "max"),
    model.ReferenceElement: ("value",),
    model.RelationshipElement: ("first", "second"),
    model.Submodel: ("submodelElements",),
    model.SubmodelElementCollection: ("value",),
    model.SubmodelElementList: ("value",),
}

# _METADATA_MISSING_KEYS per modelType, as the hooks get the serialized element
_METADATA_MISSING_KEYS_BY_MODEL_TYPE: dict[str, tuple[str, ...]] = {
    typ.__name__: keys for typ, keys in _METADATA_MISSING_KEYS.items()
}


def _child_path(path: str, segment: PathSegment) -> str:
    """Appends the idShort or index of a child to the idShortPath of its parent, e.g. ``Collection.List[1]``."""
    if isinstance(segment, int):
        return f"{path}[{segment}]"
    return f"{path}.{segment}" if path else segment


def _describe(path: str, key: Optional[str] = None) -> str:
    """
    Names an element by its idShortPath relative to the target, e.g. ``Collection.List[1]``, or a key of it, e.g.
    ``value of Collection``.
    """
    element = path if path else "the patched element"
    return f"{key} of {element}" if key else element


def _children_of(element: object) -> Optional[model.NamespaceSet[model.SubmodelElement]]:
    """Returns the children of an element, or ``None`` if its class has none."""
    for typ, attribute in _CHILDREN_ATTRIBUTES.items():
        if isinstance(element, typ):
            return getattr(element, attribute)
    return None


def _shallow_json(element: model.Referable) -> dict[str, Any]:
    """
    Serializes an element in the format "Normal", with BLOB values but without its children. The cost depends on the
    attributes of the element only, not on its subtree.
    """
    return json.loads(json.dumps(ServerAASToJsonEncoder._remove_children(element), cls=ServerAASToJsonEncoder))


@dataclass(frozen=True)
class _PlannedElementUpdate(Generic[_R]):
    """
    The planned update of one element by a PATCH.

    :ivar path: idShortPath of the element relative to the target
    :ivar old: The element as stored
    :ivar new: The validated new version of the element, without children
    """

    path: str
    old: _R
    new: _R


class PatchMerger:
    """
    Applies a body in the format "Normal" (no content modifier) to the target.

    Each element of the body is applied to the element of the target at the same position:

    * An attribute absent from the body keeps its value, ``null`` removes it, any other value replaces it. Attribute
      values such as ``qualifiers`` or ``description`` are replaced as a whole.
    * ``modelType``, ``id`` and ``idShort`` can't be changed.
    * Children are matched by idShort, items of a SubmodelElementList by index. A child that doesn't exist in the target
      is rejected, since a PATCH never creates elements. Children absent from the body are kept.

    Unknown keys are ignored. Whether a changed element is valid (mandatory attributes, constraints) is checked by
    decoding it, the constraints of SubmodelElementLists by :meth:`_check_lists_sdk_workaround`.

    Subclasses for the other formats override :meth:`_read_body_attributes` and :meth:`_read_body_children`, which
    read an element of the body. Error messages name the element by its idShortPath relative to the target.
    """

    @classmethod
    def patch(cls, body: object, target: _R) -> _R:
        """
        :param body: The parsed JSON body of the request
        :param target: The patched object
        :return: The patched object. This is a new object, if the body changes attributes of the target itself. A
                 SubmodelElement is then already replaced in its parent, a Submodel has to be replaced in the object
                 store by the caller.
        :raises BadRequest: If the body can't be applied to the target. The target is unchanged then.
        """
        updates = cls._plan_element_updates(body, target, "")
        cls._check_lists_sdk_workaround(updates)
        cls._apply_updates(updates)
        if updates and updates[0].old is target:
            return updates[0].new
        return target

    # ------------------------------------------------------------------ pass 1: planning

    @classmethod
    def _plan_element_updates(cls, body: object, element: model.Referable, path: str) -> list[_PlannedElementUpdate]:
        """
        Plans the changes of one element and of its children, without changing them.

        :param body: The element in the body
        :param element: The element of the target at the same position
        :param path: The idShortPath of the element relative to the target
        :return: The planned updates, parents before their children
        :raises BadRequest: If the body can't be applied to the element or one of its children
        """
        target_attribs = _shallow_json(element)
        body_attribs = cls._read_body_attributes(body, target_attribs, path)
        for key in _IDENTITY_KEYS:
            if key in body_attribs and body_attribs[key] != target_attribs.get(key):
                raise BadRequest(
                    f"{key} of {_describe(path)} is {target_attribs.get(key)!r} "
                    f"and can't be changed to {body_attribs[key]!r}!"
                )

        updates: list[_PlannedElementUpdate] = []

        # plan update of element attributes by encoding to JSON -> merging -> decoding from JSON
        if any(key not in _IDENTITY_KEYS for key in body_attribs):
            merged_attribs = dict(target_attribs)
            for key, value in body_attribs.items():
                if value is None:
                    merged_attribs.pop(key, None)
                else:
                    merged_attribs[key] = value
            updated_element = cls._decode(merged_attribs, path)
            updates.append(_PlannedElementUpdate(path, element, updated_element))

        # also plan updates for every child that is present in the body
        body_children = cls._read_body_children(body, target_attribs, path)
        if body_children is None:
            return updates
        seen_segments: set[PathSegment] = set()
        for segment, child_body in body_children:
            child_path = _child_path(path, segment)
            if segment in seen_segments:
                raise BadRequest(f"{child_path} is contained more than once in the body!")
            seen_segments.add(segment)
            element_child = cls._find_child_in_element(element, segment, child_path)
            updates.extend(cls._plan_element_updates(child_body, element_child, child_path))
        return updates

    @classmethod
    def _decode(cls, merged: dict[str, Any], path: str) -> model.Referable:
        """
        Decodes the new version of an element, which validates it.

        :raises BadRequest: If the element isn't valid, e.g. lacks a mandatory attribute or violates a constraint
        """
        try:
            element = json.loads(json.dumps(merged), cls=ServerStrictAASFromJsonDecoder)
        except (KeyError, ValueError, TypeError, model.AASConstraintViolation) as e:
            raise BadRequest(f"{_describe(path)} would be invalid after the PATCH: {e}") from e
        if not isinstance(element, model.Referable):
            raise InternalServerError(
                f"Unexpected internal error while patching {_describe(path)}. Expected patched "
                f"element to be a {model.Referable.__name__!r}, got {type(element).__name__!r}"
            )
        return element

    @classmethod
    def _find_child_in_element(
        cls, element: model.Referable, segment: PathSegment, child_path: str
    ) -> model.SubmodelElement:
        """
        Finds a child of an element: by index in a SubmodelElementList, by idShort in all other elements.

        :param element: The parent element
        :param segment: The index or idShort of the child
        :param child_path: The idShortPath of the child relative to the target, for the error message
        :raises BadRequest: If the child doesn't exist, since a PATCH never creates elements
        """
        children = _children_of(element)
        if isinstance(segment, int):
            if not isinstance(element, model.SubmodelElementList):
                raise BadRequest(f"Expected a SubmodelElementList containing {child_path}, got {element!r}")
            if 0 <= segment < len(element.value):
                return element.value[segment]
            raise BadRequest(
                f"{child_path} doesn't exist on the server, since the list has only {len(element.value)} elements, "
                f"so it can't be patched!"
            )
        if children is not None:
            try:
                return children.get_object_by_attribute("id_short", segment)
            except KeyError:
                pass
        raise BadRequest(f"{child_path} doesn't exist on the server, so it can't be patched!")

    @classmethod
    def _check_lists_sdk_workaround(cls, updates: list[_PlannedElementUpdate]) -> None:
        """
        Checks the constraints of the SubmodelElementLists affected by the PATCH on their state after the PATCH, as
        :meth:`_apply_updates` would raise them otherwise: a list is affected if it or one of its items is changed.

        This is a workaround for now, since the SDK lacks a way to check these constraints without side effects: it
        repeats the checks of :meth:`basyx.aas.model.submodel.SubmodelElementList._check_constraints`, which can't be
        called on stored items. It unsets the idShort of the checked item, which raises AASd-117 for an item that is
        still contained in a list, and doesn't restore it on failure for an item that isn't. Once the SDK checks an
        item without changing it, this should call the SDK per affected item instead, and
        :meth:`_check_list_items_sdk_workaround` can be removed.
        """
        new_versions = {id(s.old): s for s in updates}
        changed_items: dict[int, list[_PlannedElementUpdate]] = {}
        for s in updates:
            if isinstance(s.new, model.SubmodelElementList):
                # Every item has to fit the new attributes of the list
                items = [
                    (new_versions[id(item)].new if id(item) in new_versions else item, _child_path(s.path, index))
                    for index, item in enumerate(s.old.value)
                ]
                cls._check_list_items_sdk_workaround(s.new, items, None, s.path)
            if isinstance(s.old.parent, model.SubmodelElementList) and id(s.old.parent) not in new_versions:
                changed_items.setdefault(id(s.old.parent), []).append(s)

        for items_of_list in changed_items.values():
            sml = items_of_list[0].old.parent
            assert isinstance(sml, model.SubmodelElementList)
            # The unchanged items already share one semanticId (AASd-114), so the first one stands for all of them
            changed = {id(s.old) for s in items_of_list}
            semantic_id = next(
                (item.semantic_id for item in sml.value if id(item) not in changed and item.semantic_id is not None),
                None,
            )
            cls._check_list_items_sdk_workaround(sml, [(s.new, s.path) for s in items_of_list], semantic_id, None)

    @classmethod
    def _check_list_items_sdk_workaround(
        cls,
        sml: model.SubmodelElementList,
        items: Iterable[tuple[model.Referable, str]],
        semantic_id: Optional[model.Reference],
        list_path: Optional[str],
    ) -> None:
        """
        Checks the constraints AASd-107, AASd-108, AASd-109 and AASd-114 for items of a list.

        This is a workaround for now, a copy of the rules of
        :meth:`basyx.aas.model.submodel.SubmodelElementList._check_constraints`, see
        :meth:`_check_lists_sdk_workaround`. It has to be kept in sync with the SDK until it can be removed.

        :param sml: The list, providing ``type_value_list_element``, ``semantic_id_list_element`` and
                    ``value_type_list_element``
        :param items: The items to check with their idShortPath relative to the target
        :param semantic_id: The semanticId the items have to share (AASd-114), or ``None`` to take the first one
        :param list_path: The idShortPath of the list, if its attributes are changed, for the error message
        """

        def fail(constraint_id: int, path: str, message: str) -> BadRequest:
            changed_list = f" after the change of {_describe(list_path)}" if list_path is not None else ""
            violation = model.AASConstraintViolation(constraint_id, message)
            return BadRequest(f"{_describe(path)} doesn't fit into its list{changed_list}: {violation}")

        for item, path in items:
            if type(item) is not sml.type_value_list_element:
                raise fail(108, path, f"Items must be of type {sml.type_value_list_element.__name__}")
            assert isinstance(item, model.SubmodelElement)  # sml.type_value_list_element is some model.SubmodelElement
            if sml.semantic_id_list_element is not None:
                if item.semantic_id is not None and item.semantic_id != sml.semantic_id_list_element:
                    raise fail(107, path, f"Items must have the semanticId {sml.semantic_id_list_element!r}")
            elif item.semantic_id is not None:
                if semantic_id is None:
                    semantic_id = item.semantic_id
                elif item.semantic_id != semantic_id:
                    raise fail(114, path, f"Items must share one semanticId, other items have {semantic_id!r}")
            if sml.type_value_list_element in (model.Property, model.Range):
                assert isinstance(item, (model.Property, model.Range)) and sml.value_type_list_element is not None
                if item.value_type is not sml.value_type_list_element:
                    raise fail(109, path, f"Items must have the valueType {sml.value_type_list_element.__name__}")

    # ------------------------------------------------------------------ pass 2: applying

    @classmethod
    def _apply_updates(cls, updates: list[_PlannedElementUpdate]) -> None:
        """
        Replaces the changed elements by their new versions, deepest first, so the new version of a changed child
        already holds its children when it replaces the old one.

        Every add hook (e.g. the constraint check of a SubmodelElementList) has to see only elements of the state after
        the PATCH, which :meth:`_check_lists_sdk_workaround` has already checked:

        * A changed child of a changed parent is put into the parent's new version together with the other children,
          not replaced in the old parent first.
        * The changed items of an unchanged SubmodelElementList are all removed before their new versions are inserted.
          Replacing them one by one would check each new item against the old versions of the others.
        """
        new_versions = {id(s.old): s.new for s in updates}
        list_replacements: dict[int, tuple[model.OrderedNamespaceSet, list[_PlannedElementUpdate]]] = {}
        for s in reversed(updates):
            old_children_nss = _children_of(s.old)
            # move children from old instance to new one
            if old_children_nss is not None:
                new_children_nss = _children_of(s.new)
                assert new_children_nss is not None  # s.old/s.new are same SubmodelElement type
                children = list(old_children_nss)
                old_children_nss.clear()
                for old_child in children:
                    # if child was updated too, use the new child instance
                    new_child = new_versions.get(id(old_child), old_child)
                    assert isinstance(new_child, model.SubmodelElement)
                    new_children_nss.add(new_child)

            parent = s.old.parent
            if parent is None or id(parent) in new_versions:
                # Without parent -> Submodel (replaced in the store), if parent also updated -> gets linked later
                continue
            # otherwise, detach old instance from parent, attach new
            parents_nss = _children_of(parent)
            assert parents_nss is not None
            if isinstance(parents_nss, model.OrderedNamespaceSet):
                # when element is in a SubmodelElementList, mark it to be replaced later
                # it cannot be replaced directly due to the constraint AASd-114 (semantic_ids of elements have to equal)
                list_replacements.setdefault(id(parents_nss), (parents_nss, []))[1].append(s)
            else:
                parents_nss.remove(s.old)
                parents_nss.add(s.new)

        # Insert changed elements into unchanged SubmodelElementList at very end to avoid semantic_id issues
        for items, replaced in list_replacements.values():
            positions = sorted((items.index(s.old), s.new) for s in replaced)
            for index, _ in reversed(positions):
                del items[index]
            for index, new in positions:
                items.insert(index, new)

    # ------------------------------------------------------------------ hooks for the formats

    @classmethod
    def _read_body_attributes(cls, body: object, target: dict[str, Any], path: str) -> dict[str, Any]:
        """
        Reads the attributes of an element of the body, i.e. everything except its children.

        :param body: The element in the body
        :param target: The element of the target at the same position, serialized without its children
        :param path: The idShortPath of the element relative to the target
        :return: The attributes in the format "Normal". ``None`` as value removes the attribute.
        :raises BadRequest: If the element doesn't follow the format
        """
        if not isinstance(body, dict):
            raise BadRequest(f"Expected a JSON object for {_describe(path)}, got {body!r}")
        children_key = _CHILDREN_KEYS.get(target["modelType"])
        return {key: value for key, value in body.items() if key != children_key}

    @classmethod
    def _read_body_children(
        cls, body: object, target: dict[str, Any], path: str
    ) -> Optional[list[tuple[PathSegment, object]]]:
        """
        Reads the children of an element of the body.

        :param body: The element in the body, already checked by :meth:`_read_body_attributes`
        :param target: The element of the target at the same position, serialized without its children
        :param path: The idShortPath of the element relative to the target
        :return: The children as pairs of their idShort (or index within a SubmodelElementList) and their body, or
                 ``None`` if the body contains no children
        :raises BadRequest: If the children don't follow the format
        """
        if not isinstance(body, dict):
            raise BadRequest(f"Expected a JSON object for {_describe(path)}, got {body!r}")
        model_type = target["modelType"]
        children_key = _CHILDREN_KEYS.get(model_type)
        if children_key is None or children_key not in body:
            return None
        children = body[children_key]
        if children is None:
            raise BadRequest(
                f"{_describe(path, children_key)} can't be null, children can only be removed through DELETE!"
            )
        if not isinstance(children, list):
            raise BadRequest(f"Expected a JSON array for {_describe(path, children_key)}, got {children!r}")

        if model_type == "SubmodelElementList":
            return list(enumerate(children))
        segments: list[tuple[PathSegment, object]] = []
        for i, child in enumerate(children):
            id_short = child.get("idShort") if isinstance(child, dict) else None
            if not isinstance(id_short, str):
                raise BadRequest(
                    f"Item {i} of {_describe(path, children_key)} has no idShort, so it can't be matched with a child "
                    f"on the server: {child!r}"
                )
            segments.append((id_short, child))
        return segments


class MetadataPatchMerger(PatchMerger):
    """
    Applies a body in the format "Metadata" (content modifier ``$metadata``) to the target.

    The body is the element without the keys holding its value or children (:data:`_METADATA_MISSING_KEYS`), e.g.
    ``value`` of a Property or ``submodelElements`` of a Submodel. A body containing one of them is rejected, as
    dropping it silently would hide errors of the client. Otherwise, the rules of :class:`PatchMerger` apply. As the
    format is flat, the children of the target are never changed.

    Whether the target has a Metadata serialization at all (Capability and Operation don't) is checked by the caller,
    the same way as for GET.
    """

    @classmethod
    def _read_body_attributes(cls, body: object, target: dict[str, Any], path: str) -> dict[str, Any]:
        attributes = super()._read_body_attributes(body, target, path)
        if not isinstance(body, dict):
            raise BadRequest(f"Expected a JSON object for {_describe(path)}, got {body!r}")
        # Checked on the body, as the attributes lack the children key, e.g. "value" of a SubmodelElementCollection
        missing_keys = _METADATA_MISSING_KEYS_BY_MODEL_TYPE.get(target["modelType"], ())
        forbidden = [key for key in missing_keys if key in body]
        if forbidden:
            raise BadRequest(
                f"{_describe(path, ' and '.join(forbidden))} can't be patched through $metadata, since the Metadata "
                f"format doesn't contain it!"
            )
        return attributes

    @classmethod
    def _read_body_children(
        cls, body: object, target: dict[str, Any], path: str
    ) -> Optional[list[tuple[PathSegment, object]]]:
        return None


def pick_merger(content: Optional[Content] = None) -> Type[PatchMerger]:
    if content is None or content is Content.NORMAL:
        return PatchMerger
    elif content is Content.METADATA:
        return MetadataPatchMerger
    else:
        raise werkzeug.exceptions.NotImplemented(f"This endpoint is not implemented for content format {content!r}!")