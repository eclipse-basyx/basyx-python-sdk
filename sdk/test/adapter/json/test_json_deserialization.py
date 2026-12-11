# Copyright (c) 2026 the Eclipse BaSyx Authors
#
# This program and the accompanying materials are made available under the terms of the MIT License, available in
# the LICENSE file of this project.
#
# SPDX-License-Identifier: MIT
"""
Additional tests for the adapter.json.json_deserialization module.

Deserialization is also somehow tested in the serialization tests -- at least, we get to know if exceptions are raised
when trying to reconstruct the serialized data structure. This module additionally tests error behaviour and verifies
deserialization results.
"""

import io
import json
import logging
import unittest

from basyx.aas import model
from basyx.aas.adapter.json import (
    AASFromJsonDecoder,
    StrictAASFromJsonDecoder,
    StrictStrippedAASFromJsonDecoder,
    read_aas_json_file,
    read_aas_json_file_into,
)


class JsonDeserializationTest(unittest.TestCase):
    def test_file_format_wrong_list(self) -> None:
        data = """
            {
                "assetAdministrationShells": [],
                "conceptDescriptions": [],
                "submodels": [
                    {
                        "modelType": "AssetAdministrationShell",
                        "id": "https://example.org/Test_Asset",
                        "assetInformation": {
                            "assetKind": "Instance",
                            "globalAssetId": "https://example.org/Test_AssetId"
                        }
                    }
                ]
            }"""
        with self.assertRaisesRegex(
            TypeError,
            r"AssetAdministrationShell.* was "
            r"in the wrong list 'submodels'",
        ):
            read_aas_json_file(io.StringIO(data), failsafe=False)
        with self.assertLogs(logging.getLogger(), level=logging.WARNING) as cm:
            read_aas_json_file(io.StringIO(data), failsafe=True)
        self.assertIn("submodels", cm.output[0])  # type: ignore
        self.assertIn("AssetAdministrationShell", cm.output[0])  # type: ignore

    def test_file_format_unknown_object(self) -> None:
        data = """
            {
                "assetAdministrationShells": [],
                "assets": [],
                "conceptDescriptions": [],
                "submodels": [
                    { "x": "foo" }
                ]
            }"""
        with self.assertRaisesRegex(TypeError, r"submodels.*'foo'"):
            read_aas_json_file(io.StringIO(data), failsafe=False)
        with self.assertLogs(logging.getLogger(), level=logging.WARNING) as cm:
            read_aas_json_file(io.StringIO(data), failsafe=True)
        self.assertIn("submodels", cm.output[0])  # type: ignore
        self.assertIn("'foo'", cm.output[0])  # type: ignore

    def test_broken_submodel(self) -> None:
        data = """
            [
                {
                    "modelType": "Submodel"
                },
                {
                    "modelType": "Submodel",
                    "id": ["https://example.org/Test_Submodel_broken_id", "IRI"]
                },
                {
                    "modelType": "Submodel",
                    "id": "https://example.org/Test_Submodel"
                }
            ]"""
        # In strict mode, we should catch an exception
        with self.assertRaisesRegex(KeyError, r"id"):
            json.loads(data, cls=StrictAASFromJsonDecoder)

        # In failsafe mode, we should get a log entry and the first Submodel entry should be returned as untouched dict
        with self.assertLogs(logging.getLogger(), level=logging.WARNING) as cm:
            parsed_data = json.loads(data, cls=AASFromJsonDecoder)
        self.assertIn("id", cm.output[0])  # type: ignore
        self.assertIsInstance(parsed_data, list)
        self.assertEqual(3, len(parsed_data))

        self.assertIsInstance(parsed_data[0], dict)
        self.assertIsInstance(parsed_data[1], dict)
        self.assertIsInstance(parsed_data[2], model.Submodel)
        self.assertEqual("https://example.org/Test_Submodel", parsed_data[2].id)

    def test_wrong_submodel_element_type(self) -> None:
        data = """
            [
                {
                    "modelType": "Submodel",
                    "id": "http://example.org/Submodels/Assets/TestAsset/Identification",
                    "submodelElements": [
                        {
                            "modelType": "Submodel",
                            "id": "https://example.org/Test_Submodel"
                        },
                        {
                            "modelType": {
                                "name": "Broken modelType"
                            }
                        },
                        {
                            "modelType": "Capability",
                            "idShort": "TestCapability"
                        }
                    ]
                }
            ]"""
        # In strict mode, we should catch an exception for the unexpected Submodel within the Submodel
        # The broken object should not raise an exception, but log a warning, even in strict mode.
        with self.assertLogs(logging.getLogger(), level=logging.WARNING) as cm:
            with self.assertRaisesRegex(TypeError, r"SubmodelElement.*Submodel"):
                json.loads(data, cls=StrictAASFromJsonDecoder)
        self.assertIn("modelType", cm.output[0])  # type: ignore

        # In failsafe mode, we should get a log entries for the broken object and the wrong type of the first two
        #   submodelElements
        with self.assertLogs(logging.getLogger(), level=logging.WARNING) as cm:
            parsed_data = json.loads(data, cls=AASFromJsonDecoder)
        self.assertGreaterEqual(len(cm.output), 3)  # type: ignore
        self.assertIn("SubmodelElement", cm.output[1])  # type: ignore
        self.assertIn("SubmodelElement", cm.output[2])  # type: ignore

        self.assertIsInstance(parsed_data[0], model.Submodel)
        self.assertEqual(1, len(parsed_data[0].submodel_element))
        cap = parsed_data[0].submodel_element.pop()
        self.assertIsInstance(cap, model.Capability)
        self.assertEqual("TestCapability", cap.id_short)

    def test_duplicate_identifier(self) -> None:
        data = """
            {
                "assetAdministrationShells": [{
                    "modelType": "AssetAdministrationShell",
                    "id": "http://example.org/test_aas",
                    "assetInformation": {
                        "assetKind": "Instance",
                        "globalAssetId": "https://example.org/Test_AssetId"
                    }
                }],
                "submodels": [{
                    "modelType": "Submodel",
                    "id": "http://example.org/test_aas"
                }],
                "conceptDescriptions": []
            }"""
        string_io = io.StringIO(data)
        with self.assertLogs(logging.getLogger(), level=logging.ERROR) as cm:
            read_aas_json_file(string_io, failsafe=True)
        self.assertIn("duplicate identifier", cm.output[0])  # type: ignore
        string_io.seek(0)
        with self.assertRaisesRegex(KeyError, r"duplicate identifier"):
            read_aas_json_file(string_io, failsafe=False)

    def test_duplicate_identifier_identifiable_store(self) -> None:
        sm_id = "http://example.org/test_submodel"

        def get_clean_store() -> model.DictIdentifiableStore:
            store: model.DictIdentifiableStore[model.Identifiable] = (
                model.DictIdentifiableStore()
            )
            submodel_ = model.Submodel(sm_id, id_short="test123")
            store.add(submodel_)
            return store

        data = """
            {
                "submodels": [{
                    "modelType": "Submodel",
                    "id": "http://example.org/test_submodel",
                    "idShort": "test456"
                }],
                "assetAdministrationShells": [],
                "conceptDescriptions": []
            }"""

        string_io = io.StringIO(data)

        identifiable_store = get_clean_store()
        identifiers = read_aas_json_file_into(
            identifiable_store, string_io, replace_existing=True, ignore_existing=False
        )
        self.assertEqual(identifiers.pop(), sm_id)
        submodel = identifiable_store.pop()
        self.assertIsInstance(submodel, model.Submodel)
        self.assertEqual(submodel.id_short, "test456")

        string_io.seek(0)

        identifiable_store = get_clean_store()
        with self.assertLogs(logging.getLogger(), level=logging.INFO) as log_ctx:
            identifiers = read_aas_json_file_into(
                identifiable_store,
                string_io,
                replace_existing=False,
                ignore_existing=True,
            )
        self.assertEqual(len(identifiers), 0)
        self.assertIn("already exists in store", log_ctx.output[0])  # type: ignore
        submodel = identifiable_store.pop()
        self.assertIsInstance(submodel, model.Submodel)
        self.assertEqual(submodel.id_short, "test123")

        string_io.seek(0)

        identifiable_store = get_clean_store()
        with self.assertRaisesRegex(KeyError, r"already exists in store"):
            identifiers = read_aas_json_file_into(
                identifiable_store,
                string_io,
                replace_existing=False,
                ignore_existing=False,
            )
        self.assertEqual(len(identifiers), 0)
        submodel = identifiable_store.pop()
        self.assertIsInstance(submodel, model.Submodel)
        self.assertEqual(submodel.id_short, "test123")


class JsonDeserializationDerivingTest(unittest.TestCase):
    def test_asset_constructor_overriding(self) -> None:
        class EnhancedSubmodel(model.Submodel):
            def __init__(self, **kwargs):
                super().__init__(**kwargs)
                self.enhanced_attribute = "fancy!"

        class EnhancedAASDecoder(StrictAASFromJsonDecoder):
            @classmethod
            def _construct_submodel(cls, dct, object_class=EnhancedSubmodel):
                return super()._construct_submodel(dct, object_class=object_class)

        data = """
            [
                {
                    "modelType": "Submodel",
                    "id": "https://example.org/Test_Submodel"
                }
            ]"""
        # Decode with the base class first, so its cached constructor mapping exists. The derived class must not
        # reuse it.
        parsed_data = json.loads(data, cls=StrictAASFromJsonDecoder)
        self.assertNotIsInstance(parsed_data[0], EnhancedSubmodel)

        parsed_data = json.loads(data, cls=EnhancedAASDecoder)
        self.assertEqual(1, len(parsed_data))
        self.assertIsInstance(parsed_data[0], EnhancedSubmodel)
        self.assertEqual(parsed_data[0].enhanced_attribute, "fancy!")

    def test_parsers_built_once_per_class(self) -> None:
        calls = 0

        class CountingAASFromJsonDecoder(StrictAASFromJsonDecoder):
            @classmethod
            def _get_aas_class_parsers(cls):
                nonlocal calls
                calls += 1
                return super()._get_aas_class_parsers()

        data = """
            [
                {
                    "modelType": "Submodel",
                    "id": "https://example.org/Test_Submodel",
                    "submodelElements": [
                        {
                            "modelType": "Property",
                            "idShort": "prop",
                            "valueType": "xs:string"
                        }
                    ]
                }
            ]"""
        for _ in range(2):
            json.loads(data, cls=CountingAASFromJsonDecoder)
        self.assertEqual(1, calls)


class JsonDeserializationStrippedObjectsTest(unittest.TestCase):
    def test_stripped_qualifiable(self) -> None:
        data = """
            {
                "modelType": "Submodel",
                "id": "http://example.org/test_stripped_submodel",
                "submodelElements": [{
                    "modelType": "Operation",
                    "idShort": "test_operation",
                    "qualifiers": [{
                        "type": "test_qualifier",
                        "valueType": "xs:string"
                    }]
                }],
                "qualifiers": [{
                    "type": "test_qualifier",
                    "valueType": "xs:string"
                }]
            }"""

        # check if JSON with qualifiers can be parsed successfully
        submodel = json.loads(data, cls=StrictAASFromJsonDecoder)
        self.assertIsInstance(submodel, model.Submodel)
        assert isinstance(submodel, model.Submodel)
        self.assertEqual(len(submodel.qualifier), 1)
        operation = submodel.submodel_element.pop()
        self.assertEqual(len(operation.qualifier), 1)

        # check if qualifiers are ignored in stripped mode
        submodel = json.loads(data, cls=StrictStrippedAASFromJsonDecoder)
        self.assertIsInstance(submodel, model.Submodel)
        assert isinstance(submodel, model.Submodel)
        self.assertEqual(len(submodel.qualifier), 0)
        self.assertEqual(len(submodel.submodel_element), 0)

    def test_stripped_annotated_relationship_element(self) -> None:
        data = """
            {
                "modelType": "AnnotatedRelationshipElement",
                "idShort": "test_annotated_relationship_element",
                "category": "PARAMETER",
                "first": {
                    "type": "ModelReference",
                    "keys": [
                        {
                            "type": "Submodel",
                            "value": "http://example.org/Test_Submodel"
                        },
                        {
                            "type": "AnnotatedRelationshipElement",
                            "value": "test_ref"
                        }
                    ]
                },
                "second": {
                    "type": "ModelReference",
                    "keys": [
                        {
                            "type": "Submodel",
                            "value": "http://example.org/Test_Submodel"
                        },
                        {
                            "type": "AnnotatedRelationshipElement",
                            "value": "test_ref"
                        }
                    ]
                },
                "annotations": [{
                    "modelType": "MultiLanguageProperty",
                    "idShort": "test_multi_language_property",
                    "category": "CONSTANT"
                }]
            }"""

        # check if JSON with annotation can be parsed successfully
        are = json.loads(data, cls=StrictAASFromJsonDecoder)
        self.assertIsInstance(are, model.AnnotatedRelationshipElement)
        assert isinstance(are, model.AnnotatedRelationshipElement)
        self.assertEqual(len(are.annotation), 1)

        # check if annotation is ignored in stripped mode
        are = json.loads(data, cls=StrictStrippedAASFromJsonDecoder)
        self.assertIsInstance(are, model.AnnotatedRelationshipElement)
        assert isinstance(are, model.AnnotatedRelationshipElement)
        self.assertEqual(len(are.annotation), 0)

    def test_optional_first_second_relationship_element(self) -> None:
        data = """
            {
                "modelType": "RelationshipElement",
                "idShort": "test_optional_second_relationship_element",
                "category": "PARAMETER",
                "first": {
                    "type": "ModelReference",
                    "keys": [
                        {
                            "type": "Submodel",
                            "value": "http://example.org/Test_Submodel"
                        },
                        {
                            "type": "AnnotatedRelationshipElement",
                            "value": "test_ref"
                        }
                    ]
                }
            }"""

        re = json.loads(data, cls=StrictAASFromJsonDecoder)
        self.assertIsInstance(re, model.RelationshipElement)
        self.assertIsNone(re.second)

    def test_stripped_entity(self) -> None:
        data = """
            {
                "modelType": "Entity",
                "idShort": "test_entity",
                "entityType": "SelfManagedEntity",
                "globalAssetId": "test_asset",
                "statements": [{
                    "modelType": "MultiLanguageProperty",
                    "idShort": "test_multi_language_property"
                }]
            }"""

        # check if JSON with statements can be parsed successfully
        entity = json.loads(data, cls=StrictAASFromJsonDecoder)
        self.assertIsInstance(entity, model.Entity)
        assert isinstance(entity, model.Entity)
        self.assertEqual(len(entity.statement), 1)

        # check if statements is ignored in stripped mode
        entity = json.loads(data, cls=StrictStrippedAASFromJsonDecoder)
        self.assertIsInstance(entity, model.Entity)
        assert isinstance(entity, model.Entity)
        self.assertEqual(len(entity.statement), 0)

    def test_stripped_submodel_element_collection(self) -> None:
        data = """
            {
                "modelType": "SubmodelElementCollection",
                "idShort": "test_submodel_element_collection",
                "value": [{
                    "modelType": "MultiLanguageProperty",
                    "idShort": "test_multi_language_property"
                }]
            }"""

        # check if JSON with value can be parsed successfully
        sec = json.loads(data, cls=StrictAASFromJsonDecoder)
        self.assertIsInstance(sec, model.SubmodelElementCollection)
        assert isinstance(sec, model.SubmodelElementCollection)
        self.assertEqual(len(sec.value), 1)

        # check if value is ignored in stripped mode
        sec = json.loads(data, cls=StrictStrippedAASFromJsonDecoder)
        self.assertIsInstance(sec, model.SubmodelElementCollection)
        assert isinstance(sec, model.SubmodelElementCollection)
        self.assertEqual(len(sec.value), 0)

    def test_stripped_asset_administration_shell(self) -> None:
        data = """
            {
                "modelType": "AssetAdministrationShell",
                "id": "http://example.org/test_aas",
                "assetInformation": {
                    "assetKind": "Instance",
                    "globalAssetId": "test_asset"
                },
                "submodels": [{
                    "type": "ModelReference",
                    "keys": [{
                        "type": "Submodel",
                        "value": "http://example.org/test_submodel"
                    }]
                }]
            }"""
        # check if JSON with submodels can be parsed successfully
        aas = json.loads(data, cls=StrictAASFromJsonDecoder)
        self.assertIsInstance(aas, model.AssetAdministrationShell)
        assert isinstance(aas, model.AssetAdministrationShell)
        self.assertEqual(len(aas.submodel), 1)

        # check if submodels are ignored in stripped mode
        aas = json.loads(data, cls=StrictStrippedAASFromJsonDecoder)
        self.assertIsInstance(aas, model.AssetAdministrationShell)
        assert isinstance(aas, model.AssetAdministrationShell)
        self.assertEqual(len(aas.submodel), 0)
