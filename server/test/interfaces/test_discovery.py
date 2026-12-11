# Copyright (c) 2026 the Eclipse BaSyx Authors
#
# This program and the accompanying materials are made available under the terms of the MIT License, available in
# the LICENSE file of this project.
#
# SPDX-License-Identifier: MIT

"""
Endpoint tests for :class:`~app.interfaces.discovery.DiscoveryAPI`.

The routes follow the *Discovery Service Specification* (SSP-001, "full" profile) from ``aas-specs-api``.

Requests and responses go through the shared :class:`~..format_utils.JsonFormatClient` (as in
``test/interfaces/repository/test_shells.py``). ``GET /lookup/shells/{aasIdentifier}`` returns
AAS model objects (``SpecificAssetId``), so it is additionally run against the XML
:class:`~..format_utils.FormatClient`. ``POST /lookup/shells/{aasIdentifier}`` also returns
``SpecificAssetId`` objects but is tested with JSON only; every other route returns plain strings / JSON
objects that the SDK XML serializer cannot render, so those are JSON only.
"""

import json
import os
import tempfile
import unittest
from typing import List, Tuple

from app.interfaces.discovery import DiscoveryAPI, DiscoveryStore
from app.util.converters import base64url_encode
from basyx.aas.model import SpecificAssetId
from werkzeug.test import Client

from .format_utils import (
    AssertResponseMixin,
    FormatClient,
    JsonFormatClient,
    inject_format_clients,
    with_json_client,
    with_xml_client,
)


def _b64url_json(payload: object) -> str:
    return base64url_encode(json.dumps(payload))


class DiscoveryEndpointTestBase(AssertResponseMixin):
    AAS_ID = "https://example.org/aas/1"
    AAS_ID_2 = "https://example.org/aas/2"
    UNKNOWN_ID = "https://example.org/unknown"

    store: DiscoveryStore
    discovery_server: DiscoveryAPI
    client: Client
    format_client: JsonFormatClient

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.store = DiscoveryStore()
        cls.discovery_server = DiscoveryAPI(cls.store, base_path="")
        cls.client = Client(cls.discovery_server)
        cls.format_client = JsonFormatClient(cls.client)

    def setUp(self) -> None:
        self.store.aas_id_to_asset_ids.clear()
        self.store.asset_id_to_aas_ids.clear()

    # ------------------------------------------------------------------ helpers

    def register(self, aas_id: str, asset_ids: List[Tuple[str, str]]) -> None:
        assets: list[SpecificAssetId] = [SpecificAssetId(name, value) for name, value in asset_ids]
        self.store.add_specific_asset_ids_to_aas(aas_id, assets)


# ====================================================================== /description


class DiscoveryServiceDescriptionTest(DiscoveryEndpointTestBase):

    def test_description_ok(self) -> None:
        response = self.format_client.get("/description")

        self.assert_ok(response)
        profiles = self.format_client.parse_object(response)["profiles"]
        self.assertIn("https://admin-shell.io/aas/API/3/1/DiscoveryServiceSpecification/SSP-001", profiles)
        self.assertIn("https://admin-shell.io/aas/API/3/1/DiscoveryServiceSpecification/SSP-002", profiles)


# ====================================================================== POST /lookup/shellsByAssetLink


class SearchShellsByAssetLinkEndpointTest(DiscoveryEndpointTestBase):

    def test_search_match(self) -> None:
        self.register(self.AAS_ID, [("serial", "123")])

        response = self.format_client.post("/lookup/shellsByAssetLink", obj=[{"name": "serial", "value": "123"}])

        self.assert_ok(response)
        self.assertEqual([self.AAS_ID], self.format_client.parse_collection(response))

    def test_search_no_match_returns_empty(self) -> None:
        self.register(self.AAS_ID, [("serial", "123")])

        response = self.format_client.post(
            "/lookup/shellsByAssetLink", obj=[{"name": "serial", "value": "does-not-exist"}]
        )

        self.assert_ok(response)
        self.assertEqual([], self.format_client.parse_collection(response))

    def test_search_empty_body_returns_empty(self) -> None:
        self.register(self.AAS_ID, [("serial", "123")])

        response = self.format_client.post("/lookup/shellsByAssetLink", obj=[])

        self.assert_ok(response)
        self.assertEqual([], self.format_client.parse_collection(response))

    def test_search_multiple_links_unions_results(self) -> None:
        self.register(self.AAS_ID, [("serial", "1")])
        self.register(self.AAS_ID_2, [("serial", "2")])

        response = self.format_client.post(
            "/lookup/shellsByAssetLink",
            obj=[{"name": "serial", "value": "1"}, {"name": "serial", "value": "2"}],
        )

        self.assert_ok(response)
        self.assertEqual({self.AAS_ID, self.AAS_ID_2}, set(self.format_client.parse_collection(response)))

    def test_search_supports_pagination(self) -> None:
        self.register(self.AAS_ID, [("serial", "1")])
        self.register(self.AAS_ID_2, [("serial", "1")])

        response = self.format_client.post("/lookup/shellsByAssetLink?limit=1", obj=[{"name": "serial", "value": "1"}])

        self.assert_ok(response)
        self.assertEqual(1, len(self.format_client.parse_collection(response)))
        self.assertIsNotNone(self.format_client.next_cursor(response))

    def test_search_malformed_json_returns_400(self) -> None:
        response = self.format_client.post(
            "/lookup/shellsByAssetLink", data=b"{not json", content_type="application/json"
        )

        self.assert_error(response, 400)

    def test_search_asset_link_missing_value_returns_400(self) -> None:
        self.assert_error(self.format_client.post("/lookup/shellsByAssetLink", obj=[{"name": "serial"}]), 400)


# ====================================================================== GET /lookup/shells (deprecated)


class GetShellsByAssetLinkQueryEndpointTest(DiscoveryEndpointTestBase):
    """The deprecated ``GET /lookup/shells?assetIds=...`` route (kept for BaSyx UI interoperability)."""

    def test_query_match(self) -> None:
        self.register(self.AAS_ID, [("serial", "123")])

        response = self.format_client.get(f"/lookup/shells?assetIds={_b64url_json({'name': 'serial', 'value': '123'})}")

        self.assert_ok(response)
        self.assertEqual([self.AAS_ID], self.format_client.parse_collection(response))

    def test_query_accepts_list_payload(self) -> None:
        self.register(self.AAS_ID, [("serial", "123")])

        response = self.format_client.get(
            f"/lookup/shells?assetIds={_b64url_json([{'name': 'serial', 'value': '123'}])}"
        )

        self.assert_ok(response)
        self.assertEqual([self.AAS_ID], self.format_client.parse_collection(response))

    def test_query_missing_parameter_returns_400(self) -> None:
        self.assert_error(self.format_client.get("/lookup/shells"), 400)

    def test_query_invalid_base64_returns_400(self) -> None:
        self.assert_error(self.format_client.get("/lookup/shells?assetIds=not-base64!!!"), 400)

    def test_query_decoded_value_not_json_returns_400(self) -> None:
        self.assert_error(self.format_client.get(f"/lookup/shells?assetIds={base64url_encode('not json')}"), 400)

    def test_query_payload_not_object_or_list_returns_400(self) -> None:
        self.assert_error(self.format_client.get(f"/lookup/shells?assetIds={_b64url_json(123)}"), 400)

    def test_query_payload_item_not_object_returns_400(self) -> None:
        self.assert_error(self.format_client.get(f"/lookup/shells?assetIds={_b64url_json([1, 2])}"), 400)


# ====================================================================== /lookup/shells/{aasIdentifier}


@inject_format_clients
class AssetLinksByIdEndpointTest(DiscoveryEndpointTestBase):
    """Tests for GET/POST/DELETE on ``/lookup/shells/{aasIdentifier}``."""

    # ------------------------------------------------------------------ GET (returns SpecificAssetId objects)

    @with_json_client
    @with_xml_client
    def test_get_returns_stored_asset_ids(self, format_client: FormatClient) -> None:
        self.register(self.AAS_ID, [("serial", "123"), ("globalAssetId", "https://example.org/asset/1")])

        response = format_client.get(f"/lookup/shells/{base64url_encode(self.AAS_ID)}")

        self.assertEqual(200, response.status_code, msg=response.get_data(as_text=True))
        pairs = {
            (format_client.field(node, "name"), format_client.field(node, "value"))
            for node in format_client.parse_collection(response)
        }
        self.assertEqual({("serial", "123"), ("globalAssetId", "https://example.org/asset/1")}, pairs)

    @with_json_client
    @with_xml_client
    def test_get_unknown_aas_returns_404(self, format_client: FormatClient) -> None:
        self.assert_error(format_client.get(f"/lookup/shells/{base64url_encode(self.UNKNOWN_ID)}"), 404)

    # ------------------------------------------------------------------ POST

    def test_post_creates_asset_links(self) -> None:
        response = self.format_client.post(
            f"/lookup/shells/{base64url_encode(self.AAS_ID)}",
            obj=[{"name": "serial", "value": "123"}],
        )

        self.assertEqual(201, response.status_code, msg=response.get_data(as_text=True))
        self.assertEqual(
            [("serial", "123")], [(a["name"], a["value"]) for a in self.format_client.parse_collection(response)]
        )
        self.assertEqual(
            [self.AAS_ID],
            self.format_client.parse_collection(
                self.format_client.post("/lookup/shellsByAssetLink", obj=[{"name": "serial", "value": "123"}])
            ),
        )

    def test_post_accepts_single_object_body(self) -> None:
        response = self.format_client.post(
            f"/lookup/shells/{base64url_encode(self.AAS_ID)}", obj={"name": "serial", "value": "123"}
        )

        self.assertEqual(201, response.status_code, msg=response.get_data(as_text=True))
        self.assertEqual(
            [("serial", "123")],
            [(a["name"], a["value"]) for a in self.format_client.parse_collection(response)],
        )

    def test_post_replaces_existing_asset_links(self) -> None:
        # Spec: PostAllAssetLinksById "Creates or replaces all asset links associated to the
        # Asset Administration Shell". Prior links must be dropped, not merged.
        self.register(self.AAS_ID, [("serial", "123")])

        response = self.format_client.post(
            f"/lookup/shells/{base64url_encode(self.AAS_ID)}", obj=[{"name": "batch", "value": "xyz"}]
        )

        self.assertEqual(201, response.status_code, msg=response.get_data(as_text=True))
        stored = {(a["name"], a["value"]) for a in self.format_client.parse_collection(response)}
        self.assertEqual({("batch", "xyz")}, stored)
        self.assertEqual(
            [],
            self.format_client.parse_collection(
                self.format_client.post("/lookup/shellsByAssetLink", obj=[{"name": "serial", "value": "123"}])
            ),
        )

    def test_post_malformed_json_returns_400(self) -> None:
        response = self.format_client.post(
            f"/lookup/shells/{base64url_encode(self.AAS_ID)}", data=b"{not json", content_type="application/json"
        )

        self.assert_error(response, 400)

    def test_post_empty_list_returns_400(self) -> None:
        self.register(self.AAS_ID, [("serial", "123")])

        self.assert_error(self.format_client.post(f"/lookup/shells/{base64url_encode(self.AAS_ID)}", obj=[]), 400)
        self.assertEqual(
            [("serial", "123")],
            [
                (a["name"], a["value"])
                for a in self.format_client.parse_collection(
                    self.format_client.get(f"/lookup/shells/{base64url_encode(self.AAS_ID)}")
                )
            ],
        )

    # ------------------------------------------------------------------ DELETE

    def test_delete_removes_asset_links(self) -> None:
        self.register(self.AAS_ID, [("serial", "123")])

        response = self.format_client.delete(f"/lookup/shells/{base64url_encode(self.AAS_ID)}")

        self.assertEqual(204, response.status_code, msg=response.get_data(as_text=True))
        self.assert_error(self.format_client.get(f"/lookup/shells/{base64url_encode(self.AAS_ID)}"), 404)
        self.assertEqual(
            [],
            self.format_client.parse_collection(
                self.format_client.post("/lookup/shellsByAssetLink", obj=[{"name": "serial", "value": "123"}])
            ),
        )

    def test_delete_unknown_aas_returns_404(self) -> None:
        self.assert_error(self.format_client.delete(f"/lookup/shells/{base64url_encode(self.UNKNOWN_ID)}"), 404)


# ====================================================================== DiscoveryStore.from_file()/to_file()


class DiscoveryStorePersistenceTest(unittest.TestCase):
    def test_roundtrip_rebuilds_reverse_index(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            store_file = os.path.join(tmp_dir, "discovery_store.json")
            store = DiscoveryStore()
            asset_1 = SpecificAssetId("globalAssetId", "urn:asset:1")
            asset_2 = SpecificAssetId("serialNumber", "SN-42")
            asset_3 = SpecificAssetId("globalAssetId", "urn:asset:1")  # shared by both AAS
            store.add_specific_asset_ids_to_aas("https://example.org/aas/1", [asset_1, asset_2])
            store.add_specific_asset_ids_to_aas("https://example.org/aas/2", [asset_3])
            store.to_file(store_file)

            loaded = DiscoveryStore.from_file(store_file)

            self.assertEqual(store.aas_id_to_asset_ids, loaded.aas_id_to_asset_ids)
            self.assertEqual(
                {"https://example.org/aas/1", "https://example.org/aas/2"},
                loaded.asset_id_to_aas_ids[asset_1],
            )
            self.assertEqual({"https://example.org/aas/1"}, loaded.asset_id_to_aas_ids[asset_2])

    def test_roundtrip_empty_store(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            store_file = os.path.join(tmp_dir, "discovery_store.json")
            store = DiscoveryStore()
            store.to_file(store_file)

            loaded = DiscoveryStore.from_file(store_file)

            self.assertEqual({}, loaded.aas_id_to_asset_ids)
            self.assertEqual({}, loaded.asset_id_to_aas_ids)

    def test_to_file_does_not_leave_temp_file_behind(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            store_file = os.path.join(tmp_dir, "discovery_store.json")
            store = DiscoveryStore()
            store.add_specific_asset_ids_to_aas(
                "https://example.org/aas/1", [SpecificAssetId("globalAssetId", "urn:asset:1")]
            )

            store.to_file(store_file)

            self.assertTrue(os.path.exists(store_file))
            self.assertFalse(os.path.exists(f"{store_file}.tmp"))
