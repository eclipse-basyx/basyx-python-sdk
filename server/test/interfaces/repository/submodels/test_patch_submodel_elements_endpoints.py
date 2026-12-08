# Copyright (c) 2026 the Eclipse BaSyx Authors
#
# This program and the accompanying materials are made available under the terms of the MIT License, available in
# the LICENSE file of this project.
#
# SPDX-License-Identifier: MIT
"""
Endpoint tests for PatchSubmodelElementByPath: ``PATCH /submodels/<id>/submodel-elements/<idShortPath>``
(Content=Normal), ``.../<idShortPath>/$metadata`` and ``.../<idShortPath>/$value``.

The specification (IDTA-01002 V3.1.1, Annex C "SerializationModifier Examples") defines PATCH as a tree-shaped update:
every element in the body must already exist on the server at the same position with the same ``modelType``, and if
one of them does not exist, nothing is changed. A SubmodelElementList may be patched with fewer items than on the
server (matched by index), but not with more. Success is ``204 No Content``.

Where the specification is silent, the tests pin down the following behavior:
    * PATCH never creates elements (creation goes through PUT). A missing target yields ``404``, unknown elements in
      the body yield ``400``.
    * An empty array (a collection's or list's ``value``) means "nothing to patch", in line with the specification
      allowing lists shorter than the existing ones.
    * ``404`` is only returned when the Submodel or the idShortPath in the URL does not exist. Everything wrong in the
      body yields ``400``.
    * Only attributes present in the body are changed. Absent attributes and absent children stay unchanged.
    * ``null`` clears an optional attribute. ``null`` on a mandatory attribute or on a container yields ``400``.
    * The body may be partial: an absent attribute keeps its value, mandatory or not. Unknown keys are ignored. A
      body ``idShort`` differing from the last segment of the idShortPath yields ``400``.
    * A patched element violating a metamodel constraint yields ``400`` and nothing is changed.
    * ``?level=deep`` is accepted, ``?level=core`` yields ``400``. On ``$metadata`` every ``?level`` yields ``400``.
    * ``?extent`` yields ``400`` with any value.
    * XML is not supported: an XML request body yields ``415 Unsupported Media Type``.

The rules specific to ``$metadata`` and ``$value`` are listed on their test classes.
"""

import decimal
import json

from app.util.converters import base64url_encode
from basyx.aas import model

from ...format_utils import (
    FormatClient,
    inject_format_clients,
    with_json_client,
    with_xml_client,
)
from ..helpers import RepositoryEndpointTestBase, element_of

SUBMODEL_ID = "https://example.org/PatchSubmodel"
ELEMENTS_PATH = f"/submodels/{base64url_encode(SUBMODEL_ID)}/submodel-elements"


class SubmodelElementPatchTestBase(RepositoryEndpointTestBase):
    """
    Every test starts with the Submodel built by :meth:`create_submodel` in the store::

        PatchSubmodel
        ├── Temperature    Property xs:int = 20 (description "Temperature")
        ├── Collection     SubmodelElementCollection
        │   └── Nested     Property xs:string = "nested"
        ├── List           SubmodelElementList of Property xs:int = [1, 2]
        ├── Range          Range xs:int = 0..10
        ├── Blob           Blob application/octet-stream = b"data"
        ├── Capability     Capability
        ├── Operation      Operation
        ├── OperationList  SubmodelElementList of Operation = [Operation]
        ├── Entity         Entity CoManagedEntity
        │   └── Statement  Property xs:string = "statement"
        ├── Relationship   AnnotatedRelationshipElement Temperature -> Range
        │   └── Annotation Property xs:string = "annotation"
        ├── MultiLanguage  MultiLanguageProperty {"en": "Hello"}
        ├── Reference      ReferenceElement -> https://example.org/Old
        └── Event          BasicEventElement observed Temperature, output, on

    idShortPaths in URLs are URL-encoded, e.g. ``List[1]`` is sent as ``List%5B1%5D``.
    """

    @staticmethod
    def create_submodel() -> model.Submodel:
        return model.Submodel(
            SUBMODEL_ID,
            id_short="PatchSubmodel",
            submodel_element=(
                model.Property(
                    "Temperature",
                    model.datatypes.Int,
                    20,
                    description=model.MultiLanguageTextType({"en": "Temperature"}),
                ),
                model.SubmodelElementCollection(
                    "Collection", value=(model.Property("Nested", model.datatypes.String, "nested"),)
                ),
                model.SubmodelElementList(
                    "List",
                    model.Property,
                    value=(
                        model.Property(None, model.datatypes.Int, 1),
                        model.Property(None, model.datatypes.Int, 2),
                    ),
                    value_type_list_element=model.datatypes.Int,
                ),
                model.Range("Range", model.datatypes.Int, min=0, max=10),
                model.Blob("Blob", "application/octet-stream", b"data"),
                model.Capability("Capability"),
                model.Operation("Operation"),
                model.SubmodelElementList("OperationList", model.Operation, value=(model.Operation(None),)),
                model.Entity(
                    "Entity",
                    model.EntityType.CO_MANAGED_ENTITY,
                    statement=(model.Property("Statement", model.datatypes.String, "statement"),),
                ),
                model.AnnotatedRelationshipElement(
                    "Relationship",
                    first=model.ModelReference(
                        (
                            model.Key(model.KeyTypes.SUBMODEL, SUBMODEL_ID),
                            model.Key(model.KeyTypes.PROPERTY, "Temperature"),
                        ),
                        model.Property,
                    ),
                    second=model.ModelReference(
                        (model.Key(model.KeyTypes.SUBMODEL, SUBMODEL_ID), model.Key(model.KeyTypes.RANGE, "Range")),
                        model.Range,
                    ),
                    annotation=(model.Property("Annotation", model.datatypes.String, "annotation"),),
                ),
                model.MultiLanguageProperty("MultiLanguage", model.MultiLanguageTextType({"en": "Hello"})),
                model.ReferenceElement(
                    "Reference",
                    model.ExternalReference((model.Key(model.KeyTypes.GLOBAL_REFERENCE, "https://example.org/Old"),)),
                ),
                model.BasicEventElement(
                    "Event",
                    model.ModelReference(
                        (
                            model.Key(model.KeyTypes.SUBMODEL, SUBMODEL_ID),
                            model.Key(model.KeyTypes.PROPERTY, "Temperature"),
                        ),
                        model.Property,
                    ),
                    model.Direction.OUTPUT,
                    model.StateOfEvent.ON,
                ),
            ),
        )

    def setUp(self) -> None:
        super().setUp()
        self.object_store.add(self.create_submodel())

    def stored_submodel(self) -> model.Submodel:
        submodel = self.object_store.get_item(SUBMODEL_ID)
        assert isinstance(submodel, model.Submodel)
        return submodel


@inject_format_clients
class SubmodelElementPatchEndpointTest(SubmodelElementPatchTestBase):
    """
    Endpoint tests for ``PATCH /submodels/<id>/submodel-elements/<idShortPath>`` (Content=Normal).

    Normal is defined for every SubmodelElement type, including Capability and Operation.
    """

    # ------------------------------------------------------------------ success

    @with_json_client
    def test_submodel_element_patch_success(self, format_client: FormatClient):
        body = {"modelType": "Property", "idShort": "Temperature", "valueType": "xs:int", "value": "25"}

        response = format_client.patch(f"{ELEMENTS_PATH}/Temperature", data=json.dumps(body))

        self.assert_204(response)
        self.assertEqual(25, element_of(self.stored_submodel(), "Temperature", model.Property).value)

    @with_json_client
    def test_submodel_element_patch_changes_only_present_attributes(self, format_client: FormatClient):
        body = {"modelType": "Property", "idShort": "Temperature", "valueType": "xs:int", "category": "PARAMETER"}

        response = format_client.patch(f"{ELEMENTS_PATH}/Temperature", data=json.dumps(body))

        self.assert_204(response)
        temperature = element_of(self.stored_submodel(), "Temperature", model.Property)
        self.assertEqual("PARAMETER", temperature.category)
        self.assertEqual(20, temperature.value)
        self.assertEqual(model.MultiLanguageTextType({"en": "Temperature"}), temperature.description)

    @with_json_client
    def test_submodel_element_patch_nested_element(self, format_client: FormatClient):
        body = {"modelType": "Property", "idShort": "Nested", "valueType": "xs:string", "value": "patched"}

        response = format_client.patch(f"{ELEMENTS_PATH}/Collection.Nested", data=json.dumps(body))

        self.assert_204(response)
        self.assertEqual("patched", element_of(self.stored_submodel(), ["Collection", "Nested"], model.Property).value)

    @with_json_client
    def test_submodel_element_patch_list_item(self, format_client: FormatClient):
        body = {"modelType": "Property", "valueType": "xs:int", "value": "20"}

        response = format_client.patch(f"{ELEMENTS_PATH}/List%5B1%5D", data=json.dumps(body))

        self.assert_204(response)
        stored_list = element_of(self.stored_submodel(), "List", model.SubmodelElementList)
        self.assertEqual([1, 20], [item.value for item in stored_list.value])

    @with_json_client
    def test_submodel_element_patch_collection_child(self, format_client: FormatClient):
        body = {
            "modelType": "SubmodelElementCollection",
            "idShort": "Collection",
            "value": [
                {"modelType": "Property", "idShort": "Nested", "valueType": "xs:string", "value": "patched"},
            ],
        }

        response = format_client.patch(f"{ELEMENTS_PATH}/Collection", data=json.dumps(body))

        self.assert_204(response)
        self.assertEqual("patched", element_of(self.stored_submodel(), ["Collection", "Nested"], model.Property).value)

    @with_json_client
    def test_submodel_element_patch_empty_collection_value_changes_nothing(self, format_client: FormatClient):
        body = {"modelType": "SubmodelElementCollection", "idShort": "Collection", "value": []}

        response = format_client.patch(f"{ELEMENTS_PATH}/Collection", data=json.dumps(body))

        self.assert_204(response)
        self.assertEqual("nested", element_of(self.stored_submodel(), ["Collection", "Nested"], model.Property).value)

    @with_json_client
    def test_submodel_element_patch_collection_attributes_keep_children_attached(self, format_client: FormatClient):
        body = {"modelType": "SubmodelElementCollection", "idShort": "Collection", "category": "PARAMETER"}

        response = format_client.patch(f"{ELEMENTS_PATH}/Collection", data=json.dumps(body))

        self.assert_204(response)
        stored = self.stored_submodel()
        collection = element_of(stored, "Collection", model.SubmodelElementCollection)
        self.assertEqual("PARAMETER", collection.category)
        self.assertIs(stored, collection.parent)
        nested = element_of(stored, ["Collection", "Nested"], model.Property)
        self.assertEqual("nested", nested.value)
        self.assertIs(collection, nested.parent)

    @with_json_client
    def test_submodel_element_patch_collection_and_child_together(self, format_client: FormatClient):
        body = {
            "modelType": "SubmodelElementCollection",
            "idShort": "Collection",
            "category": "PARAMETER",
            "value": [
                {"modelType": "Property", "idShort": "Nested", "valueType": "xs:string", "value": "patched"},
            ],
        }

        response = format_client.patch(f"{ELEMENTS_PATH}/Collection", data=json.dumps(body))

        self.assert_204(response)
        stored = self.stored_submodel()
        collection = element_of(stored, "Collection", model.SubmodelElementCollection)
        nested = element_of(stored, ["Collection", "Nested"], model.Property)
        self.assertEqual("PARAMETER", collection.category)
        self.assertEqual("patched", nested.value)
        self.assertIs(stored, collection.parent)
        self.assertIs(collection, nested.parent)

    @with_json_client
    def test_submodel_element_patch_list_and_one_of_its_items_together(self, format_client: FormatClient):
        body = {
            "modelType": "SubmodelElementList",
            "idShort": "List",
            "category": "PARAMETER",
            "value": [
                {"modelType": "Property", "valueType": "xs:int"},
                {"modelType": "Property", "valueType": "xs:int", "value": "20"},
            ],
        }

        response = format_client.patch(f"{ELEMENTS_PATH}/List", data=json.dumps(body))

        self.assert_204(response)
        stored = self.stored_submodel()
        stored_list = element_of(stored, "List", model.SubmodelElementList)
        self.assertEqual("PARAMETER", stored_list.category)
        self.assertEqual([1, 20], [item.value for item in stored_list.value])
        self.assertIs(stored, stored_list.parent)
        self.assertTrue(all(item.parent is stored_list for item in stored_list.value))

    @with_json_client
    def test_submodel_element_patch_list_attributes_and_items_together(self, format_client: FormatClient):
        body = {
            "modelType": "SubmodelElementList",
            "idShort": "List",
            "valueTypeListElement": "xs:long",
            "value": [
                {"modelType": "Property", "valueType": "xs:long"},
                {"modelType": "Property", "valueType": "xs:long"},
            ],
        }

        response = format_client.patch(f"{ELEMENTS_PATH}/List", data=json.dumps(body))

        self.assert_204(response)
        stored_list = element_of(self.stored_submodel(), "List", model.SubmodelElementList)
        self.assertIs(model.datatypes.Long, stored_list.value_type_list_element)
        self.assertEqual([model.datatypes.Long] * 2, [item.value_type for item in stored_list.value])
        self.assertEqual([1, 2], [item.value for item in stored_list.value])
        self.assertTrue(all(item.parent is stored_list for item in stored_list.value))

    @with_json_client
    def test_submodel_element_patch_list_items_change_shared_semantic_id_together(self, format_client: FormatClient):
        def semantic_id(value: str) -> dict:
            return {"type": "ExternalReference", "keys": [{"type": "GlobalReference", "value": value}]}

        # Built anew, as setting the semanticId of a list item moves it to the end of the list
        old_semantic_id = model.ExternalReference(
            (model.Key(model.KeyTypes.GLOBAL_REFERENCE, "https://example.org/semantics/A"),)
        )
        submodel = self.create_submodel()
        submodel.submodel_element.remove(element_of(submodel, "List", model.SubmodelElementList))
        submodel.submodel_element.add(
            model.SubmodelElementList(
                "List",
                model.Property,
                value=(
                    model.Property(None, model.datatypes.Int, 1, semantic_id=old_semantic_id),
                    model.Property(None, model.datatypes.Int, 2, semantic_id=old_semantic_id),
                ),
                value_type_list_element=model.datatypes.Int,
            )
        )
        self.object_store.discard(self.stored_submodel())
        self.object_store.add(submodel)
        body = {
            "modelType": "SubmodelElementList",
            "idShort": "List",
            "value": [
                {"modelType": "Property", "semanticId": semantic_id("https://example.org/semantics/B")},
                {"modelType": "Property", "semanticId": semantic_id("https://example.org/semantics/B")},
            ],
        }

        response = format_client.patch(f"{ELEMENTS_PATH}/List", data=json.dumps(body))

        self.assert_204(response)
        stored_list = element_of(self.stored_submodel(), "List", model.SubmodelElementList)
        new_semantic_id = model.ExternalReference(
            (model.Key(model.KeyTypes.GLOBAL_REFERENCE, "https://example.org/semantics/B"),)
        )
        self.assertEqual([new_semantic_id] * 2, [item.semantic_id for item in stored_list.value])
        self.assertEqual([1, 2], [item.value for item in stored_list.value])

    @with_json_client
    def test_submodel_element_patch_entity_and_statement_together(self, format_client: FormatClient):
        body = {
            "modelType": "Entity",
            "idShort": "Entity",
            "category": "PARAMETER",
            "statements": [
                {"modelType": "Property", "idShort": "Statement", "valueType": "xs:string", "value": "patched"},
            ],
        }

        response = format_client.patch(f"{ELEMENTS_PATH}/Entity", data=json.dumps(body))

        self.assert_204(response)
        stored = self.stored_submodel()
        entity = element_of(stored, "Entity", model.Entity)
        statement = element_of(stored, ["Entity", "Statement"], model.Property)
        self.assertEqual("PARAMETER", entity.category)
        self.assertIs(model.EntityType.CO_MANAGED_ENTITY, entity.entity_type)
        self.assertEqual("patched", statement.value)
        self.assertIs(stored, entity.parent)
        self.assertIs(entity, statement.parent)

    @with_json_client
    def test_submodel_element_patch_annotated_relationship_element_and_annotation_together(
        self, format_client: FormatClient
    ):
        body = {
            "modelType": "AnnotatedRelationshipElement",
            "idShort": "Relationship",
            "category": "PARAMETER",
            "annotations": [
                {"modelType": "Property", "idShort": "Annotation", "valueType": "xs:string", "value": "patched"},
            ],
        }

        response = format_client.patch(f"{ELEMENTS_PATH}/Relationship", data=json.dumps(body))

        self.assert_204(response)
        stored = self.stored_submodel()
        relationship = element_of(stored, "Relationship", model.AnnotatedRelationshipElement)
        annotation = element_of(stored, ["Relationship", "Annotation"], model.Property)
        self.assertEqual("PARAMETER", relationship.category)
        self.assertEqual("patched", annotation.value)
        self.assertIs(stored, relationship.parent)
        self.assertIs(relationship, annotation.parent)

    @with_json_client
    def test_submodel_element_patch_list_with_fewer_items_patches_by_index(self, format_client: FormatClient):
        body = {
            "modelType": "SubmodelElementList",
            "idShort": "List",
            "typeValueListElement": "Property",
            "valueTypeListElement": "xs:int",
            "value": [{"modelType": "Property", "valueType": "xs:int", "value": "10"}],
        }

        response = format_client.patch(f"{ELEMENTS_PATH}/List", data=json.dumps(body))

        self.assert_204(response)
        stored_list = element_of(self.stored_submodel(), "List", model.SubmodelElementList)
        self.assertEqual([10, 2], [item.value for item in stored_list.value])

    @with_json_client
    def test_submodel_element_patch_empty_list_value_changes_nothing(self, format_client: FormatClient):
        body = {
            "modelType": "SubmodelElementList",
            "idShort": "List",
            "typeValueListElement": "Property",
            "valueTypeListElement": "xs:int",
            "value": [],
        }

        response = format_client.patch(f"{ELEMENTS_PATH}/List", data=json.dumps(body))

        self.assert_204(response)
        stored_list = element_of(self.stored_submodel(), "List", model.SubmodelElementList)
        self.assertEqual([1, 2], [item.value for item in stored_list.value])

    @with_json_client
    def test_submodel_element_patch_capability(self, format_client: FormatClient):
        body = {"modelType": "Capability", "idShort": "Capability", "category": "PARAMETER"}

        response = format_client.patch(f"{ELEMENTS_PATH}/Capability", data=json.dumps(body))

        self.assert_204(response)
        self.assertEqual("PARAMETER", element_of(self.stored_submodel(), "Capability", model.Capability).category)

    @with_json_client
    def test_submodel_element_patch_operation(self, format_client: FormatClient):
        body = {"modelType": "Operation", "idShort": "Operation", "category": "PARAMETER"}

        response = format_client.patch(f"{ELEMENTS_PATH}/Operation", data=json.dumps(body))

        self.assert_204(response)
        self.assertEqual("PARAMETER", element_of(self.stored_submodel(), "Operation", model.Operation).category)

    # ------------------------------------------------------------------ null

    @with_json_client
    def test_submodel_element_patch_null_clears_optional_attributes(self, format_client: FormatClient):
        body = {
            "modelType": "Property",
            "idShort": "Temperature",
            "valueType": "xs:int",
            "value": None,
            "description": None,
        }

        response = format_client.patch(f"{ELEMENTS_PATH}/Temperature", data=json.dumps(body))

        self.assert_204(response)
        temperature = element_of(self.stored_submodel(), "Temperature", model.Property)
        self.assertIsNone(temperature.value)
        self.assertIsNone(temperature.description)

    @with_json_client
    def test_submodel_element_patch_null_on_mandatory_attribute_returns_400(self, format_client: FormatClient):
        body = {"modelType": "Property", "idShort": "Temperature", "valueType": None, "value": "25"}

        response = format_client.patch(f"{ELEMENTS_PATH}/Temperature", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_patch_null_collection_value_returns_400(self, format_client: FormatClient):
        body = {"modelType": "SubmodelElementCollection", "idShort": "Collection", "value": None}

        response = format_client.patch(f"{ELEMENTS_PATH}/Collection", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    # ------------------------------------------------------------------ targets and elements that do not exist

    @with_json_client
    def test_submodel_element_patch_unknown_path_returns_404(self, format_client: FormatClient):
        body = {"modelType": "Property", "idShort": "Unknown", "valueType": "xs:int", "value": "25"}

        response = format_client.patch(f"{ELEMENTS_PATH}/Unknown", data=json.dumps(body))

        self.assert_error(response, 404)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_patch_unknown_nested_path_returns_404(self, format_client: FormatClient):
        body = {"modelType": "Property", "idShort": "Unknown", "valueType": "xs:string", "value": "new"}

        response = format_client.patch(f"{ELEMENTS_PATH}/Collection.Unknown", data=json.dumps(body))

        self.assert_error(response, 404)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_patch_list_index_out_of_range_returns_404(self, format_client: FormatClient):
        body = {"modelType": "Property", "valueType": "xs:int", "value": "3"}

        response = format_client.patch(f"{ELEMENTS_PATH}/List%5B2%5D", data=json.dumps(body))

        self.assert_error(response, 404)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_patch_unknown_child_returns_400_without_changes(self, format_client: FormatClient):
        body = {
            "modelType": "SubmodelElementCollection",
            "idShort": "Collection",
            "value": [
                {"modelType": "Property", "idShort": "Nested", "valueType": "xs:string", "value": "patched"},
                {"modelType": "Property", "idShort": "Unknown", "valueType": "xs:string", "value": "new"},
            ],
        }

        response = format_client.patch(f"{ELEMENTS_PATH}/Collection", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_patch_list_with_more_items_returns_400(self, format_client: FormatClient):
        body = {
            "modelType": "SubmodelElementList",
            "idShort": "List",
            "typeValueListElement": "Property",
            "valueTypeListElement": "xs:int",
            "value": [
                {"modelType": "Property", "valueType": "xs:int", "value": "10"},
                {"modelType": "Property", "valueType": "xs:int", "value": "20"},
                {"modelType": "Property", "valueType": "xs:int", "value": "30"},
            ],
        }

        response = format_client.patch(f"{ELEMENTS_PATH}/List", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_patch_other_model_type_returns_400(self, format_client: FormatClient):
        body = {"modelType": "Range", "idShort": "Temperature", "valueType": "xs:int", "min": "0", "max": "50"}

        response = format_client.patch(f"{ELEMENTS_PATH}/Temperature", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    # ------------------------------------------------------------------ invalid bodies

    @with_json_client
    def test_submodel_element_patch_id_short_mismatch_returns_400(self, format_client: FormatClient):
        body = {"modelType": "Property", "idShort": "Renamed", "valueType": "xs:int", "value": "25"}

        response = format_client.patch(f"{ELEMENTS_PATH}/Temperature", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_patch_without_mandatory_attribute_keeps_it(self, format_client: FormatClient):
        body = {"modelType": "Property", "idShort": "Temperature", "value": "25"}

        response = format_client.patch(f"{ELEMENTS_PATH}/Temperature", data=json.dumps(body))

        self.assert_204(response)
        temperature = element_of(self.stored_submodel(), "Temperature", model.Property)
        self.assertIs(model.datatypes.Int, temperature.value_type)
        self.assertEqual(25, temperature.value)

    @with_json_client
    def test_submodel_element_patch_value_not_matching_value_type_returns_400(self, format_client: FormatClient):
        body = {"modelType": "Property", "idShort": "Temperature", "valueType": "xs:int", "value": "warm"}

        response = format_client.patch(f"{ELEMENTS_PATH}/Temperature", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_patch_list_item_value_type_not_matching_list_returns_400(
        self, format_client: FormatClient
    ):
        body = {"modelType": "Property", "valueType": "xs:long"}

        response = format_client.patch(f"{ELEMENTS_PATH}/List%5B1%5D", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_patch_valid_collection_with_invalid_child_returns_400_without_changes(
        self, format_client: FormatClient
    ):
        body = {
            "modelType": "SubmodelElementCollection",
            "idShort": "Collection",
            "category": "PARAMETER",
            "value": [{"modelType": "Property", "idShort": "Nested", "valueType": None}],
        }

        response = format_client.patch(f"{ELEMENTS_PATH}/Collection", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_patch_list_and_item_not_matching_its_value_type_returns_400(
        self, format_client: FormatClient
    ):
        body = {
            "modelType": "SubmodelElementList",
            "idShort": "List",
            "category": "PARAMETER",
            "value": [{"modelType": "Property", "valueType": "xs:long"}],
        }

        response = format_client.patch(f"{ELEMENTS_PATH}/List", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_patch_list_value_type_not_matching_items_returns_400(self, format_client: FormatClient):
        body = {"modelType": "SubmodelElementList", "idShort": "List", "valueTypeListElement": "xs:long"}

        response = format_client.patch(f"{ELEMENTS_PATH}/List", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_patch_list_items_with_different_semantic_ids_returns_400(
        self, format_client: FormatClient
    ):
        def semantic_id(value: str) -> dict:
            return {"type": "ExternalReference", "keys": [{"type": "GlobalReference", "value": value}]}

        body = {
            "modelType": "SubmodelElementList",
            "idShort": "List",
            "value": [
                {"modelType": "Property", "semanticId": semantic_id("https://example.org/semantics/A")},
                {"modelType": "Property", "semanticId": semantic_id("https://example.org/semantics/B")},
            ],
        }

        response = format_client.patch(f"{ELEMENTS_PATH}/List", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_patch_id_short_on_list_item_returns_400(self, format_client: FormatClient):
        body = {"modelType": "Property", "idShort": "Item", "valueType": "xs:int", "value": "20"}

        response = format_client.patch(f"{ELEMENTS_PATH}/List%5B1%5D", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_patch_malformed_body_returns_400(self, format_client: FormatClient):
        response = format_client.patch(f"{ELEMENTS_PATH}/Temperature", data="{not json")

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_xml_client
    def test_submodel_element_patch_xml_body_returns_415(self, format_client: FormatClient):
        patched = model.Property("Temperature", model.datatypes.Int, 25)

        response = format_client.patch(f"{ELEMENTS_PATH}/Temperature", obj=patched)

        self.assert_error(response, 415)
        self.assert_store_unchanged(self.create_submodel())

    # ------------------------------------------------------------------ query parameters

    @with_json_client
    def test_submodel_element_patch_level_deep_accepted(self, format_client: FormatClient):
        body = {"modelType": "Property", "idShort": "Temperature", "valueType": "xs:int", "value": "25"}

        response = format_client.patch(f"{ELEMENTS_PATH}/Temperature?level=deep", data=json.dumps(body))

        self.assert_204(response)
        self.assertEqual(25, element_of(self.stored_submodel(), "Temperature", model.Property).value)

    @with_json_client
    def test_submodel_element_patch_level_core_returns_400(self, format_client: FormatClient):
        body = {"modelType": "Property", "idShort": "Temperature", "valueType": "xs:int", "value": "25"}

        response = format_client.patch(f"{ELEMENTS_PATH}/Temperature?level=core", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_patch_extent_with_blob_value_returns_400(self, format_client: FormatClient):
        body = {"modelType": "Blob", "idShort": "Blob", "contentType": "application/octet-stream", "value": "bmV3"}

        response = format_client.patch(f"{ELEMENTS_PATH}/Blob?extent=WithBLOBValue", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    # ------------------------------------------------------------------ content modifiers without a PATCH route

    @with_json_client
    def test_submodel_element_patch_reference_suffix_not_allowed(self, format_client: FormatClient):
        body = {"modelType": "Property", "idShort": "Temperature", "valueType": "xs:int", "value": "25"}

        response = format_client.patch(f"{ELEMENTS_PATH}/Temperature/$reference", data=json.dumps(body))

        self.assert_error(response, 405)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_patch_path_suffix_not_allowed(self, format_client: FormatClient):
        body = {"modelType": "Property", "idShort": "Temperature", "valueType": "xs:int", "value": "25"}

        response = format_client.patch(f"{ELEMENTS_PATH}/Temperature/$path", data=json.dumps(body))

        self.assert_error(response, 405)
        self.assert_store_unchanged(self.create_submodel())


@inject_format_clients
class SubmodelElementMetadataPatchEndpointTest(SubmodelElementPatchTestBase):
    """
    Endpoint tests for ``PATCH /submodels/<id>/submodel-elements/<idShortPath>/$metadata``.

    The body is the Metadata serialization of the element (Part 1, "Format Metadata"): the element without the
    attributes that hold its value or children, e.g. ``value`` of a Property or a collection, ``min``/``max`` of a
    Range. Values remain unchanged. A body containing such an attribute yields ``400``. Capability and Operation are
    answered with ``400`` like the corresponding GET.
    """

    # ------------------------------------------------------------------ success

    @with_json_client
    def test_submodel_element_metadata_patch_success(self, format_client: FormatClient):
        body = {"modelType": "Property", "idShort": "Temperature", "valueType": "xs:int", "category": "PARAMETER"}

        response = format_client.patch(f"{ELEMENTS_PATH}/Temperature/$metadata", data=json.dumps(body))

        self.assert_204(response)
        temperature = element_of(self.stored_submodel(), "Temperature", model.Property)
        self.assertEqual("PARAMETER", temperature.category)
        self.assertEqual(20, temperature.value)

    @with_json_client
    def test_submodel_element_metadata_patch_changes_only_present_attributes(self, format_client: FormatClient):
        body = {"modelType": "Property", "idShort": "Temperature", "valueType": "xs:int", "category": "PARAMETER"}

        response = format_client.patch(f"{ELEMENTS_PATH}/Temperature/$metadata", data=json.dumps(body))

        self.assert_204(response)
        temperature = element_of(self.stored_submodel(), "Temperature", model.Property)
        self.assertEqual(model.MultiLanguageTextType({"en": "Temperature"}), temperature.description)

    @with_json_client
    def test_submodel_element_metadata_patch_collection_keeps_children(self, format_client: FormatClient):
        body = {"modelType": "SubmodelElementCollection", "idShort": "Collection", "category": "PARAMETER"}

        response = format_client.patch(f"{ELEMENTS_PATH}/Collection/$metadata", data=json.dumps(body))

        self.assert_204(response)
        stored_collection = element_of(self.stored_submodel(), "Collection", model.SubmodelElementCollection)
        self.assertEqual("PARAMETER", stored_collection.category)
        self.assertEqual("nested", element_of(stored_collection, "Nested", model.Property).value)

    @with_json_client
    def test_submodel_element_metadata_patch_list_item(self, format_client: FormatClient):
        body = {"modelType": "Property", "valueType": "xs:int", "category": "PARAMETER"}

        response = format_client.patch(f"{ELEMENTS_PATH}/List%5B0%5D/$metadata", data=json.dumps(body))

        self.assert_204(response)
        first_item = element_of(self.stored_submodel(), "List", model.SubmodelElementList).value[0]
        self.assertEqual("PARAMETER", first_item.category)
        self.assertEqual(1, first_item.value)

    # ------------------------------------------------------------------ null

    @with_json_client
    def test_submodel_element_metadata_patch_null_clears_optional_attribute(self, format_client: FormatClient):
        body = {"modelType": "Property", "idShort": "Temperature", "valueType": "xs:int", "description": None}

        response = format_client.patch(f"{ELEMENTS_PATH}/Temperature/$metadata", data=json.dumps(body))

        self.assert_204(response)
        temperature = element_of(self.stored_submodel(), "Temperature", model.Property)
        self.assertIsNone(temperature.description)
        self.assertEqual(20, temperature.value)

    @with_json_client
    def test_submodel_element_metadata_patch_null_on_mandatory_attribute_returns_400(self, format_client: FormatClient):
        body = {"modelType": "Property", "idShort": "Temperature", "valueType": None, "category": "PARAMETER"}

        response = format_client.patch(f"{ELEMENTS_PATH}/Temperature/$metadata", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    # ------------------------------------------------------------------ attributes outside the Metadata format

    @with_json_client
    def test_submodel_element_metadata_patch_property_value_returns_400(self, format_client: FormatClient):
        body = {
            "modelType": "Property",
            "idShort": "Temperature",
            "valueType": "xs:int",
            "category": "PARAMETER",
            "value": "25",
        }

        response = format_client.patch(f"{ELEMENTS_PATH}/Temperature/$metadata", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_metadata_patch_collection_value_returns_400(self, format_client: FormatClient):
        body = {
            "modelType": "SubmodelElementCollection",
            "idShort": "Collection",
            "category": "PARAMETER",
            "value": [
                {"modelType": "Property", "idShort": "Nested", "valueType": "xs:string", "value": "patched"},
            ],
        }

        response = format_client.patch(f"{ELEMENTS_PATH}/Collection/$metadata", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    # ------------------------------------------------------------------ elements without a Metadata representation

    @with_json_client
    def test_submodel_element_metadata_patch_capability_returns_400(self, format_client: FormatClient):
        body = {"modelType": "Capability", "idShort": "Capability", "category": "PARAMETER"}

        response = format_client.patch(f"{ELEMENTS_PATH}/Capability/$metadata", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_metadata_patch_operation_returns_400(self, format_client: FormatClient):
        body = {"modelType": "Operation", "idShort": "Operation", "category": "PARAMETER"}

        response = format_client.patch(f"{ELEMENTS_PATH}/Operation/$metadata", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    # ------------------------------------------------------------------ targets that do not exist

    @with_json_client
    def test_submodel_element_metadata_patch_unknown_path_returns_404(self, format_client: FormatClient):
        body = {"modelType": "Property", "idShort": "Unknown", "valueType": "xs:int", "category": "PARAMETER"}

        response = format_client.patch(f"{ELEMENTS_PATH}/Unknown/$metadata", data=json.dumps(body))

        self.assert_error(response, 404)
        self.assert_store_unchanged(self.create_submodel())

    # ------------------------------------------------------------------ invalid bodies

    @with_json_client
    def test_submodel_element_metadata_patch_id_short_mismatch_returns_400(self, format_client: FormatClient):
        body = {"modelType": "Property", "idShort": "Renamed", "valueType": "xs:int", "category": "PARAMETER"}

        response = format_client.patch(f"{ELEMENTS_PATH}/Temperature/$metadata", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_metadata_patch_other_model_type_returns_400(self, format_client: FormatClient):
        body = {"modelType": "Range", "idShort": "Temperature", "valueType": "xs:int", "category": "PARAMETER"}

        response = format_client.patch(f"{ELEMENTS_PATH}/Temperature/$metadata", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_metadata_patch_without_mandatory_attribute_keeps_it(self, format_client: FormatClient):
        body = {"modelType": "Property", "idShort": "Temperature", "category": "PARAMETER"}

        response = format_client.patch(f"{ELEMENTS_PATH}/Temperature/$metadata", data=json.dumps(body))

        self.assert_204(response)
        temperature = element_of(self.stored_submodel(), "Temperature", model.Property)
        self.assertIs(model.datatypes.Int, temperature.value_type)
        self.assertEqual("PARAMETER", temperature.category)

    @with_json_client
    def test_submodel_element_metadata_patch_malformed_body_returns_400(self, format_client: FormatClient):
        response = format_client.patch(f"{ELEMENTS_PATH}/Temperature/$metadata", data="{not json")

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_xml_client
    def test_submodel_element_metadata_patch_xml_body_returns_415(self, format_client: FormatClient):
        patched = model.Property("Temperature", model.datatypes.Int, category="PARAMETER")

        response = format_client.patch(f"{ELEMENTS_PATH}/Temperature/$metadata", obj=patched)

        self.assert_error(response, 415)
        self.assert_store_unchanged(self.create_submodel())

    # ------------------------------------------------------------------ query parameters

    @with_json_client
    def test_submodel_element_metadata_patch_level_deep_returns_400(self, format_client: FormatClient):
        body = {"modelType": "Property", "idShort": "Temperature", "valueType": "xs:int", "category": "PARAMETER"}

        response = format_client.patch(f"{ELEMENTS_PATH}/Temperature/$metadata?level=deep", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_metadata_patch_level_core_returns_400(self, format_client: FormatClient):
        body = {"modelType": "Property", "idShort": "Temperature", "valueType": "xs:int", "category": "PARAMETER"}

        response = format_client.patch(f"{ELEMENTS_PATH}/Temperature/$metadata?level=core", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_metadata_patch_extent_with_blob_value_returns_400(self, format_client: FormatClient):
        body = {"modelType": "Blob", "idShort": "Blob", "category": "PARAMETER"}

        response = format_client.patch(f"{ELEMENTS_PATH}/Blob/$metadata?extent=WithBLOBValue", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())


@inject_format_clients
class SubmodelElementValuePatchEndpointTest(SubmodelElementPatchTestBase):
    """
    Endpoint tests for ``PATCH /submodels/<id>/submodel-elements/<idShortPath>/$value``.

    The body is the ValueOnly serialization of the target element without its idShort: a bare JSON value for a
    Property, an object for a collection, Range or Blob, an array for a list. It carries no type information, so the
    server interprets it against the existing element. Capability, Operation and lists of them have no ValueOnly
    representation and yield ``400``.
    """

    # ------------------------------------------------------------------ success

    @with_json_client
    def test_submodel_element_value_patch_success(self, format_client: FormatClient):
        body = 25

        response = format_client.patch(f"{ELEMENTS_PATH}/Temperature/$value", data=json.dumps(body))

        self.assert_204(response)
        temperature = element_of(self.stored_submodel(), "Temperature", model.Property)
        self.assertEqual(25, temperature.value)
        self.assertEqual(model.MultiLanguageTextType({"en": "Temperature"}), temperature.description)

    @with_json_client
    def test_submodel_element_value_patch_nested_property(self, format_client: FormatClient):
        body = "patched"

        response = format_client.patch(f"{ELEMENTS_PATH}/Collection.Nested/$value", data=json.dumps(body))

        self.assert_204(response)
        self.assertEqual("patched", element_of(self.stored_submodel(), ["Collection", "Nested"], model.Property).value)

    @with_json_client
    def test_submodel_element_value_patch_list_item(self, format_client: FormatClient):
        body = 20

        response = format_client.patch(f"{ELEMENTS_PATH}/List%5B1%5D/$value", data=json.dumps(body))

        self.assert_204(response)
        stored_list = element_of(self.stored_submodel(), "List", model.SubmodelElementList)
        self.assertEqual([1, 20], [item.value for item in stored_list.value])

    @with_json_client
    def test_submodel_element_value_patch_collection(self, format_client: FormatClient):
        body = {"Nested": "patched"}

        response = format_client.patch(f"{ELEMENTS_PATH}/Collection/$value", data=json.dumps(body))

        self.assert_204(response)
        self.assertEqual("patched", element_of(self.stored_submodel(), ["Collection", "Nested"], model.Property).value)

    @with_json_client
    def test_submodel_element_value_patch_empty_collection_changes_nothing(self, format_client: FormatClient):
        body: dict = {}

        response = format_client.patch(f"{ELEMENTS_PATH}/Collection/$value", data=json.dumps(body))

        self.assert_204(response)
        self.assertEqual("nested", element_of(self.stored_submodel(), ["Collection", "Nested"], model.Property).value)

    @with_json_client
    def test_submodel_element_value_patch_list_with_fewer_items_patches_by_index(self, format_client: FormatClient):
        body = [10]

        response = format_client.patch(f"{ELEMENTS_PATH}/List/$value", data=json.dumps(body))

        self.assert_204(response)
        stored_list = element_of(self.stored_submodel(), "List", model.SubmodelElementList)
        self.assertEqual([10, 2], [item.value for item in stored_list.value])

    @with_json_client
    def test_submodel_element_value_patch_empty_list_changes_nothing(self, format_client: FormatClient):
        body: list = []

        response = format_client.patch(f"{ELEMENTS_PATH}/List/$value", data=json.dumps(body))

        self.assert_204(response)
        stored_list = element_of(self.stored_submodel(), "List", model.SubmodelElementList)
        self.assertEqual([1, 2], [item.value for item in stored_list.value])

    @with_json_client
    def test_submodel_element_value_patch_blob(self, format_client: FormatClient):
        body = {"contentType": "text/plain", "value": "bmV3"}

        response = format_client.patch(f"{ELEMENTS_PATH}/Blob/$value", data=json.dumps(body))

        self.assert_204(response)
        blob = element_of(self.stored_submodel(), "Blob", model.Blob)
        self.assertEqual("text/plain", blob.content_type)
        self.assertEqual(b"new", blob.value)

    @with_json_client
    def test_submodel_element_value_patch_decimal_keeps_precision(self, format_client: FormatClient):
        self.stored_submodel().submodel_element.add(
            model.Property("Decimal", model.datatypes.Decimal, decimal.Decimal("1"))
        )
        body = "0.1000000000000000000001"

        response = format_client.patch(f"{ELEMENTS_PATH}/Decimal/$value", data=body)

        self.assert_204(response)
        self.assertEqual(
            decimal.Decimal("0.1000000000000000000001"),
            element_of(self.stored_submodel(), "Decimal", model.Property).value,
        )

    @with_json_client
    def test_submodel_element_value_patch_decimal_range_keeps_precision(self, format_client: FormatClient):
        self.stored_submodel().submodel_element.add(
            model.Range("DecimalRange", model.datatypes.Decimal, min=decimal.Decimal("0"), max=decimal.Decimal("1"))
        )
        body = '{"min": 0.1000000000000000000001}'

        response = format_client.patch(f"{ELEMENTS_PATH}/DecimalRange/$value", data=body)

        self.assert_204(response)
        decimal_range = element_of(self.stored_submodel(), "DecimalRange", model.Range)
        self.assertEqual(decimal.Decimal("0.1000000000000000000001"), decimal_range.min)
        self.assertEqual(decimal.Decimal("1"), decimal_range.max)

    @with_json_client
    def test_submodel_element_value_patch_range_keeps_absent_bound(self, format_client: FormatClient):
        body = {"max": 15}

        response = format_client.patch(f"{ELEMENTS_PATH}/Range/$value", data=json.dumps(body))

        self.assert_204(response)
        stored_range = element_of(self.stored_submodel(), "Range", model.Range)
        self.assertEqual(0, stored_range.min)
        self.assertEqual(15, stored_range.max)

    @with_json_client
    def test_submodel_element_value_patch_entity_and_statement_together(self, format_client: FormatClient):
        body = {
            "entityType": "SelfManagedEntity",
            "globalAssetId": "https://example.org/Asset",
            "statements": {"Statement": "patched"},
        }

        response = format_client.patch(f"{ELEMENTS_PATH}/Entity/$value", data=json.dumps(body))

        self.assert_204(response)
        stored = self.stored_submodel()
        entity = element_of(stored, "Entity", model.Entity)
        statement = element_of(stored, ["Entity", "Statement"], model.Property)
        self.assertIs(model.EntityType.SELF_MANAGED_ENTITY, entity.entity_type)
        self.assertEqual("https://example.org/Asset", entity.global_asset_id)
        self.assertEqual("patched", statement.value)
        self.assertIs(stored, entity.parent)
        self.assertIs(entity, statement.parent)

    @with_json_client
    def test_submodel_element_value_patch_annotated_relationship_element_and_annotation_together(
        self, format_client: FormatClient
    ):
        body = {
            "first": {
                "type": "ModelReference",
                "keys": [
                    {"type": "Submodel", "value": SUBMODEL_ID},
                    {"type": "SubmodelElementCollection", "value": "Collection"},
                ],
            },
            "annotations": {"Annotation": "patched"},
        }

        response = format_client.patch(f"{ELEMENTS_PATH}/Relationship/$value", data=json.dumps(body))

        self.assert_204(response)
        stored = self.stored_submodel()
        relationship = element_of(stored, "Relationship", model.AnnotatedRelationshipElement)
        annotation = element_of(stored, ["Relationship", "Annotation"], model.Property)
        expected_first = model.ModelReference(
            (
                model.Key(model.KeyTypes.SUBMODEL, SUBMODEL_ID),
                model.Key(model.KeyTypes.SUBMODEL_ELEMENT_COLLECTION, "Collection"),
            ),
            model.SubmodelElementCollection,
        )
        self.assertEqual(expected_first, relationship.first)
        self.assertEqual("patched", annotation.value)
        self.assertIs(stored, relationship.parent)
        self.assertIs(relationship, annotation.parent)

    @with_json_client
    def test_submodel_element_value_patch_multi_language_property(self, format_client: FormatClient):
        body = [{"de": "Hallo"}, {"en": "Hi"}]

        response = format_client.patch(f"{ELEMENTS_PATH}/MultiLanguage/$value", data=json.dumps(body))

        self.assert_204(response)
        self.assertEqual(
            model.MultiLanguageTextType({"de": "Hallo", "en": "Hi"}),
            element_of(self.stored_submodel(), "MultiLanguage", model.MultiLanguageProperty).value,
        )

    @with_json_client
    def test_submodel_element_value_patch_reference_element(self, format_client: FormatClient):
        body = {"type": "ExternalReference", "keys": [{"type": "GlobalReference", "value": "https://example.org/New"}]}

        response = format_client.patch(f"{ELEMENTS_PATH}/Reference/$value", data=json.dumps(body))

        self.assert_204(response)
        self.assertEqual(
            model.ExternalReference((model.Key(model.KeyTypes.GLOBAL_REFERENCE, "https://example.org/New"),)),
            element_of(self.stored_submodel(), "Reference", model.ReferenceElement).value,
        )

    # ------------------------------------------------------------------ null

    @with_json_client
    def test_submodel_element_value_patch_null_clears_property_value(self, format_client: FormatClient):
        response = format_client.patch(f"{ELEMENTS_PATH}/Temperature/$value", data="null")

        self.assert_204(response)
        self.assertIsNone(element_of(self.stored_submodel(), "Temperature", model.Property).value)

    @with_json_client
    def test_submodel_element_value_patch_null_collection_returns_400(self, format_client: FormatClient):
        response = format_client.patch(f"{ELEMENTS_PATH}/Collection/$value", data="null")

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_value_patch_null_list_returns_400(self, format_client: FormatClient):
        response = format_client.patch(f"{ELEMENTS_PATH}/List/$value", data="null")

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_value_patch_null_clears_range_bound(self, format_client: FormatClient):
        body = {"min": None}

        response = format_client.patch(f"{ELEMENTS_PATH}/Range/$value", data=json.dumps(body))

        self.assert_204(response)
        stored_range = element_of(self.stored_submodel(), "Range", model.Range)
        self.assertIsNone(stored_range.min)
        self.assertEqual(10, stored_range.max)

    @with_json_client
    def test_submodel_element_value_patch_null_clears_reference_element_value(self, format_client: FormatClient):
        response = format_client.patch(f"{ELEMENTS_PATH}/Reference/$value", data="null")

        self.assert_204(response)
        self.assertIsNone(element_of(self.stored_submodel(), "Reference", model.ReferenceElement).value)

    @with_json_client
    def test_submodel_element_value_patch_null_observed_returns_400(self, format_client: FormatClient):
        body = {"observed": None}

        response = format_client.patch(f"{ELEMENTS_PATH}/Event/$value", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_value_patch_null_range_returns_400(self, format_client: FormatClient):
        response = format_client.patch(f"{ELEMENTS_PATH}/Range/$value", data="null")

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_value_patch_null_statements_returns_400(self, format_client: FormatClient):
        body = {"statements": None}

        response = format_client.patch(f"{ELEMENTS_PATH}/Entity/$value", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    # ------------------------------------------------------------------ keys and items that do not exist

    @with_json_client
    def test_submodel_element_value_patch_unknown_key_returns_400_without_changes(self, format_client: FormatClient):
        body = {"Nested": "patched", "Unknown": "new"}

        response = format_client.patch(f"{ELEMENTS_PATH}/Collection/$value", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_value_patch_list_with_more_items_returns_400(self, format_client: FormatClient):
        body = [10, 20, 30]

        response = format_client.patch(f"{ELEMENTS_PATH}/List/$value", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_value_patch_unknown_path_returns_404(self, format_client: FormatClient):
        body = 25

        response = format_client.patch(f"{ELEMENTS_PATH}/Unknown/$value", data=json.dumps(body))

        self.assert_error(response, 404)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_value_patch_list_index_out_of_range_returns_404(self, format_client: FormatClient):
        body = 3

        response = format_client.patch(f"{ELEMENTS_PATH}/List%5B2%5D/$value", data=json.dumps(body))

        self.assert_error(response, 404)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_value_patch_unknown_nested_path_returns_404(self, format_client: FormatClient):
        body = "new"

        response = format_client.patch(f"{ELEMENTS_PATH}/Collection.Unknown/$value", data=json.dumps(body))

        self.assert_error(response, 404)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_value_patch_unknown_statement_returns_400_without_changes(
        self, format_client: FormatClient
    ):
        body = {"statements": {"Statement": "patched", "Unknown": "new"}}

        response = format_client.patch(f"{ELEMENTS_PATH}/Entity/$value", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_value_patch_range_unknown_key_returns_400(self, format_client: FormatClient):
        body = {"min": 0, "valueType": "xs:long"}

        response = format_client.patch(f"{ELEMENTS_PATH}/Range/$value", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    # ------------------------------------------------------------------ elements without a ValueOnly representation

    @with_json_client
    def test_submodel_element_value_patch_capability_returns_400(self, format_client: FormatClient):
        body: dict = {}

        response = format_client.patch(f"{ELEMENTS_PATH}/Capability/$value", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_value_patch_operation_returns_400(self, format_client: FormatClient):
        body: dict = {}

        response = format_client.patch(f"{ELEMENTS_PATH}/Operation/$value", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_value_patch_list_of_operations_returns_400(self, format_client: FormatClient):
        body: list = [{}]

        response = format_client.patch(f"{ELEMENTS_PATH}/OperationList/$value", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    # ------------------------------------------------------------------ values not matching the existing element

    @with_json_client
    def test_submodel_element_value_patch_value_not_matching_value_type_returns_400(self, format_client: FormatClient):
        body = "warm"

        response = format_client.patch(f"{ELEMENTS_PATH}/Temperature/$value", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_value_patch_range_bound_not_matching_value_type_returns_400(
        self, format_client: FormatClient
    ):
        body = {"min": "low", "max": 15}

        response = format_client.patch(f"{ELEMENTS_PATH}/Range/$value", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_value_patch_object_for_property_returns_400(self, format_client: FormatClient):
        body = {"value": 25}

        response = format_client.patch(f"{ELEMENTS_PATH}/Temperature/$value", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_value_patch_scalar_for_collection_returns_400(self, format_client: FormatClient):
        body = "nested"

        response = format_client.patch(f"{ELEMENTS_PATH}/Collection/$value", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_value_patch_object_for_list_returns_400(self, format_client: FormatClient):
        body = {"0": 10}

        response = format_client.patch(f"{ELEMENTS_PATH}/List/$value", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_value_patch_number_as_string_returns_400(self, format_client: FormatClient):
        body = "25"

        response = format_client.patch(f"{ELEMENTS_PATH}/Temperature/$value", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_value_patch_number_for_string_returns_400(self, format_client: FormatClient):
        body = 5

        response = format_client.patch(f"{ELEMENTS_PATH}/Collection.Nested/$value", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_value_patch_fraction_for_int_returns_400(self, format_client: FormatClient):
        body = "25.0"

        response = format_client.patch(f"{ELEMENTS_PATH}/Temperature/$value", data=body)

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_value_patch_list_with_invalid_item_returns_400_without_changes(
        self, format_client: FormatClient
    ):
        body = [10, "x"]

        response = format_client.patch(f"{ELEMENTS_PATH}/List/$value", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    # ------------------------------------------------------------------ invalid bodies

    @with_json_client
    def test_submodel_element_value_patch_malformed_body_returns_400(self, format_client: FormatClient):
        response = format_client.patch(f"{ELEMENTS_PATH}/Collection/$value", data="{not json")

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_xml_client
    def test_submodel_element_value_patch_xml_body_returns_415(self, format_client: FormatClient):
        patched = model.Property("Temperature", model.datatypes.Int, 25)

        response = format_client.patch(f"{ELEMENTS_PATH}/Temperature/$value", obj=patched)

        self.assert_error(response, 415)
        self.assert_store_unchanged(self.create_submodel())

    # ------------------------------------------------------------------ query parameters

    @with_json_client
    def test_submodel_element_value_patch_level_deep_accepted(self, format_client: FormatClient):
        body = 25

        response = format_client.patch(f"{ELEMENTS_PATH}/Temperature/$value?level=deep", data=json.dumps(body))

        self.assert_204(response)
        self.assertEqual(25, element_of(self.stored_submodel(), "Temperature", model.Property).value)

    @with_json_client
    def test_submodel_element_value_patch_level_core_returns_400(self, format_client: FormatClient):
        body = 25

        response = format_client.patch(f"{ELEMENTS_PATH}/Temperature/$value?level=core", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_element_value_patch_extent_with_blob_value_returns_400(self, format_client: FormatClient):
        body = {"contentType": "application/octet-stream", "value": "bmV3"}

        response = format_client.patch(f"{ELEMENTS_PATH}/Blob/$value?extent=WithBLOBValue", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())
