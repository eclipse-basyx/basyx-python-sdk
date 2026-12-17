# Copyright (c) 2026 the Eclipse BaSyx Authors
#
# This program and the accompanying materials are made available under the terms of the MIT License, available in
# the LICENSE file of this project.
#
# SPDX-License-Identifier: MIT

import base64
import io
import json
from typing import Iterable
from unittest import mock

from app.util.converters import base64url_encode
from basyx.aas import model
from basyx.aas.adapter.json import AASToJsonEncoder
from basyx.aas.examples.data.example_aas_missing_attributes import (
    create_example_asset_administration_shell,
    create_example_submodel,
)

from ..format_utils import (
    FormatClient,
    inject_format_clients,
    with_json_client,
    with_xml_client,
)
from .helpers import RepositoryEndpointTestBase


def _encode_name_value_pair(name: str, value: str) -> str:
    payload = json.dumps({"name": name, "value": value})
    return base64.urlsafe_b64encode(payload.encode()).decode()


def _encode_global_asset_id(value: str) -> str:
    return _encode_name_value_pair("globalAssetId", value)


def _encode_specific_asset_id(specific_asset_id: model.SpecificAssetId) -> str:
    return _encode_name_value_pair("specificAssetId", json.dumps(specific_asset_id, cls=AASToJsonEncoder))


@inject_format_clients
class ShellsEndpointsTest(RepositoryEndpointTestBase):
    """
    Endpoint tests for the implemented ``/shells`` routes of :class:`~app.interfaces.repository.WSGIApp`.

    Bodies are written once against the format-agnostic ``format_client`` helper.
    For each test two variants are generated where the :class:`~..format_utils.JsonFormatClient` and
    :class:`~..format_utils.XmlFormatClient` are injected respectively.

    The OpenAPI specification only defines ``application/json`` for these routes. Supporting ``application/xml``
    (including ``$reference``) is a BaSyx Python SDK extension.
    """

    # ------------------------------------------------------------------ GET /shells

    @with_json_client
    @with_xml_client
    def test_shells_get(self, format_client: FormatClient):
        self.object_store.update(self.two_shells_store())

        response = format_client.get("/shells")

        self.assert_ok(response)
        self.assertEqual(2, len(format_client.parse_collection(response)))

    @with_json_client
    @with_xml_client
    def test_shells_get_supports_pagination(self, format_client: FormatClient):
        self.object_store.update(self.two_shells_store())

        pages = format_client.get_paginated("/shells", limit=1, max_pages=2)

        self.assertEqual([1, 1], [len(page) for page in pages])

    @with_json_client
    @with_xml_client
    def test_shells_get_rejects_level(self, format_client: FormatClient):
        self.object_store.update(self.two_shells_store())

        response = format_client.get("/shells?level=core")

        self.assert_error(response, 400)

    # ------------------------------------------------------------------ GET /shells?idShort=...&assetIds=...

    @staticmethod
    def _specific_asset_id(name: str, value: str, subject: str) -> model.SpecificAssetId:
        return model.SpecificAssetId(
            name=name,
            value=value,
            external_subject_id=model.ExternalReference((model.Key(model.KeyTypes.GLOBAL_REFERENCE, subject),)),
        )

    @staticmethod
    def _shell(
        id_: str,
        id_short: str,
        global_asset_id: str,
        specific_asset_ids: Iterable[model.SpecificAssetId] = (),
    ) -> model.AssetAdministrationShell:
        return model.AssetAdministrationShell(
            asset_information=model.AssetInformation(
                asset_kind=model.AssetKind.INSTANCE,
                global_asset_id=global_asset_id,
                specific_asset_id=specific_asset_ids,
            ),
            id_=id_,
            id_short=id_short,
        )

    def shells_for_filtering_store(self):
        store = model.DictIdentifiableStore()
        store.add(
            self._shell(
                "https://example.org/shell-alpha",
                "Alpha",
                "https://example.org/asset-alpha",
                [self._specific_asset_id("Serial", "111", "https://example.org/subject-alpha")],
            )
        )
        store.add(
            self._shell(
                "https://example.org/shell-beta",
                "Beta",
                "https://example.org/asset-beta",
                [
                    self._specific_asset_id("Serial", "222", "https://example.org/subject-beta"),
                    self._specific_asset_id("Batch", "xyz", "https://example.org/subject-beta"),
                ],
            )
        )
        store.add(self._shell("https://example.org/shell-gamma", "Alpha", "https://example.org/asset-alpha"))
        return store

    def _get_shell_ids(self, format_client: FormatClient, query: str) -> set:
        response = format_client.get(f"/shells?{query}")
        self.assert_ok(response)
        return {format_client.identifier(node) for node in format_client.parse_collection(response)}

    @with_json_client
    @with_xml_client
    def test_shells_get_filter_by_id_short(self, format_client: FormatClient):
        self.object_store.update(self.shells_for_filtering_store())

        ids = self._get_shell_ids(format_client, "idShort=Alpha")

        self.assertEqual(
            {"https://example.org/shell-alpha", "https://example.org/shell-gamma"}, ids
        )

    @with_json_client
    @with_xml_client
    def test_shells_get_filter_by_id_short_no_match(self, format_client: FormatClient):
        self.object_store.update(self.shells_for_filtering_store())

        ids = self._get_shell_ids(format_client, "idShort=Unknown")

        self.assertEqual(set(), ids)

    @with_json_client
    @with_xml_client
    def test_shells_get_filter_by_global_asset_id(self, format_client: FormatClient):
        self.object_store.update(self.shells_for_filtering_store())

        query = f"assetIds={_encode_global_asset_id('https://example.org/asset-alpha')}"
        ids = self._get_shell_ids(format_client, query)

        self.assertEqual(
            {"https://example.org/shell-alpha", "https://example.org/shell-gamma"}, ids
        )

    @with_json_client
    @with_xml_client
    def test_shells_get_filter_by_multiple_global_asset_ids_is_or(self, format_client: FormatClient):
        self.object_store.update(self.shells_for_filtering_store())

        query = "&".join(
            [
                f"assetIds={_encode_global_asset_id('https://example.org/asset-beta')}",
                f"assetIds={_encode_global_asset_id('https://example.org/nonexistent-asset')}",
            ]
        )
        ids = self._get_shell_ids(format_client, query)

        self.assertEqual({"https://example.org/shell-beta"}, ids)

    @with_json_client
    @with_xml_client
    def test_shells_get_filter_by_specific_asset_id(self, format_client: FormatClient):
        self.object_store.update(self.shells_for_filtering_store())
        specific_id = self._specific_asset_id("Serial", "222", "https://example.org/subject-beta")

        query = f"assetIds={_encode_specific_asset_id(specific_id)}"
        ids = self._get_shell_ids(format_client, query)

        self.assertEqual({"https://example.org/shell-beta"}, ids)

    @with_json_client
    @with_xml_client
    def test_shells_get_filter_by_multiple_specific_asset_ids_requires_all(self, format_client: FormatClient):
        self.object_store.update(self.shells_for_filtering_store())
        serial = self._specific_asset_id("Serial", "222", "https://example.org/subject-beta")
        batch = self._specific_asset_id("Batch", "xyz", "https://example.org/subject-beta")

        query = "&".join(
            [f"assetIds={_encode_specific_asset_id(serial)}", f"assetIds={_encode_specific_asset_id(batch)}"]
        )
        ids = self._get_shell_ids(format_client, query)

        self.assertEqual({"https://example.org/shell-beta"}, ids)

    @with_json_client
    @with_xml_client
    def test_shells_get_filter_by_specific_asset_ids_from_different_shells_matches_none(
        self, format_client: FormatClient
    ):
        self.object_store.update(self.shells_for_filtering_store())
        alpha_specific_id = self._specific_asset_id("Serial", "111", "https://example.org/subject-alpha")
        beta_specific_id = self._specific_asset_id("Serial", "222", "https://example.org/subject-beta")

        query = "&".join(
            [
                f"assetIds={_encode_specific_asset_id(alpha_specific_id)}",
                f"assetIds={_encode_specific_asset_id(beta_specific_id)}",
            ]
        )
        ids = self._get_shell_ids(format_client, query)

        self.assertEqual(set(), ids)

    @with_json_client
    @with_xml_client
    def test_shells_get_filter_by_specific_and_global_asset_id_is_and(self, format_client: FormatClient):
        # shell-beta has this specificAssetId, but not this globalAssetId (that's shell-alpha's) -- combining
        # both must AND the two conditions together, so neither shell matches.
        self.object_store.update(self.shells_for_filtering_store())
        beta_specific_id = self._specific_asset_id("Serial", "222", "https://example.org/subject-beta")

        query = "&".join(
            [
                f"assetIds={_encode_specific_asset_id(beta_specific_id)}",
                f"assetIds={_encode_global_asset_id('https://example.org/asset-alpha')}",
            ]
        )
        ids = self._get_shell_ids(format_client, query)

        self.assertEqual(set(), ids)

    @with_json_client
    @with_xml_client
    def test_shells_get_filter_by_id_short_and_asset_ids_is_and(self, format_client: FormatClient):
        # idShort=Alpha matches shell-alpha and shell-gamma, but only shell-alpha carries this specificAssetId.
        self.object_store.update(self.shells_for_filtering_store())
        alpha_specific_id = self._specific_asset_id("Serial", "111", "https://example.org/subject-alpha")

        query = f"idShort=Alpha&assetIds={_encode_specific_asset_id(alpha_specific_id)}"
        ids = self._get_shell_ids(format_client, query)

        self.assertEqual({"https://example.org/shell-alpha"}, ids)

    @with_json_client
    @with_xml_client
    def test_shells_get_filter_by_malformed_asset_id_returns_400(self, format_client: FormatClient):
        self.object_store.update(self.shells_for_filtering_store())
        malformed = base64.urlsafe_b64encode(json.dumps({"name": "globalAssetId"}).encode()).decode()

        response = format_client.get(f"/shells?assetIds={malformed}")

        self.assert_error(response, 400)

    # ------------------------------------------------------------------ POST /shells

    @with_json_client
    @with_xml_client
    def test_shells_post_success(self, format_client: FormatClient):
        example_shell = create_example_asset_administration_shell()

        response = format_client.post("/shells", obj=example_shell)

        self.assertEqual(201, response.status_code)
        self.assertIsNotNone(self.object_store.get(example_shell.id, None))

    @with_json_client
    @with_xml_client
    def test_shells_post_bad(self, format_client: FormatClient):
        example_shell = create_example_asset_administration_shell()
        example_shell.id = None  # type: ignore

        response = format_client.post("/shells", obj=example_shell)

        self.assert_error(response, 400)

    @with_json_client
    @with_xml_client
    def test_shells_post_conflict(self, format_client: FormatClient):
        example_shell = create_example_asset_administration_shell()
        self.object_store.add(example_shell)

        response = format_client.post("/shells", obj=example_shell)

        self.assert_error(response, 409)

    # ------------------------------------------------------------------ GET /shells/$reference

    @with_json_client
    @with_xml_client
    def test_shells_reference_get(self, format_client: FormatClient):
        self.object_store.update(self.two_shells_store())
        expected_keys = [[("AssetAdministrationShell", shell.id)] for shell in self.object_store]

        response = format_client.get("/shells/$reference")

        self.assert_ok(response)
        references = format_client.parse_collection(response)
        self.assertCountEqual(expected_keys, [format_client.reference_keys(reference) for reference in references])
        for reference in references:
            self.assertEqual("ModelReference", format_client.field(reference, "type"))

    @with_json_client
    @with_xml_client
    def test_shells_reference_get_empty(self, format_client: FormatClient):
        response = format_client.get("/shells/$reference")

        self.assert_ok(response)
        self.assertEqual([], format_client.parse_collection(response))

    @with_json_client
    @with_xml_client
    def test_shells_reference_get_supports_pagination(self, format_client: FormatClient):
        self.object_store.update(self.two_shells_store())

        pages = format_client.get_paginated("/shells/$reference", limit=1, max_pages=2)

        self.assertEqual([1, 1], [len(page) for page in pages])
        self.assertEqual(
            {shell.id for shell in self.object_store},
            {format_client.reference_target(reference) for page in pages for reference in page},
        )

    @with_json_client
    @with_xml_client
    def test_shells_reference_get_filter_by_id_short(self, format_client: FormatClient):
        self.object_store.update(self.shells_for_filtering_store())

        response = format_client.get("/shells/$reference?idShort=Beta")

        self.assert_ok(response)
        self.assertEqual(
            ["https://example.org/shell-beta"],
            [format_client.reference_target(reference) for reference in format_client.parse_collection(response)],
        )

    @with_json_client
    @with_xml_client
    def test_shells_reference_get_filter_by_asset_id(self, format_client: FormatClient):
        self.object_store.update(self.shells_for_filtering_store())
        asset_id = _encode_global_asset_id("https://example.org/asset-beta")

        response = format_client.get(f"/shells/$reference?assetIds={asset_id}")

        self.assert_ok(response)
        self.assertEqual(
            ["https://example.org/shell-beta"],
            [format_client.reference_target(reference) for reference in format_client.parse_collection(response)],
        )

    @with_json_client
    @with_xml_client
    def test_shells_reference_get_rejects_level(self, format_client: FormatClient):
        self.object_store.update(self.two_shells_store())

        for level in ("deep", "invalid"):
            with self.subTest(level=level):
                self.assert_error(format_client.get(f"/shells/$reference?level={level}"), 400)

    @with_json_client
    @with_xml_client
    def test_shells_reference_get_rejects_extent_with_blob_value(self, format_client: FormatClient):
        self.object_store.update(self.two_shells_store())

        response = format_client.get("/shells/$reference?extent=WithBLOBValue")

        self.assert_error(response, 400)

    # ------------------------------------------------------------------ GET /shells/<aas_id>

    @with_json_client
    @with_xml_client
    def test_shell_get_success(self, format_client: FormatClient):
        self.object_store.update(self.two_shells_store())
        example_shell = next(iter(self.object_store))

        response = format_client.get(f"/shells/{base64url_encode(example_shell.id)}")

        self.assert_ok(response)
        self.assertEqual(example_shell.id, format_client.identifier(format_client.parse_object(response)))

    @with_json_client
    @with_xml_client
    def test_shell_get_not_found(self, format_client: FormatClient):
        response = format_client.get(f"/shells/{base64url_encode('https://example.org/unknown')}")

        self.assert_error(response, 404)

    @with_json_client
    @with_xml_client
    def test_shell_get_rejects_level(self, format_client: FormatClient):
        example_shell = create_example_asset_administration_shell()
        self.object_store.add(example_shell)

        response = format_client.get(f"/shells/{base64url_encode(example_shell.id)}?level=core")

        self.assert_error(response, 400)

    # ------------------------------------------------------------------ GET /shells/<aas_id>/$reference

    @with_json_client
    @with_xml_client
    def test_shell_reference_get(self, format_client: FormatClient):
        self.object_store.update(self.two_shells_store())
        example_shell = next(iter(self.object_store))

        response = format_client.get(f"/shells/{base64url_encode(example_shell.id)}/$reference")

        self.assert_ok(response)
        reference = format_client.parse_object(response)
        self.assertEqual("ModelReference", format_client.field(reference, "type"))
        self.assertEqual([("AssetAdministrationShell", example_shell.id)], format_client.reference_keys(reference))

    @with_json_client
    @with_xml_client
    def test_shell_reference_get_rejects_level(self, format_client: FormatClient):
        example_shell = create_example_asset_administration_shell()
        self.object_store.add(example_shell)

        for level in ("deep", "invalid"):
            with self.subTest(level=level):
                self.assert_error(
                    format_client.get(f"/shells/{base64url_encode(example_shell.id)}/$reference?level={level}"), 400
                )

    @with_json_client
    @with_xml_client
    def test_shell_reference_get_rejects_extent_with_blob_value(self, format_client: FormatClient):
        example_shell = create_example_asset_administration_shell()
        self.object_store.add(example_shell)

        response = format_client.get(f"/shells/{base64url_encode(example_shell.id)}/$reference?extent=WithBLOBValue")

        self.assert_error(response, 400)

    @with_json_client
    @with_xml_client
    def test_shell_reference_get_not_found(self, format_client: FormatClient):
        response = format_client.get(f"/shells/{base64url_encode('https://example.org/unknown')}/$reference")

        self.assert_error(response, 404)

    # ------------------------------------------------------------------ PUT /shells/<aas_id>

    @with_json_client
    @with_xml_client
    def test_shell_put_success(self, format_client: FormatClient):
        self.object_store.add(create_example_asset_administration_shell())
        updated_shell = create_example_asset_administration_shell()
        updated_shell.id_short = "UpdatedIdShort"

        response = format_client.put(f"/shells/{base64url_encode(updated_shell.id)}", obj=updated_shell)

        self.assertEqual(204, response.status_code)
        retrieved_shell = self.object_store.get(updated_shell.id, None)
        self.assertIsInstance(retrieved_shell, model.AssetAdministrationShell)
        assert isinstance(retrieved_shell, model.AssetAdministrationShell)  # make mypy happy
        self.assertEqual("UpdatedIdShort", retrieved_shell.id_short)

    @with_json_client
    @with_xml_client
    def test_shell_put_creates_when_absent(self, format_client: FormatClient):
        new_shell = create_example_asset_administration_shell()

        response = format_client.put(f"/shells/{base64url_encode(new_shell.id)}", obj=new_shell)

        self.assertEqual(201, response.status_code)
        self.assertTrue(response.headers["Location"].endswith(f"/shells/{base64url_encode(new_shell.id)}"))
        self.assertEqual(new_shell.id, format_client.identifier(format_client.parse_object(response)))
        self.assertIsInstance(self.object_store.get(new_shell.id), model.AssetAdministrationShell)

    @with_json_client
    @with_xml_client
    def test_shell_put_id_mismatch_returns_400(self, format_client: FormatClient):
        self.object_store.add(create_example_asset_administration_shell())
        updated_shell = create_example_asset_administration_shell()
        old_id = updated_shell.id
        updated_shell.id = "https://example.org/Test_AssetAdministrationShell_Other"
        updated_shell.id_short = "UpdatedIdShort"

        response = format_client.put(f"/shells/{base64url_encode(old_id)}", obj=updated_shell)

        self.assert_error(response, 400)
        retrieved_shell = self.object_store.get(old_id)
        assert isinstance(retrieved_shell, model.AssetAdministrationShell)  # make mypy happy
        self.assertEqual(old_id, retrieved_shell.id)
        self.assertNotEqual("UpdatedIdShort", retrieved_shell.id_short)
        self.assertIsNone(self.object_store.get(updated_shell.id))

    @with_json_client
    @with_xml_client
    def test_shell_put_id_mismatch_when_absent_returns_400(self, format_client: FormatClient):
        new_shell = create_example_asset_administration_shell()

        response = format_client.put(
            f"/shells/{base64url_encode('https://example.org/unknown')}", obj=new_shell
        )

        self.assert_error(response, 400)
        self.assertEqual(0, len(self.object_store))

    @with_json_client
    @with_xml_client
    def test_shell_put_id_of_other_type_returns_409(self, format_client: FormatClient):
        submodel = create_example_submodel()
        self.object_store.add(submodel)
        new_shell = create_example_asset_administration_shell()
        new_shell.id = submodel.id

        response = format_client.put(f"/shells/{base64url_encode(submodel.id)}", obj=new_shell)

        self.assert_error(response, 409)
        self.assertIs(submodel, self.object_store.get(submodel.id))

    # ------------------------------------------------------------------ DELETE /shells/<aas_id>

    @with_json_client
    @with_xml_client
    def test_shell_delete_success(self, format_client: FormatClient):
        example_shell = create_example_asset_administration_shell()
        self.object_store.add(example_shell)

        response = format_client.delete(f"/shells/{base64url_encode(example_shell.id)}")

        self.assertEqual(204, response.status_code)
        self.assertIsNone(self.object_store.get(example_shell.id, None))

    @with_json_client
    @with_xml_client
    def test_shell_delete_not_found(self, format_client: FormatClient):
        response = format_client.delete(f"/shells/{base64url_encode('https://example.org/unknown')}")

        self.assert_error(response, 404)

    # ------------------------------------------------------------------ GET /shells/<aas_id>/asset-information

    @with_json_client
    @with_xml_client
    def test_shell_asset_information_get(self, format_client: FormatClient):
        example_shell = create_example_asset_administration_shell()
        self.object_store.add(example_shell)

        response = format_client.get(f"/shells/{base64url_encode(example_shell.id)}/asset-information")

        self.assert_ok(response)
        self.assertEqual(
            example_shell.asset_information.global_asset_id,
            format_client.field(format_client.parse_object(response), "globalAssetId"),
        )

    @with_json_client
    @with_xml_client
    def test_shell_asset_information_get_rejects_level(self, format_client: FormatClient):
        example_shell = create_example_asset_administration_shell()
        self.object_store.add(example_shell)

        response = format_client.get(f"/shells/{base64url_encode(example_shell.id)}/asset-information?level=core")

        self.assert_error(response, 400)

    # ------------------------------------------------------------------ PUT /shells/<aas_id>/asset-information

    @with_json_client
    @with_xml_client
    def test_shell_asset_information_put(self, format_client: FormatClient):
        example_shell = create_example_asset_administration_shell()
        self.object_store.add(example_shell)
        new_asset_information = model.AssetInformation(
            asset_kind=model.AssetKind.INSTANCE,
            global_asset_id="http://example.org/changed_asset",
        )

        response = format_client.put(
            f"/shells/{base64url_encode(example_shell.id)}/asset-information",
            obj=new_asset_information,
        )

        self.assertEqual(204, response.status_code)
        retrieved_shell = self.object_store.get(example_shell.id)
        self.assertIsInstance(retrieved_shell, model.AssetAdministrationShell)
        assert isinstance(retrieved_shell, model.AssetAdministrationShell)  # make mypy happy
        self.assertEqual(
            "http://example.org/changed_asset",
            retrieved_shell.asset_information.global_asset_id,
        )

    # ------------------------------------------------------------------ /shells/<aas_id>/asset-information/thumbnail

    def _shell_with_thumbnail(self, path: str = "/thumbnail.png") -> model.AssetAdministrationShell:
        shell = create_example_asset_administration_shell()
        shell.asset_information.default_thumbnail = (
            model.Resource(path, "image/png") if path else None
        )
        self.object_store.add(shell)
        return shell

    def _stored_shell(self, shell_id: str) -> model.AssetAdministrationShell:
        shell = self.object_store.get(shell_id)
        assert isinstance(shell, model.AssetAdministrationShell)
        return shell

    @staticmethod
    def thumbnail_path(shell: model.AssetAdministrationShell) -> str:
        return f"/shells/{base64url_encode(shell.id)}/asset-information/thumbnail"

    def test_shell_thumbnail_get(self):
        shell = self._shell_with_thumbnail()
        self.file_store.write_file.side_effect = lambda name, stream: stream.write(b"png-bytes")

        response = self.client.get(self.thumbnail_path(shell))

        self.assertEqual(200, response.status_code)
        self.assertEqual("image/png", response.content_type)
        self.assertEqual(b"png-bytes", response.data)
        self.file_store.write_file.assert_called_once_with("/thumbnail.png", mock.ANY)

    def test_shell_thumbnail_get_without_thumbnail_returns_404(self):
        shell = self._shell_with_thumbnail(path="")

        self.assert_error(self.client.get(self.thumbnail_path(shell)), 404)

    def test_shell_thumbnail_get_external_thumbnail_returns_400(self):
        shell = self._shell_with_thumbnail(path="https://example.org/thumbnail.png")

        self.assert_error(self.client.get(self.thumbnail_path(shell)), 400)

    def test_shell_thumbnail_get_missing_file_returns_404(self):
        shell = self._shell_with_thumbnail()
        self.file_store.write_file.side_effect = KeyError

        self.assert_error(self.client.get(self.thumbnail_path(shell)), 404)

    def test_shell_thumbnail_get_unknown_shell_returns_404(self):
        response = self.client.get(
            f"/shells/{base64url_encode('https://example.org/unknown')}/asset-information/thumbnail"
        )

        self.assert_error(response, 404)

    def test_shell_thumbnail_put_success(self):
        shell = self._shell_with_thumbnail(path="")
        self.file_store.add_file.return_value = "/thumbnail.png"

        response = self.client.put(
            self.thumbnail_path(shell),
            data={"fileName": "/thumbnail.png", "file": (io.BytesIO(b"png-bytes"), "thumbnail.png", "image/png")},
            content_type="multipart/form-data",
        )

        self.assertEqual(204, response.status_code)
        self.file_store.add_file.assert_called_once_with("/thumbnail.png", mock.ANY, "image/png")
        thumbnail = self._stored_shell(shell.id).asset_information.default_thumbnail
        assert thumbnail is not None
        self.assertEqual("/thumbnail.png", thumbnail.path)
        self.assertEqual("image/png", thumbnail.content_type)

    def test_shell_thumbnail_put_replaces_the_previous_file(self):
        shell = self._shell_with_thumbnail(path="/old.png")
        self.file_store.add_file.return_value = "/new.png"

        response = self.client.put(
            self.thumbnail_path(shell),
            data={"fileName": "/new.png", "file": (io.BytesIO(b"png-bytes"), "new.png", "image/png")},
            content_type="multipart/form-data",
        )

        self.assertEqual(204, response.status_code)
        self.file_store.delete_file.assert_called_once_with("/old.png")
        thumbnail = self._stored_shell(shell.id).asset_information.default_thumbnail
        assert thumbnail is not None
        self.assertEqual("/new.png", thumbnail.path)

    def test_shell_thumbnail_put_without_content_type_stores_none(self):
        # A multipart part without a Content-Type header, as some clients send it
        shell = self._shell_with_thumbnail(path="/old.png")
        self.file_store.add_file.return_value = "/thumbnail.png"
        body = (
            b"--boundary\r\n"
            b'Content-Disposition: form-data; name="fileName"\r\n\r\n'
            b"/thumbnail.png\r\n"
            b"--boundary\r\n"
            b'Content-Disposition: form-data; name="file"; filename="thumbnail.png"\r\n\r\n'
            b"png-bytes\r\n"
            b"--boundary--\r\n"
        )

        response = self.client.put(
            self.thumbnail_path(shell), data=body, content_type="multipart/form-data; boundary=boundary"
        )

        self.assertEqual(204, response.status_code)
        thumbnail = self._stored_shell(shell.id).asset_information.default_thumbnail
        assert thumbnail is not None
        self.assertEqual("/thumbnail.png", thumbnail.path)
        self.assertIsNone(thumbnail.content_type)
        self.file_store.add_file.assert_called_once_with("/thumbnail.png", mock.ANY, "application/octet-stream")

    def test_shell_thumbnail_put_invalid_file_name_keeps_the_previous_thumbnail(self):
        # Longer than the 2048 characters a PathType may have
        shell = self._shell_with_thumbnail(path="/old.png")
        file_name = "/" + "a" * 2048

        response = self.client.put(
            self.thumbnail_path(shell),
            data={"fileName": file_name, "file": (io.BytesIO(b"png-bytes"), "new.png", "image/png")},
            content_type="multipart/form-data",
        )

        self.assert_error(response, 400)
        self.file_store.add_file.assert_not_called()
        self.file_store.delete_file.assert_not_called()
        thumbnail = self._stored_shell(shell.id).asset_information.default_thumbnail
        assert thumbnail is not None
        self.assertEqual("/old.png", thumbnail.path)

    def test_shell_thumbnail_put_missing_file_name_returns_400(self):
        shell = self._shell_with_thumbnail(path="")

        response = self.client.put(
            self.thumbnail_path(shell),
            data={"file": (io.BytesIO(b"png-bytes"), "thumbnail.png", "image/png")},
            content_type="multipart/form-data",
        )

        self.assert_error(response, 400)

    def test_shell_thumbnail_put_relative_file_name_returns_400(self):
        shell = self._shell_with_thumbnail(path="")

        response = self.client.put(
            self.thumbnail_path(shell),
            data={"fileName": "thumbnail.png", "file": (io.BytesIO(b"png-bytes"), "thumbnail.png", "image/png")},
            content_type="multipart/form-data",
        )

        self.assert_error(response, 400)

    def test_shell_thumbnail_put_missing_file_returns_400(self):
        shell = self._shell_with_thumbnail(path="")

        response = self.client.put(
            self.thumbnail_path(shell), data={"fileName": "/thumbnail.png"}, content_type="multipart/form-data"
        )

        self.assert_error(response, 400)

    def test_shell_thumbnail_delete(self):
        shell = self._shell_with_thumbnail()

        response = self.client.delete(self.thumbnail_path(shell))

        self.assertEqual(204, response.status_code)
        self.file_store.delete_file.assert_called_once_with("/thumbnail.png")
        self.assertIsNone(self._stored_shell(shell.id).asset_information.default_thumbnail)

    def test_shell_thumbnail_delete_without_thumbnail_returns_404(self):
        shell = self._shell_with_thumbnail(path="")

        self.assert_error(self.client.delete(self.thumbnail_path(shell)), 404)

    def test_shell_thumbnail_delete_external_thumbnail_returns_400(self):
        shell = self._shell_with_thumbnail(path="https://example.org/thumbnail.png")

        self.assert_error(self.client.delete(self.thumbnail_path(shell)), 400)
        self.file_store.delete_file.assert_not_called()

    # ------------------------------------------------------------------ GET /shells/<aas_id>/submodel-refs

    @with_json_client
    @with_xml_client
    def test_shell_submodel_refs_get(self, format_client: FormatClient):
        example_shell = create_example_asset_administration_shell()
        self.object_store.add(example_shell)

        response = format_client.get(f"/shells/{base64url_encode(example_shell.id)}/submodel-refs")

        self.assert_ok(response)
        references = format_client.parse_collection(response)
        self.assertEqual(1, len(references))
        self.assertEqual(
            "https://example.org/Test_Submodel_Missing", format_client.reference_target(references[0])
        )

    @with_json_client
    @with_xml_client
    def test_shell_submodel_refs_get_supports_pagination(self, format_client: FormatClient):
        example_shell = create_example_asset_administration_shell()
        example_shell.submodel.add(
            model.ModelReference(
                (model.Key(model.KeyTypes.SUBMODEL, "https://example.org/Second_Submodel_Ref"),), model.Submodel
            )
        )
        self.object_store.add(example_shell)

        pages = format_client.get_paginated(
            f"/shells/{base64url_encode(example_shell.id)}/submodel-refs", limit=1, max_pages=2
        )

        self.assertEqual([1, 1], [len(page) for page in pages])

    @with_json_client
    @with_xml_client
    def test_shell_submodel_refs_get_rejects_level(self, format_client: FormatClient):
        example_shell = create_example_asset_administration_shell()
        self.object_store.add(example_shell)

        response = format_client.get(f"/shells/{base64url_encode(example_shell.id)}/submodel-refs?level=core")

        self.assert_error(response, 400)

    # ------------------------------------------------------------------ POST /shells/<aas_id>/submodel-refs

    @with_json_client
    @with_xml_client
    def test_shell_submodel_refs_post_success(self, format_client: FormatClient):
        example_shell = create_example_asset_administration_shell()
        self.object_store.add(example_shell)
        new_ref = model.ModelReference(
            (model.Key(model.KeyTypes.SUBMODEL, "https://example.org/NewSubmodel"),), model.Submodel
        )

        response = format_client.post(f"/shells/{base64url_encode(example_shell.id)}/submodel-refs", obj=new_ref)

        self.assertEqual(201, response.status_code)
        retrieved_shell = self.object_store.get(example_shell.id)
        self.assertIsInstance(retrieved_shell, model.AssetAdministrationShell)
        assert isinstance(retrieved_shell, model.AssetAdministrationShell)  # make mypy happy
        identifiers = {ref.get_identifier() for ref in retrieved_shell.submodel}
        self.assertIn("https://example.org/NewSubmodel", identifiers)

    @with_json_client
    @with_xml_client
    def test_shell_submodel_refs_post_conflict(self, format_client: FormatClient):
        example_shell = create_example_asset_administration_shell()
        self.object_store.add(example_shell)
        existing_ref = model.ModelReference(
            (model.Key(model.KeyTypes.SUBMODEL, "https://example.org/Test_Submodel_Missing"),), model.Submodel
        )

        response = format_client.post(
            f"/shells/{base64url_encode(example_shell.id)}/submodel-refs", obj=existing_ref
        )

        self.assert_error(response, 409)

    # ------------------------------------------------------------------ DELETE /shells/<aas_id>/submodel-refs/<sm_id>

    @with_json_client
    @with_xml_client
    def test_shell_submodel_refs_delete_success(self, format_client: FormatClient):
        example_shell = create_example_asset_administration_shell()
        self.object_store.add(example_shell)
        submodel_id = "https://example.org/Test_Submodel_Missing"

        response = format_client.delete(
            f"/shells/{base64url_encode(example_shell.id)}/submodel-refs/{base64url_encode(submodel_id)}"
        )

        self.assertEqual(204, response.status_code)
        retrieved_shell = self.object_store.get(example_shell.id)
        self.assertIsInstance(retrieved_shell, model.AssetAdministrationShell)
        assert isinstance(retrieved_shell, model.AssetAdministrationShell)  # make mypy happy
        self.assertEqual(0, len(list(retrieved_shell.submodel)))

    @with_json_client
    @with_xml_client
    def test_shell_submodel_refs_delete_not_found(self, format_client: FormatClient):
        example_shell = create_example_asset_administration_shell()
        self.object_store.add(example_shell)

        response = format_client.delete(
            f"/shells/{base64url_encode(example_shell.id)}/submodel-refs/"
            f"{base64url_encode('https://example.org/unknown')}"
        )

        self.assert_error(response, 404)

    # ------------------------------------------------------------------ PUT /shells/<aas_id>/submodels/<sm_id>

    @with_json_client
    @with_xml_client
    def test_shell_submodel_refs_submodel_put(self, format_client: FormatClient):
        example_shell = create_example_asset_administration_shell()
        self.object_store.add(example_shell)
        self.object_store.add(create_example_submodel())
        updated_submodel = create_example_submodel()
        updated_submodel.id_short = "UpdatedSubmodel"

        response = format_client.put(
            f"/shells/{base64url_encode(example_shell.id)}/submodels/{base64url_encode(updated_submodel.id)}",
            obj=updated_submodel,
        )

        self.assertEqual(204, response.status_code)
        retrieved_sm = self.object_store.get(updated_submodel.id)
        self.assertIsInstance(retrieved_sm, model.Submodel)
        assert isinstance(retrieved_sm, model.Submodel)  # make mypy happy
        self.assertEqual("UpdatedSubmodel", retrieved_sm.id_short)

    @with_json_client
    @with_xml_client
    def test_shell_submodel_refs_submodel_put_id_mismatch_returns_400(self, format_client: FormatClient):
        example_shell = create_example_asset_administration_shell()
        self.object_store.add(example_shell)
        example_submodel = create_example_submodel()
        self.object_store.add(example_submodel)
        updated_submodel = create_example_submodel()
        updated_submodel.id = "https://example.org/Test_Submodel_Updated"
        updated_submodel.id_short = "UpdatedSubmodel"

        response = format_client.put(
            f"/shells/{base64url_encode(example_shell.id)}/submodels/{base64url_encode(example_submodel.id)}",
            obj=updated_submodel,
        )

        self.assert_error(response, 400)
        self.assertEqual(create_example_submodel().id, example_submodel.id)
        self.assertNotEqual("UpdatedSubmodel", example_submodel.id_short)
        self.assertIs(example_submodel, self.object_store.get(example_submodel.id))
        self.assertIsNone(self.object_store.get(updated_submodel.id))
        self.assertIn(model.ModelReference.from_referable(example_submodel), example_shell.submodel)

    # ------------------------------------------------------------------ DELETE /shells/<aas_id>/submodels/<sm_id>

    @with_json_client
    @with_xml_client
    def test_shell_submodel_refs_submodel_delete(self, format_client: FormatClient):
        example_shell = create_example_asset_administration_shell()
        self.object_store.add(example_shell)
        example_submodel = create_example_submodel()
        self.object_store.add(example_submodel)

        response = format_client.delete(
            f"/shells/{base64url_encode(example_shell.id)}/submodels/{base64url_encode(example_submodel.id)}"
        )

        self.assertEqual(204, response.status_code)
        self.assertIsNone(self.object_store.get(example_submodel.id, None))
        retrieved_shell = self.object_store.get(example_shell.id)
        self.assertIsInstance(retrieved_shell, model.AssetAdministrationShell)
        assert isinstance(retrieved_shell, model.AssetAdministrationShell)  # make mypy happy
        self.assertEqual(0, len(list(retrieved_shell.submodel)))

    # ------------------------------------------------------------------ /shells/<aas_id>/submodels/<sm_id> redirect

    @with_json_client
    @with_xml_client
    def test_shell_submodel_refs_submodel_redirect(self, format_client: FormatClient):
        example_shell = create_example_asset_administration_shell()
        self.object_store.add(example_shell)
        submodel_id = "https://example.org/Test_Submodel_Missing"

        response = format_client.get(
            f"/shells/{base64url_encode(example_shell.id)}/submodels/{base64url_encode(submodel_id)}"
        )

        self.assertEqual(307, response.status_code)
        self.assertIn(f"/submodels/{base64url_encode(submodel_id)}", response.headers["Location"])

    @with_json_client
    @with_xml_client
    def test_shell_submodel_refs_submodel_redirect_with_path(self, format_client: FormatClient):
        example_shell = create_example_asset_administration_shell()
        self.object_store.add(example_shell)
        submodel_id = "https://example.org/Test_Submodel_Missing"

        response = format_client.get(
            f"/shells/{base64url_encode(example_shell.id)}/submodels/{base64url_encode(submodel_id)}"
            f"/submodel-elements"
        )

        self.assertEqual(307, response.status_code)
        self.assertTrue(response.headers["Location"].endswith("/submodel-elements"))
