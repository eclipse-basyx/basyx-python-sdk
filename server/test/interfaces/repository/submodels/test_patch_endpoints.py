# Copyright (c) 2026 the Eclipse BaSyx Authors
#
# This program and the accompanying materials are made available under the terms of the MIT License, available in
# the LICENSE file of this project.
#
# SPDX-License-Identifier: MIT
"""
Endpoint tests for PatchSubmodelById: ``PATCH /submodels/<id>`` (Content=Normal), ``PATCH /submodels/<id>/$metadata``
and ``PATCH /submodels/<id>/$value``.

The specification (IDTA-01002 V3.1.1, Annex C "SerializationModifier Examples") defines PATCH as a tree-shaped update:
every element in the body must already exist on the server at the same position with the same ``modelType``, and if
one of them does not exist, nothing is changed. A SubmodelElementList may be patched with fewer items than on the
server (matched by index), but not with more. Success is ``204 No Content``.

Where the specification is silent, the tests pin down the following behavior:
    * PATCH never creates elements (creation goes through PUT). Unknown elements in the body yield ``400``.
    * An empty array (``submodelElements``, a list's ``value``) means "nothing to patch", in line with the
      specification allowing lists shorter than the existing ones.
    * ``404`` is only returned when the Submodel in the URL does not exist. Everything wrong in the body yields ``400``.
    * Only attributes present in the body are changed. Absent attributes and absent children stay unchanged.
    * ``null`` clears an optional attribute. ``null`` on a mandatory attribute or on a container yields ``400``.
    * The body may be partial: an absent attribute keeps its value, mandatory or not. Unknown keys are ignored. A
      body ``id`` differing from the URL yields ``400``.
    * A patched Submodel violating a metamodel constraint yields ``400`` and nothing is changed.
    * ``?level=deep`` is accepted, ``?level=core`` yields ``400``. On ``$metadata`` every ``?level`` yields ``400``.
    * ``?extent`` yields ``400`` with any value.
    * XML is not supported: an XML request body yields ``415 Unsupported Media Type``.

The rules specific to ``$metadata`` and ``$value`` are listed on their test classes.

Both routes share one implementation. How nested elements are merged (SubmodelElementCollections, Entities,
AnnotatedRelationshipElements, SubmodelElementLists and their constraints) is tested in depth in
``test_patch_submodel_elements_endpoints.py``. The tests here focus on the Submodel as the root of the PATCH.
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
SUBMODEL_PATH = f"/submodels/{base64url_encode(SUBMODEL_ID)}"
UNKNOWN_SUBMODEL_PATH = f"/submodels/{base64url_encode('https://example.org/unknown')}"
SEMANTIC_ID = model.ExternalReference(
    (model.Key(model.KeyTypes.GLOBAL_REFERENCE, "https://example.org/semantics/PatchSubmodel"),)
)


class SubmodelPatchTestBase(RepositoryEndpointTestBase):
    """
    Every test starts with the Submodel built by :meth:`create_submodel` in the store::

        PatchSubmodel (description "Original", semanticId)
        ├── Temperature   Property xs:int = 20
        ├── Collection    SubmodelElementCollection
        │   └── Nested    Property xs:string = "nested"
        ├── List          SubmodelElementList of Property xs:int = [1, 2]
        └── Blob          Blob application/octet-stream = b"data"
    """

    @staticmethod
    def create_submodel() -> model.Submodel:
        return model.Submodel(
            SUBMODEL_ID,
            id_short="PatchSubmodel",
            description=model.MultiLanguageTextType({"en": "Original"}),
            semantic_id=SEMANTIC_ID,
            submodel_element=(
                model.Property("Temperature", model.datatypes.Int, 20),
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
                model.Blob("Blob", "application/octet-stream", b"data"),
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
class SubmodelPatchEndpointTest(SubmodelPatchTestBase):
    """
    Endpoint tests for ``PATCH /submodels/<id>`` (Content=Normal).
    """

    # ------------------------------------------------------------------ success

    @with_json_client
    def test_submodel_patch_success(self, format_client: FormatClient):
        patched = self.create_submodel()
        element_of(patched, "Temperature", model.Property).value = 25

        response = format_client.patch(SUBMODEL_PATH, obj=patched)

        self.assert_204(response)
        self.assertEqual(25, element_of(self.stored_submodel(), "Temperature", model.Property).value)

    @with_json_client
    def test_submodel_patch_changes_only_present_attributes(self, format_client: FormatClient):
        body = {"modelType": "Submodel", "id": SUBMODEL_ID, "category": "PARAMETER"}

        response = format_client.patch(SUBMODEL_PATH, data=json.dumps(body))

        self.assert_204(response)
        stored = self.stored_submodel()
        self.assertEqual("PARAMETER", stored.category)
        self.assertEqual("PatchSubmodel", stored.id_short)
        self.assertEqual(model.MultiLanguageTextType({"en": "Original"}), stored.description)
        self.assertEqual(SEMANTIC_ID, stored.semantic_id)
        self.assertEqual(4, len(stored.submodel_element))

    @with_json_client
    def test_submodel_patch_keeps_omitted_children(self, format_client: FormatClient):
        body = {
            "modelType": "Submodel",
            "id": SUBMODEL_ID,
            "submodelElements": [
                {"modelType": "Property", "idShort": "Temperature", "valueType": "xs:int", "value": "25"},
            ],
        }

        response = format_client.patch(SUBMODEL_PATH, data=json.dumps(body))

        self.assert_204(response)
        stored = self.stored_submodel()
        self.assertEqual(25, element_of(stored, "Temperature", model.Property).value)
        self.assertEqual("nested", element_of(stored, ["Collection", "Nested"], model.Property).value)
        self.assertEqual([1, 2], [item.value for item in element_of(stored, "List", model.SubmodelElementList).value])
        self.assertEqual(b"data", element_of(stored, "Blob", model.Blob).value)

    @with_json_client
    def test_submodel_patch_nested_child(self, format_client: FormatClient):
        body = {
            "modelType": "Submodel",
            "id": SUBMODEL_ID,
            "submodelElements": [
                {
                    "modelType": "SubmodelElementCollection",
                    "idShort": "Collection",
                    "value": [
                        {"modelType": "Property", "idShort": "Nested", "valueType": "xs:string", "value": "patched"},
                    ],
                },
            ],
        }

        response = format_client.patch(SUBMODEL_PATH, data=json.dumps(body))

        self.assert_204(response)
        self.assertEqual("patched", element_of(self.stored_submodel(), ["Collection", "Nested"], model.Property).value)

    @with_json_client
    def test_submodel_patch_list_with_fewer_items_patches_by_index(self, format_client: FormatClient):
        body = {
            "modelType": "Submodel",
            "id": SUBMODEL_ID,
            "submodelElements": [
                {
                    "modelType": "SubmodelElementList",
                    "idShort": "List",
                    "typeValueListElement": "Property",
                    "valueTypeListElement": "xs:int",
                    "value": [{"modelType": "Property", "valueType": "xs:int", "value": "10"}],
                },
            ],
        }

        response = format_client.patch(SUBMODEL_PATH, data=json.dumps(body))

        self.assert_204(response)
        stored_list = element_of(self.stored_submodel(), "List", model.SubmodelElementList)
        self.assertEqual([10, 2], [item.value for item in stored_list.value])

    @with_json_client
    def test_submodel_patch_list_with_same_number_of_items(self, format_client: FormatClient):
        body = {
            "modelType": "Submodel",
            "id": SUBMODEL_ID,
            "submodelElements": [
                {
                    "modelType": "SubmodelElementList",
                    "idShort": "List",
                    "typeValueListElement": "Property",
                    "valueTypeListElement": "xs:int",
                    "value": [
                        {"modelType": "Property", "valueType": "xs:int", "value": "10"},
                        {"modelType": "Property", "valueType": "xs:int", "value": "20"},
                    ],
                },
            ],
        }

        response = format_client.patch(SUBMODEL_PATH, data=json.dumps(body))

        self.assert_204(response)
        stored_list = element_of(self.stored_submodel(), "List", model.SubmodelElementList)
        self.assertEqual([10, 20], [item.value for item in stored_list.value])

    @with_json_client
    def test_submodel_patch_empty_submodel_elements_changes_nothing(self, format_client: FormatClient):
        body = {"modelType": "Submodel", "id": SUBMODEL_ID, "submodelElements": []}

        response = format_client.patch(SUBMODEL_PATH, data=json.dumps(body))

        self.assert_204(response)
        stored = self.stored_submodel()
        self.assertEqual(4, len(stored.submodel_element))
        self.assertEqual(20, element_of(stored, "Temperature", model.Property).value)

    @with_json_client
    def test_submodel_patch_empty_list_value_changes_nothing(self, format_client: FormatClient):
        body = {
            "modelType": "Submodel",
            "id": SUBMODEL_ID,
            "submodelElements": [
                {
                    "modelType": "SubmodelElementList",
                    "idShort": "List",
                    "typeValueListElement": "Property",
                    "valueTypeListElement": "xs:int",
                    "value": [],
                },
            ],
        }

        response = format_client.patch(SUBMODEL_PATH, data=json.dumps(body))

        self.assert_204(response)
        stored_list = element_of(self.stored_submodel(), "List", model.SubmodelElementList)
        self.assertEqual([1, 2], [item.value for item in stored_list.value])

    @with_json_client
    def test_submodel_patch_keeps_blob_value_when_absent(self, format_client: FormatClient):
        body = {
            "modelType": "Submodel",
            "id": SUBMODEL_ID,
            "submodelElements": [
                {"modelType": "Blob", "idShort": "Blob", "contentType": "text/plain"},
            ],
        }

        response = format_client.patch(SUBMODEL_PATH, data=json.dumps(body))

        self.assert_204(response)
        blob = element_of(self.stored_submodel(), "Blob", model.Blob)
        self.assertEqual("text/plain", blob.content_type)
        self.assertEqual(b"data", blob.value)

    @with_json_client
    def test_submodel_patch_submodel_collection_and_nested_child_together(self, format_client: FormatClient):
        body = {
            "modelType": "Submodel",
            "id": SUBMODEL_ID,
            "category": "PARAMETER",
            "submodelElements": [
                {
                    "modelType": "SubmodelElementCollection",
                    "idShort": "Collection",
                    "category": "PARAMETER",
                    "value": [
                        {"modelType": "Property", "idShort": "Nested", "valueType": "xs:string", "value": "patched"},
                    ],
                },
            ],
        }

        response = format_client.patch(SUBMODEL_PATH, data=json.dumps(body))

        self.assert_204(response)
        stored = self.stored_submodel()
        collection = element_of(stored, "Collection", model.SubmodelElementCollection)
        nested = element_of(stored, ["Collection", "Nested"], model.Property)
        self.assertEqual("PARAMETER", stored.category)
        self.assertEqual("PARAMETER", collection.category)
        self.assertEqual("patched", nested.value)
        self.assertEqual(4, len(stored.submodel_element))
        self.assertTrue(all(element.parent is stored for element in stored.submodel_element))
        self.assertIs(collection, nested.parent)

    # ------------------------------------------------------------------ null

    @with_json_client
    def test_submodel_patch_null_clears_optional_attributes(self, format_client: FormatClient):
        body = {"modelType": "Submodel", "id": SUBMODEL_ID, "description": None, "semanticId": None}

        response = format_client.patch(SUBMODEL_PATH, data=json.dumps(body))

        self.assert_204(response)
        stored = self.stored_submodel()
        self.assertIsNone(stored.description)
        self.assertIsNone(stored.semantic_id)
        self.assertEqual("PatchSubmodel", stored.id_short)

    @with_json_client
    def test_submodel_patch_null_clears_nested_value(self, format_client: FormatClient):
        body = {
            "modelType": "Submodel",
            "id": SUBMODEL_ID,
            "submodelElements": [
                {"modelType": "Property", "idShort": "Temperature", "valueType": "xs:int", "value": None},
            ],
        }

        response = format_client.patch(SUBMODEL_PATH, data=json.dumps(body))

        self.assert_204(response)
        self.assertIsNone(element_of(self.stored_submodel(), "Temperature", model.Property).value)

    @with_json_client
    def test_submodel_patch_null_on_mandatory_attribute_returns_400(self, format_client: FormatClient):
        body = {"modelType": "Submodel", "id": None, "category": "PARAMETER"}

        response = format_client.patch(SUBMODEL_PATH, data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_patch_null_on_nested_mandatory_attribute_returns_400(self, format_client: FormatClient):
        body = {
            "modelType": "Submodel",
            "id": SUBMODEL_ID,
            "submodelElements": [
                {"modelType": "Property", "idShort": "Temperature", "valueType": None, "value": "25"},
            ],
        }

        response = format_client.patch(SUBMODEL_PATH, data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_patch_null_submodel_elements_returns_400(self, format_client: FormatClient):
        body = {"modelType": "Submodel", "id": SUBMODEL_ID, "submodelElements": None}

        response = format_client.patch(SUBMODEL_PATH, data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_patch_null_collection_value_returns_400(self, format_client: FormatClient):
        body = {
            "modelType": "Submodel",
            "id": SUBMODEL_ID,
            "submodelElements": [
                {"modelType": "SubmodelElementCollection", "idShort": "Collection", "value": None},
            ],
        }

        response = format_client.patch(SUBMODEL_PATH, data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    # ------------------------------------------------------------------ elements that do not exist on the server

    @with_json_client
    def test_submodel_patch_unknown_child_returns_400_without_changes(self, format_client: FormatClient):
        patched = self.create_submodel()
        element_of(patched, "Temperature", model.Property).value = 25
        patched.submodel_element.add(model.Property("Unknown", model.datatypes.String, "new"))

        response = format_client.patch(SUBMODEL_PATH, obj=patched)

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_patch_unknown_nested_child_returns_400(self, format_client: FormatClient):
        body = {
            "modelType": "Submodel",
            "id": SUBMODEL_ID,
            "submodelElements": [
                {"modelType": "Property", "idShort": "Temperature", "valueType": "xs:int", "value": "25"},
                {
                    "modelType": "SubmodelElementCollection",
                    "idShort": "Collection",
                    "value": [
                        {"modelType": "Property", "idShort": "Unknown", "valueType": "xs:string", "value": "new"},
                    ],
                },
            ],
        }

        response = format_client.patch(SUBMODEL_PATH, data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_patch_child_with_different_model_type_returns_400(self, format_client: FormatClient):
        body = {
            "modelType": "Submodel",
            "id": SUBMODEL_ID,
            "submodelElements": [
                {"modelType": "Range", "idShort": "Temperature", "valueType": "xs:int", "min": "0", "max": "50"},
            ],
        }

        response = format_client.patch(SUBMODEL_PATH, data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_patch_list_with_more_items_returns_400(self, format_client: FormatClient):
        patched = self.create_submodel()
        element_of(patched, "Temperature", model.Property).value = 25
        element_of(patched, "List", model.SubmodelElementList).value.add(model.Property(None, model.datatypes.Int, 3))

        response = format_client.patch(SUBMODEL_PATH, obj=patched)

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    # ------------------------------------------------------------------ invalid bodies and URLs

    @with_json_client
    def test_submodel_patch_not_found(self, format_client: FormatClient):
        patched = self.create_submodel()

        response = format_client.patch(UNKNOWN_SUBMODEL_PATH, obj=patched)

        self.assert_error(response, 404)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_patch_malformed_body_returns_400(self, format_client: FormatClient):
        response = format_client.patch(SUBMODEL_PATH, data="{not json")

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_xml_client
    def test_submodel_patch_xml_body_returns_415(self, format_client: FormatClient):
        patched = self.create_submodel()
        patched.category = "PARAMETER"

        response = format_client.patch(SUBMODEL_PATH, obj=patched)

        self.assert_error(response, 415)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_patch_id_mismatch_returns_400(self, format_client: FormatClient):
        patched = self.create_submodel()
        patched.id = "https://example.org/OtherSubmodel"
        element_of(patched, "Temperature", model.Property).value = 25

        response = format_client.patch(SUBMODEL_PATH, obj=patched)

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_patch_other_model_type_returns_400(self, format_client: FormatClient):
        not_a_submodel = model.Property("PatchSubmodel", model.datatypes.Int, 25)

        response = format_client.patch(SUBMODEL_PATH, obj=not_a_submodel)

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_patch_without_id_keeps_id(self, format_client: FormatClient):
        body = {"modelType": "Submodel", "category": "PARAMETER"}

        response = format_client.patch(SUBMODEL_PATH, data=json.dumps(body))

        self.assert_204(response)
        stored = self.stored_submodel()
        self.assertEqual(SUBMODEL_ID, stored.id)
        self.assertEqual("PARAMETER", stored.category)

    @with_json_client
    def test_submodel_patch_child_without_mandatory_attribute_keeps_it(self, format_client: FormatClient):
        body = {
            "modelType": "Submodel",
            "id": SUBMODEL_ID,
            "submodelElements": [
                {"modelType": "Property", "idShort": "Temperature", "value": "25"},
            ],
        }

        response = format_client.patch(SUBMODEL_PATH, data=json.dumps(body))

        self.assert_204(response)
        temperature = element_of(self.stored_submodel(), "Temperature", model.Property)
        self.assertIs(model.datatypes.Int, temperature.value_type)
        self.assertEqual(25, temperature.value)

    # ------------------------------------------------------------------ metamodel constraints on the result

    @with_json_client
    def test_submodel_patch_invalid_id_short_returns_400(self, format_client: FormatClient):
        body = {"modelType": "Submodel", "id": SUBMODEL_ID, "idShort": "1-invalid"}

        response = format_client.patch(SUBMODEL_PATH, data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_patch_value_not_matching_value_type_returns_400(self, format_client: FormatClient):
        body = {
            "modelType": "Submodel",
            "id": SUBMODEL_ID,
            "submodelElements": [
                {"modelType": "Property", "idShort": "Temperature", "valueType": "xs:int", "value": "warm"},
            ],
        }

        response = format_client.patch(SUBMODEL_PATH, data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_patch_valid_parent_with_invalid_child_returns_400_without_changes(
        self, format_client: FormatClient
    ):
        body = {
            "modelType": "Submodel",
            "id": SUBMODEL_ID,
            "category": "PARAMETER",
            "submodelElements": [
                {
                    "modelType": "SubmodelElementCollection",
                    "idShort": "Collection",
                    "category": "PARAMETER",
                    "value": [{"modelType": "Property", "idShort": "Nested", "valueType": None}],
                },
            ],
        }

        response = format_client.patch(SUBMODEL_PATH, data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    # ------------------------------------------------------------------ query parameters

    @with_json_client
    def test_submodel_patch_level_deep_accepted(self, format_client: FormatClient):
        patched = self.create_submodel()
        element_of(patched, "Temperature", model.Property).value = 25

        response = format_client.patch(f"{SUBMODEL_PATH}?level=deep", obj=patched)

        self.assert_204(response)
        self.assertEqual(25, element_of(self.stored_submodel(), "Temperature", model.Property).value)

    @with_json_client
    def test_submodel_patch_level_core_returns_400(self, format_client: FormatClient):
        patched = self.create_submodel()
        element_of(patched, "Temperature", model.Property).value = 25

        response = format_client.patch(f"{SUBMODEL_PATH}?level=core", obj=patched)

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_patch_extent_with_blob_value_returns_400(self, format_client: FormatClient):
        patched = self.create_submodel()
        element_of(patched, "Blob", model.Blob).value = b"new"

        response = format_client.patch(f"{SUBMODEL_PATH}?extent=WithBLOBValue", obj=patched)

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    # ------------------------------------------------------------------ content modifiers without a PATCH route

    @with_json_client
    def test_submodel_patch_reference_suffix_not_allowed(self, format_client: FormatClient):
        patched = self.create_submodel()

        response = format_client.patch(f"{SUBMODEL_PATH}/$reference", obj=patched)

        self.assert_error(response, 405)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_patch_path_suffix_not_allowed(self, format_client: FormatClient):
        patched = self.create_submodel()

        response = format_client.patch(f"{SUBMODEL_PATH}/$path", obj=patched)

        self.assert_error(response, 405)
        self.assert_store_unchanged(self.create_submodel())


@inject_format_clients
class SubmodelMetadataPatchEndpointTest(SubmodelPatchTestBase):
    """
    Endpoint tests for ``PATCH /submodels/<id>/$metadata``.

    The body is a ``SubmodelMetadata`` object: a Submodel without ``submodelElements``. Values remain unchanged
    (specification: "values remain unchanged with content=metadata"). A body containing ``submodelElements`` yields
    ``400``.
    """

    # ------------------------------------------------------------------ success

    @with_json_client
    def test_submodel_metadata_patch_success(self, format_client: FormatClient):
        body = {
            "modelType": "Submodel",
            "id": SUBMODEL_ID,
            "category": "PARAMETER",
            "description": [{"language": "en", "text": "Patched"}],
        }

        response = format_client.patch(f"{SUBMODEL_PATH}/$metadata", data=json.dumps(body))

        self.assert_204(response)
        stored = self.stored_submodel()
        self.assertEqual("PARAMETER", stored.category)
        self.assertEqual(model.MultiLanguageTextType({"en": "Patched"}), stored.description)

    @with_json_client
    def test_submodel_metadata_patch_keeps_submodel_elements(self, format_client: FormatClient):
        body = {"modelType": "Submodel", "id": SUBMODEL_ID, "category": "PARAMETER"}

        response = format_client.patch(f"{SUBMODEL_PATH}/$metadata", data=json.dumps(body))

        self.assert_204(response)
        stored = self.stored_submodel()
        self.assertEqual(4, len(stored.submodel_element))
        self.assertEqual(20, element_of(stored, "Temperature", model.Property).value)
        self.assertEqual(b"data", element_of(stored, "Blob", model.Blob).value)

    @with_json_client
    def test_submodel_metadata_patch_changes_only_present_attributes(self, format_client: FormatClient):
        body = {"modelType": "Submodel", "id": SUBMODEL_ID, "category": "PARAMETER"}

        response = format_client.patch(f"{SUBMODEL_PATH}/$metadata", data=json.dumps(body))

        self.assert_204(response)
        stored = self.stored_submodel()
        self.assertEqual("PatchSubmodel", stored.id_short)
        self.assertEqual(model.MultiLanguageTextType({"en": "Original"}), stored.description)
        self.assertEqual(SEMANTIC_ID, stored.semantic_id)

    # ------------------------------------------------------------------ null

    @with_json_client
    def test_submodel_metadata_patch_null_clears_optional_attributes(self, format_client: FormatClient):
        body = {"modelType": "Submodel", "id": SUBMODEL_ID, "description": None, "semanticId": None}

        response = format_client.patch(f"{SUBMODEL_PATH}/$metadata", data=json.dumps(body))

        self.assert_204(response)
        stored = self.stored_submodel()
        self.assertIsNone(stored.description)
        self.assertIsNone(stored.semantic_id)

    @with_json_client
    def test_submodel_metadata_patch_null_on_mandatory_attribute_returns_400(self, format_client: FormatClient):
        body = {"modelType": "Submodel", "id": None, "category": "PARAMETER"}

        response = format_client.patch(f"{SUBMODEL_PATH}/$metadata", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    # ------------------------------------------------------------------ attributes outside the Metadata format

    @with_json_client
    def test_submodel_metadata_patch_with_submodel_elements_returns_400(self, format_client: FormatClient):
        body = {
            "modelType": "Submodel",
            "id": SUBMODEL_ID,
            "category": "PARAMETER",
            "submodelElements": [
                {"modelType": "Property", "idShort": "Temperature", "valueType": "xs:int", "value": "25"},
            ],
        }

        response = format_client.patch(f"{SUBMODEL_PATH}/$metadata", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_metadata_patch_with_empty_submodel_elements_returns_400(self, format_client: FormatClient):
        body = {"modelType": "Submodel", "id": SUBMODEL_ID, "category": "PARAMETER", "submodelElements": []}

        response = format_client.patch(f"{SUBMODEL_PATH}/$metadata", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    # ------------------------------------------------------------------ invalid bodies and URLs

    @with_json_client
    def test_submodel_metadata_patch_not_found(self, format_client: FormatClient):
        body = {"modelType": "Submodel", "id": "https://example.org/unknown", "category": "PARAMETER"}

        response = format_client.patch(f"{UNKNOWN_SUBMODEL_PATH}/$metadata", data=json.dumps(body))

        self.assert_error(response, 404)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_metadata_patch_malformed_body_returns_400(self, format_client: FormatClient):
        response = format_client.patch(f"{SUBMODEL_PATH}/$metadata", data="{not json")

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_xml_client
    def test_submodel_metadata_patch_xml_body_returns_415(self, format_client: FormatClient):
        patched = self.create_submodel()
        patched.category = "PARAMETER"

        response = format_client.patch(f"{SUBMODEL_PATH}/$metadata", obj=patched)

        self.assert_error(response, 415)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_metadata_patch_id_mismatch_returns_400(self, format_client: FormatClient):
        body = {"modelType": "Submodel", "id": "https://example.org/OtherSubmodel", "category": "PARAMETER"}

        response = format_client.patch(f"{SUBMODEL_PATH}/$metadata", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_metadata_patch_without_id_keeps_id(self, format_client: FormatClient):
        body = {"modelType": "Submodel", "category": "PARAMETER"}

        response = format_client.patch(f"{SUBMODEL_PATH}/$metadata", data=json.dumps(body))

        self.assert_204(response)
        stored = self.stored_submodel()
        self.assertEqual(SUBMODEL_ID, stored.id)
        self.assertEqual("PARAMETER", stored.category)

    @with_json_client
    def test_submodel_metadata_patch_other_model_type_returns_400(self, format_client: FormatClient):
        body = {"modelType": "Property", "idShort": "PatchSubmodel", "valueType": "xs:int"}

        response = format_client.patch(f"{SUBMODEL_PATH}/$metadata", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_metadata_patch_invalid_id_short_returns_400(self, format_client: FormatClient):
        body = {"modelType": "Submodel", "id": SUBMODEL_ID, "idShort": "1-invalid"}

        response = format_client.patch(f"{SUBMODEL_PATH}/$metadata", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    # ------------------------------------------------------------------ query parameters

    @with_json_client
    def test_submodel_metadata_patch_level_deep_returns_400(self, format_client: FormatClient):
        body = {"modelType": "Submodel", "id": SUBMODEL_ID, "category": "PARAMETER"}

        response = format_client.patch(f"{SUBMODEL_PATH}/$metadata?level=deep", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_metadata_patch_level_core_returns_400(self, format_client: FormatClient):
        body = {"modelType": "Submodel", "id": SUBMODEL_ID, "category": "PARAMETER"}

        response = format_client.patch(f"{SUBMODEL_PATH}/$metadata?level=core", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_metadata_patch_extent_with_blob_value_returns_400(self, format_client: FormatClient):
        body = {"modelType": "Submodel", "id": SUBMODEL_ID, "category": "PARAMETER"}

        response = format_client.patch(f"{SUBMODEL_PATH}/$metadata?extent=WithBLOBValue", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())


@inject_format_clients
class SubmodelValuePatchEndpointTest(SubmodelPatchTestBase):
    """
    Endpoint tests for ``PATCH /submodels/<id>/$value``.

    The body is the ValueOnly serialization of the Submodel: an unnamed JSON object keyed by the idShorts of its
    elements. It carries no type information, so the server interprets each value against the existing element
    (its ``valueType``, File vs. Blob, ...). Keys that are not the idShort of an existing element with a ValueOnly
    representation yield ``400``. Capability and Operation have no ValueOnly representation.
    """

    # ------------------------------------------------------------------ success

    @with_json_client
    def test_submodel_value_patch_success(self, format_client: FormatClient):
        body = {"Temperature": 25}

        response = format_client.patch(f"{SUBMODEL_PATH}/$value", data=json.dumps(body))

        self.assert_204(response)
        self.assertEqual(25, element_of(self.stored_submodel(), "Temperature", model.Property).value)

    @with_json_client
    def test_submodel_value_patch_keeps_metadata_and_omitted_elements(self, format_client: FormatClient):
        body = {"Temperature": 25}

        response = format_client.patch(f"{SUBMODEL_PATH}/$value", data=json.dumps(body))

        self.assert_204(response)
        stored = self.stored_submodel()
        self.assertEqual("PatchSubmodel", stored.id_short)
        self.assertEqual(model.MultiLanguageTextType({"en": "Original"}), stored.description)
        self.assertEqual("nested", element_of(stored, ["Collection", "Nested"], model.Property).value)
        self.assertEqual([1, 2], [item.value for item in element_of(stored, "List", model.SubmodelElementList).value])
        self.assertEqual(b"data", element_of(stored, "Blob", model.Blob).value)

    @with_json_client
    def test_submodel_value_patch_nested_child(self, format_client: FormatClient):
        body = {"Collection": {"Nested": "patched"}}

        response = format_client.patch(f"{SUBMODEL_PATH}/$value", data=json.dumps(body))

        self.assert_204(response)
        self.assertEqual("patched", element_of(self.stored_submodel(), ["Collection", "Nested"], model.Property).value)

    @with_json_client
    def test_submodel_value_patch_list_with_fewer_items_patches_by_index(self, format_client: FormatClient):
        body = {"List": [10]}

        response = format_client.patch(f"{SUBMODEL_PATH}/$value", data=json.dumps(body))

        self.assert_204(response)
        stored_list = element_of(self.stored_submodel(), "List", model.SubmodelElementList)
        self.assertEqual([10, 2], [item.value for item in stored_list.value])

    @with_json_client
    def test_submodel_value_patch_list_with_same_number_of_items(self, format_client: FormatClient):
        body = {"List": [10, 20]}

        response = format_client.patch(f"{SUBMODEL_PATH}/$value", data=json.dumps(body))

        self.assert_204(response)
        stored_list = element_of(self.stored_submodel(), "List", model.SubmodelElementList)
        self.assertEqual([10, 20], [item.value for item in stored_list.value])

    @with_json_client
    def test_submodel_value_patch_empty_object_changes_nothing(self, format_client: FormatClient):
        body: dict = {}

        response = format_client.patch(f"{SUBMODEL_PATH}/$value", data=json.dumps(body))

        self.assert_204(response)
        self.assertEqual(20, element_of(self.stored_submodel(), "Temperature", model.Property).value)

    @with_json_client
    def test_submodel_value_patch_empty_list_changes_nothing(self, format_client: FormatClient):
        body: dict = {"List": []}

        response = format_client.patch(f"{SUBMODEL_PATH}/$value", data=json.dumps(body))

        self.assert_204(response)
        stored_list = element_of(self.stored_submodel(), "List", model.SubmodelElementList)
        self.assertEqual([1, 2], [item.value for item in stored_list.value])

    @with_json_client
    def test_submodel_value_patch_blob(self, format_client: FormatClient):
        body = {"Blob": {"contentType": "text/plain", "value": "bmV3"}}

        response = format_client.patch(f"{SUBMODEL_PATH}/$value", data=json.dumps(body))

        self.assert_204(response)
        blob = element_of(self.stored_submodel(), "Blob", model.Blob)
        self.assertEqual("text/plain", blob.content_type)
        self.assertEqual(b"new", blob.value)

    @with_json_client
    def test_submodel_value_patch_keeps_blob_value_when_absent(self, format_client: FormatClient):
        body = {"Blob": {"contentType": "text/plain"}}

        response = format_client.patch(f"{SUBMODEL_PATH}/$value", data=json.dumps(body))

        self.assert_204(response)
        blob = element_of(self.stored_submodel(), "Blob", model.Blob)
        self.assertEqual("text/plain", blob.content_type)
        self.assertEqual(b"data", blob.value)

    @with_json_client
    def test_submodel_value_patch_decimal_keeps_precision(self, format_client: FormatClient):
        self.stored_submodel().submodel_element.add(
            model.Property("Decimal", model.datatypes.Decimal, decimal.Decimal("1"))
        )
        body = '{"Decimal": 0.1000000000000000000001}'

        response = format_client.patch(f"{SUBMODEL_PATH}/$value", data=body)

        self.assert_204(response)
        self.assertEqual(
            decimal.Decimal("0.1000000000000000000001"),
            element_of(self.stored_submodel(), "Decimal", model.Property).value,
        )

    # ------------------------------------------------------------------ null

    @with_json_client
    def test_submodel_value_patch_null_clears_value(self, format_client: FormatClient):
        body = {"Temperature": None}

        response = format_client.patch(f"{SUBMODEL_PATH}/$value", data=json.dumps(body))

        self.assert_204(response)
        self.assertIsNone(element_of(self.stored_submodel(), "Temperature", model.Property).value)

    @with_json_client
    def test_submodel_value_patch_null_collection_returns_400(self, format_client: FormatClient):
        body = {"Temperature": 25, "Collection": None}

        response = format_client.patch(f"{SUBMODEL_PATH}/$value", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_value_patch_null_list_returns_400(self, format_client: FormatClient):
        body = {"List": None}

        response = format_client.patch(f"{SUBMODEL_PATH}/$value", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    # ------------------------------------------------------------------ keys that do not match an existing element

    @with_json_client
    def test_submodel_value_patch_unknown_key_returns_400_without_changes(self, format_client: FormatClient):
        body = {"Temperature": 25, "Unknown": "new"}

        response = format_client.patch(f"{SUBMODEL_PATH}/$value", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_value_patch_unknown_nested_key_returns_400(self, format_client: FormatClient):
        body = {"Temperature": 25, "Collection": {"Unknown": "new"}}

        response = format_client.patch(f"{SUBMODEL_PATH}/$value", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_value_patch_metadata_attribute_returns_400(self, format_client: FormatClient):
        body = {"Temperature": 25, "idShort": "Renamed"}

        response = format_client.patch(f"{SUBMODEL_PATH}/$value", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_value_patch_list_with_more_items_returns_400(self, format_client: FormatClient):
        body = {"Temperature": 25, "List": [10, 20, 30]}

        response = format_client.patch(f"{SUBMODEL_PATH}/$value", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    # ------------------------------------------------------------------ elements without a ValueOnly representation

    @with_json_client
    def test_submodel_value_patch_capability_returns_400(self, format_client: FormatClient):
        self.stored_submodel().submodel_element.add(model.Capability("Capability"))
        body = {"Temperature": 25, "Capability": {}}

        response = format_client.patch(f"{SUBMODEL_PATH}/$value", data=json.dumps(body))

        self.assert_error(response, 400)
        expected = self.create_submodel()
        expected.submodel_element.add(model.Capability("Capability"))
        self.assert_store_unchanged(expected)

    @with_json_client
    def test_submodel_value_patch_operation_returns_400(self, format_client: FormatClient):
        self.stored_submodel().submodel_element.add(model.Operation("Operation"))
        body = {"Temperature": 25, "Operation": {}}

        response = format_client.patch(f"{SUBMODEL_PATH}/$value", data=json.dumps(body))

        self.assert_error(response, 400)
        expected = self.create_submodel()
        expected.submodel_element.add(model.Operation("Operation"))
        self.assert_store_unchanged(expected)

    # ------------------------------------------------------------------ values not matching the existing element

    @with_json_client
    def test_submodel_value_patch_value_not_matching_value_type_returns_400(self, format_client: FormatClient):
        body = {"Temperature": "warm"}

        response = format_client.patch(f"{SUBMODEL_PATH}/$value", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_value_patch_scalar_for_collection_returns_400(self, format_client: FormatClient):
        body = {"Collection": "nested"}

        response = format_client.patch(f"{SUBMODEL_PATH}/$value", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_value_patch_object_for_property_returns_400(self, format_client: FormatClient):
        body = {"Temperature": {"value": 25}}

        response = format_client.patch(f"{SUBMODEL_PATH}/$value", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_value_patch_array_body_returns_400(self, format_client: FormatClient):
        body = [25]

        response = format_client.patch(f"{SUBMODEL_PATH}/$value", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    # ------------------------------------------------------------------ invalid bodies and URLs

    @with_json_client
    def test_submodel_value_patch_not_found(self, format_client: FormatClient):
        body = {"Temperature": 25}

        response = format_client.patch(f"{UNKNOWN_SUBMODEL_PATH}/$value", data=json.dumps(body))

        self.assert_error(response, 404)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_value_patch_malformed_body_returns_400(self, format_client: FormatClient):
        response = format_client.patch(f"{SUBMODEL_PATH}/$value", data="{not json")

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_xml_client
    def test_submodel_value_patch_xml_body_returns_415(self, format_client: FormatClient):
        patched = self.create_submodel()
        element_of(patched, "Temperature", model.Property).value = 25

        response = format_client.patch(f"{SUBMODEL_PATH}/$value", obj=patched)

        self.assert_error(response, 415)
        self.assert_store_unchanged(self.create_submodel())

    # ------------------------------------------------------------------ query parameters

    @with_json_client
    def test_submodel_value_patch_level_deep_accepted(self, format_client: FormatClient):
        body = {"Temperature": 25}

        response = format_client.patch(f"{SUBMODEL_PATH}/$value?level=deep", data=json.dumps(body))

        self.assert_204(response)
        self.assertEqual(25, element_of(self.stored_submodel(), "Temperature", model.Property).value)

    @with_json_client
    def test_submodel_value_patch_level_core_returns_400(self, format_client: FormatClient):
        body = {"Temperature": 25}

        response = format_client.patch(f"{SUBMODEL_PATH}/$value?level=core", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())

    @with_json_client
    def test_submodel_value_patch_extent_with_blob_value_returns_400(self, format_client: FormatClient):
        body = {"Blob": {"contentType": "application/octet-stream", "value": "bmV3"}}

        response = format_client.patch(f"{SUBMODEL_PATH}/$value?extent=WithBLOBValue", data=json.dumps(body))

        self.assert_error(response, 400)
        self.assert_store_unchanged(self.create_submodel())
