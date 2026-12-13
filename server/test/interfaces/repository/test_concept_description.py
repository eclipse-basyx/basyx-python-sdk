# Copyright (c) 2026 the Eclipse BaSyx Authors
#
# This program and the accompanying materials are made available under the terms of the MIT License, available in
# the LICENSE file of this project.
#
# SPDX-License-Identifier: MIT

from app.util.converters import base64url_encode
from basyx.aas import model
from basyx.aas.examples.data.example_aas_missing_attributes import (
    create_example_asset_administration_shell,
    create_example_concept_description,
)

from ..format_utils import (
    FormatClient,
    inject_format_clients,
    with_json_client,
    with_xml_client,
)
from .helpers import RepositoryEndpointTestBase


@inject_format_clients
class ConceptDescriptionsEndpointsTest(RepositoryEndpointTestBase):
    """
    Endpoint tests for the implemented ``/concept-descriptions`` routes of
    :class:`~app.interfaces.repository.WSGIApp`.

    Bodies are written once against the format-agnostic ``format_client`` helper. For each test two
    variants are generated where the :class:`~..format_utils.JsonFormatClient` and
    :class:`~..format_utils.XmlFormatClient` are injected respectively.
    """

    EXAMPLE_ID = "https://example.org/Test_ConceptDescription_Missing"
    SECOND_ID = "https://example.org/Test_ConceptDescription_Second"

    def two_concept_descriptions_store(self) -> model.DictIdentifiableStore:
        store: model.DictIdentifiableStore = model.DictIdentifiableStore()
        store.add(create_example_concept_description())
        second = create_example_concept_description()
        second.id = self.SECOND_ID
        second.id_short = "SecondConceptDescription"
        store.add(second)
        return store

    def _get_concept_description_ids(self, format_client: FormatClient, query: str) -> set:
        response = format_client.get(f"/concept-descriptions?{query}")
        self.assert_ok(response)
        return {format_client.identifier(node) for node in format_client.parse_collection(response)}

    # ------------------------------------------------------------------ GET /concept-descriptions

    @with_json_client
    @with_xml_client
    def test_concept_descriptions_get(self, format_client: FormatClient):
        self.object_store.update(self.two_concept_descriptions_store())

        response = format_client.get("/concept-descriptions")

        self.assert_ok(response)
        self.assertEqual(2, len(format_client.parse_collection(response)))

    @with_json_client
    @with_xml_client
    def test_concept_descriptions_get_empty(self, format_client: FormatClient):
        response = format_client.get("/concept-descriptions")

        self.assert_ok(response)
        self.assertEqual(0, len(format_client.parse_collection(response)))

    @with_json_client
    @with_xml_client
    def test_concept_descriptions_get_only_returns_concept_descriptions(self, format_client: FormatClient):
        # The object store is shared between the shell/submodel/concept-description repositories, so the
        # collection endpoint has to filter by type.
        self.object_store.add(create_example_concept_description())
        self.object_store.add(create_example_asset_administration_shell())

        ids = self._get_concept_description_ids(format_client, "")

        self.assertEqual({self.EXAMPLE_ID}, ids)

    @with_json_client
    @with_xml_client
    def test_concept_descriptions_get_supports_pagination(self, format_client: FormatClient):
        self.object_store.update(self.two_concept_descriptions_store())

        pages = format_client.get_paginated("/concept-descriptions", limit=1, max_pages=2)

        self.assertEqual([1, 1], [len(page) for page in pages])

    @with_json_client
    @with_xml_client
    def test_concept_descriptions_get_rejects_level(self, format_client: FormatClient):
        self.object_store.update(self.two_concept_descriptions_store())

        response = format_client.get("/concept-descriptions?level=core")

        self.assert_error(response, 400)

    # ------------------------------------------------------------------ POST /concept-descriptions

    @with_json_client
    @with_xml_client
    def test_concept_descriptions_post_success(self, format_client: FormatClient):
        example_cd = create_example_concept_description()

        response = format_client.post("/concept-descriptions", obj=example_cd)

        self.assertEqual(201, response.status_code)
        self.assertIn(base64url_encode(example_cd.id), response.headers["Location"])
        self.assertIsNotNone(self.object_store.get(example_cd.id, None))

    @with_json_client
    @with_xml_client
    def test_concept_descriptions_post_bad(self, format_client: FormatClient):
        example_cd = create_example_concept_description()
        example_cd.id = None  # type: ignore

        response = format_client.post("/concept-descriptions", obj=example_cd)

        self.assert_error(response, 400)

    @with_json_client
    @with_xml_client
    def test_concept_descriptions_post_conflict(self, format_client: FormatClient):
        example_cd = create_example_concept_description()
        self.object_store.add(example_cd)

        response = format_client.post("/concept-descriptions", obj=example_cd)

        self.assert_error(response, 409)

    # ------------------------------------------------------------------ GET /concept-descriptions/<concept_id>

    @with_json_client
    @with_xml_client
    def test_concept_description_get_success(self, format_client: FormatClient):
        self.object_store.update(self.two_concept_descriptions_store())

        response = format_client.get(f"/concept-descriptions/{base64url_encode(self.EXAMPLE_ID)}")

        self.assert_ok(response)
        self.assertEqual(self.EXAMPLE_ID, format_client.identifier(format_client.parse_object(response)))

    @with_json_client
    @with_xml_client
    def test_concept_description_get_not_found(self, format_client: FormatClient):
        response = format_client.get(
            f"/concept-descriptions/{base64url_encode('https://example.org/unknown')}"
        )

        self.assert_error(response, 404)

    @with_json_client
    @with_xml_client
    def test_concept_description_get_wrong_type_returns_404(self, format_client: FormatClient):
        # An Identifiable with this id exists, but it is a shell, not a ConceptDescription.
        shell = create_example_asset_administration_shell()
        self.object_store.add(shell)

        response = format_client.get(f"/concept-descriptions/{base64url_encode(shell.id)}")

        self.assert_error(response, 404)

    @with_json_client
    @with_xml_client
    def test_concept_description_get_rejects_level(self, format_client: FormatClient):
        self.object_store.update(self.two_concept_descriptions_store())

        response = format_client.get(f"/concept-descriptions/{base64url_encode(self.EXAMPLE_ID)}?level=core")

        self.assert_error(response, 400)

    # ------------------------------------------------------------------ PUT /concept-descriptions/<concept_id>

    @with_json_client
    @with_xml_client
    def test_concept_description_put_success(self, format_client: FormatClient):
        self.object_store.add(create_example_concept_description())
        updated_cd = create_example_concept_description()
        updated_cd.id_short = "UpdatedIdShort"

        response = format_client.put(
            f"/concept-descriptions/{base64url_encode(updated_cd.id)}", obj=updated_cd
        )

        self.assertEqual(204, response.status_code)
        retrieved_cd = self.object_store.get(updated_cd.id, None)
        self.assertIsInstance(retrieved_cd, model.ConceptDescription)
        assert isinstance(retrieved_cd, model.ConceptDescription)  # make mypy happy
        self.assertEqual("UpdatedIdShort", retrieved_cd.id_short)

    @with_json_client
    @with_xml_client
    def test_concept_description_put_creates_when_absent(self, format_client: FormatClient):
        new_cd = create_example_concept_description()

        response = format_client.put(f"/concept-descriptions/{base64url_encode(new_cd.id)}", obj=new_cd)

        self.assertEqual(201, response.status_code)
        self.assertTrue(
            response.headers["Location"].endswith(f"/concept-descriptions/{base64url_encode(new_cd.id)}")
        )
        self.assertEqual(new_cd.id, format_client.identifier(format_client.parse_object(response)))
        self.assertIsInstance(self.object_store.get(new_cd.id), model.ConceptDescription)

    @with_json_client
    @with_xml_client
    def test_concept_description_put_id_mismatch_returns_400(self, format_client: FormatClient):
        cd = create_example_concept_description()
        self.object_store.add(cd)
        updated_cd = create_example_concept_description()
        updated_cd.id = "https://example.org/Test_ConceptDescription_Other"
        updated_cd.id_short = "UpdatedIdShort"

        response = format_client.put(f"/concept-descriptions/{base64url_encode(cd.id)}", obj=updated_cd)

        self.assert_error(response, 400)
        self.assertEqual(create_example_concept_description().id, cd.id)
        self.assertNotEqual("UpdatedIdShort", cd.id_short)
        self.assertIs(cd, self.object_store.get(cd.id))
        self.assertIsNone(self.object_store.get(updated_cd.id))

    @with_json_client
    @with_xml_client
    def test_concept_description_put_id_mismatch_when_absent_returns_400(self, format_client: FormatClient):
        new_cd = create_example_concept_description()

        response = format_client.put(
            f"/concept-descriptions/{base64url_encode('https://example.org/unknown')}", obj=new_cd
        )

        self.assert_error(response, 400)
        self.assertEqual(0, len(self.object_store))

    @with_json_client
    @with_xml_client
    def test_concept_description_put_id_of_other_type_returns_409(self, format_client: FormatClient):
        submodel = model.Submodel("https://example.org/Shared_Id")
        self.object_store.add(submodel)
        new_cd = create_example_concept_description()
        new_cd.id = submodel.id

        response = format_client.put(f"/concept-descriptions/{base64url_encode(submodel.id)}", obj=new_cd)

        self.assert_error(response, 409)
        self.assertIs(submodel, self.object_store.get(submodel.id))

    # ------------------------------------------------------------------ DELETE /concept-descriptions/<concept_id>

    @with_json_client
    @with_xml_client
    def test_concept_description_delete_success(self, format_client: FormatClient):
        example_cd = create_example_concept_description()
        self.object_store.add(example_cd)

        response = format_client.delete(f"/concept-descriptions/{base64url_encode(example_cd.id)}")

        self.assertEqual(204, response.status_code)
        self.assertIsNone(self.object_store.get(example_cd.id, None))

    @with_json_client
    @with_xml_client
    def test_concept_description_delete_not_found(self, format_client: FormatClient):
        response = format_client.delete(
            f"/concept-descriptions/{base64url_encode('https://example.org/unknown')}"
        )

        self.assert_error(response, 404)
