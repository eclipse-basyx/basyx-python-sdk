# Copyright (c) 2026 the Eclipse BaSyx Authors
#
# This program and the accompanying materials are made available under the terms of the MIT License, available in
# the LICENSE file of this project.
#
# SPDX-License-Identifier: MIT

"""
This module implements the Registry interface defined in the
'Specification of the Asset Administration Shell Part 2
– Application Programming Interface'.
"""

from typing import Dict, Iterator, Optional, Tuple, Type

import werkzeug.exceptions
import werkzeug.routing
import werkzeug.urls
import werkzeug.utils
from basyx.aas import model
from werkzeug.exceptions import BadRequest, Conflict, NotFound
from werkzeug.routing import MapAdapter, Rule, Submount
from werkzeug.wrappers import Request, Response

import app.model as server_model
from app._config import API_BASE_PATH
from app.interfaces.base import APIResponse, HTTPApiDecoder, ObjectStoreWSGIApp, PagingMetadata, is_stripped_request
from app.model import DictDescriptorStore, ServiceDescription, ServiceSpecificationProfileEnum
from app.util.converters import IdentifierToBase64URLConverter, base64url_decode

SUPPORTED_PROFILES: ServiceDescription = ServiceDescription(
    [
        ServiceSpecificationProfileEnum.AAS_REGISTRY_FULL,
        ServiceSpecificationProfileEnum.SUBMODEL_REGISTRY_FULL,
        ServiceSpecificationProfileEnum.AAS_REGISTRY_READ,
        ServiceSpecificationProfileEnum.SUBMODEL_REGISTRY_READ,
    ]
)


class RegistryAPI(ObjectStoreWSGIApp):
    def __init__(self, object_store: model.AbstractObjectStore, base_path: str = API_BASE_PATH):
        self.object_store: model.AbstractObjectStore = object_store
        self.url_map = werkzeug.routing.Map(
            [
                Submount(
                    base_path,
                    [
                        Rule("/description", methods=["GET"], endpoint=self.get_self_description),
                        Rule("/shell-descriptors", methods=["GET"], endpoint=self.get_all_aas_descriptors),
                        Rule("/shell-descriptors", methods=["POST"], endpoint=self.post_aas_descriptor),
                        Submount(
                            "/shell-descriptors",
                            [
                                Rule("/<base64url:aas_id>", methods=["GET"], endpoint=self.get_aas_descriptor_by_id),
                                Rule("/<base64url:aas_id>", methods=["PUT"], endpoint=self.put_aas_descriptor_by_id),
                                Rule(
                                    "/<base64url:aas_id>", methods=["DELETE"], endpoint=self.delete_aas_descriptor_by_id
                                ),
                                Submount(
                                    "/<base64url:aas_id>",
                                    [
                                        Rule(
                                            "/submodel-descriptors",
                                            methods=["GET"],
                                            endpoint=self.get_all_submodel_descriptors_through_superpath,
                                        ),
                                        Rule(
                                            "/submodel-descriptors",
                                            methods=["POST"],
                                            endpoint=self.post_submodel_descriptor_through_superpath,
                                        ),
                                        Submount(
                                            "/submodel-descriptors",
                                            [
                                                Rule(
                                                    "/<base64url:submodel_id>",
                                                    methods=["GET"],
                                                    endpoint=self.get_submodel_descriptor_by_id_through_superpath,
                                                ),
                                                Rule(
                                                    "/<base64url:submodel_id>",
                                                    methods=["PUT"],
                                                    endpoint=self.put_submodel_descriptor_by_id_through_superpath,
                                                ),
                                                Rule(
                                                    "/<base64url:submodel_id>",
                                                    methods=["DELETE"],
                                                    endpoint=self.delete_submodel_descriptor_by_id_through_superpath,
                                                ),
                                            ],
                                        ),
                                    ],
                                ),
                            ],
                        ),
                        Rule("/submodel-descriptors", methods=["GET"], endpoint=self.get_all_submodel_descriptors),
                        Rule("/submodel-descriptors", methods=["POST"], endpoint=self.post_submodel_descriptor),
                        Submount(
                            "/submodel-descriptors",
                            [
                                Rule(
                                    "/<base64url:submodel_id>",
                                    methods=["GET"],
                                    endpoint=self.get_submodel_descriptor_by_id,
                                ),
                                Rule(
                                    "/<base64url:submodel_id>",
                                    methods=["PUT"],
                                    endpoint=self.put_submodel_descriptor_by_id,
                                ),
                                Rule(
                                    "/<base64url:submodel_id>",
                                    methods=["DELETE"],
                                    endpoint=self.delete_submodel_descriptor_by_id,
                                ),
                            ],
                        ),
                    ],
                )
            ],
            converters={"base64url": IdentifierToBase64URLConverter},
            strict_slashes=False,
        )

    def _get_all_aas_descriptors(
        self, request: "Request"
    ) -> Tuple[Iterator[server_model.AssetAdministrationShellDescriptor], Optional[PagingMetadata]]:

        descriptors: Iterator[server_model.AssetAdministrationShellDescriptor] = self._get_all_obj_of_type(
            server_model.AssetAdministrationShellDescriptor
        )

        asset_kind_str = request.args.get("assetKind")
        if asset_kind_str is not None:
            try:
                asset_kind = model.AssetKind[asset_kind_str]
            except KeyError:
                raise BadRequest(
                    f"Invalid assetKind '{asset_kind_str}', must be one of {list(model.AssetKind.__members__)}"
                )
            descriptors = filter(lambda desc: desc.asset_kind == asset_kind, descriptors)

        asset_type = request.args.get("assetType")
        if asset_type is not None:
            asset_type = base64url_decode(asset_type)
            try:
                asset_type = model.Identifier(asset_type)
            except Exception:
                raise BadRequest(f"Invalid assetType: '{asset_type}'")
            descriptors = filter(lambda desc: desc.asset_type == asset_type, descriptors)

        paginated_descriptors, paging_metadata = self._get_slice(request, descriptors)
        return paginated_descriptors, paging_metadata

    def _get_aas_descriptor(self, url_args: Dict) -> server_model.AssetAdministrationShellDescriptor:
        return self._get_obj_ts(url_args["aas_id"], server_model.AssetAdministrationShellDescriptor)

    def _get_all_submodel_descriptors(
        self, request: Request
    ) -> Tuple[Iterator[server_model.SubmodelDescriptor], Optional[PagingMetadata]]:
        submodel_descriptors: Iterator[server_model.SubmodelDescriptor] = self._get_all_obj_of_type(
            server_model.SubmodelDescriptor
        )
        paginated_submodel_descriptors, paging_metadata = self._get_slice(request, submodel_descriptors)
        return paginated_submodel_descriptors, paging_metadata

    def _get_submodel_descriptor(self, url_args: Dict) -> server_model.SubmodelDescriptor:
        return self._get_obj_ts(url_args["submodel_id"], server_model.SubmodelDescriptor)

    # ------ COMMON ROUTES -------
    def get_self_description(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], **_kwargs
    ) -> Response:
        return response_t(SUPPORTED_PROFILES.to_dict())

    # ------ AAS REGISTRY ROUTES -------
    def get_all_aas_descriptors(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], **_kwargs
    ) -> Response:
        aas_descriptors, paging_metadata = self._get_all_aas_descriptors(request)
        return response_t(list(aas_descriptors), paging_metadata=paging_metadata)

    def post_aas_descriptor(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], map_adapter: MapAdapter
    ) -> Response:
        descriptor = HTTPApiDecoder.request_body(request, server_model.AssetAdministrationShellDescriptor, False)
        try:
            self.object_store.add(descriptor)
        except KeyError as e:
            raise Conflict(f"AssetAdministrationShellDescriptor with Identifier {descriptor.id} already exists!") from e
        self.object_store.commit(descriptor)
        created_resource_url = map_adapter.build(
            self.get_aas_descriptor_by_id, {"aas_id": descriptor.id}, force_external=True
        )
        return response_t(descriptor, status=201, headers={"Location": created_resource_url})

    def get_aas_descriptor_by_id(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], **_kwargs
    ) -> Response:
        descriptor = self._get_aas_descriptor(url_args)
        return response_t(descriptor)

    def put_aas_descriptor_by_id(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], map_adapter: MapAdapter, **_kwargs
    ) -> Response:
        new_descriptor = HTTPApiDecoder.request_body(
            request, server_model.AssetAdministrationShellDescriptor, is_stripped_request(request)
        )
        if new_descriptor.id != url_args["aas_id"]:
            raise BadRequest(
                f"The id {new_descriptor.id!r} in the request body doesn't match the id {url_args['aas_id']!r} "
                f"in the path!"
            )
        try:
            descriptor = self._get_aas_descriptor(url_args)
        except NotFound:
            try:
                self.object_store.add(new_descriptor)
            except KeyError as e:
                raise Conflict(f"A Descriptor with Identifier {new_descriptor.id} already exists!") from e
            created_resource_url = map_adapter.build(
                self.get_aas_descriptor_by_id, {"aas_id": new_descriptor.id}, force_external=True
            )
            return response_t(new_descriptor, status=201, headers={"Location": created_resource_url})
        descriptor.update_from(new_descriptor)
        self.object_store.commit(descriptor)
        return response_t()

    def delete_aas_descriptor_by_id(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], **_kwargs
    ) -> Response:
        descriptor = self._get_aas_descriptor(url_args)
        self.object_store.remove(descriptor)
        return response_t()

    def get_all_submodel_descriptors_through_superpath(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], **_kwargs
    ) -> Response:
        aas_descriptor = self._get_aas_descriptor(url_args)
        submodel_descriptors, paging_metadata = self._get_slice(request, aas_descriptor.submodel_descriptors)
        return response_t(list(submodel_descriptors), paging_metadata=paging_metadata)

    def get_submodel_descriptor_by_id_through_superpath(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], **_kwargs
    ) -> Response:
        aas_descriptor = self._get_aas_descriptor(url_args)
        submodel_id = url_args["submodel_id"]
        submodel_descriptor = next((sd for sd in aas_descriptor.submodel_descriptors if sd.id == submodel_id), None)
        if submodel_descriptor is None:
            raise NotFound(f"Submodel Descriptor with Identifier {submodel_id} not found in AssetAdministrationShell!")
        return response_t(submodel_descriptor)

    def post_submodel_descriptor_through_superpath(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], map_adapter: MapAdapter
    ) -> Response:
        aas_descriptor = self._get_aas_descriptor(url_args)
        submodel_descriptor = HTTPApiDecoder.request_body(
            request, server_model.SubmodelDescriptor, is_stripped_request(request)
        )
        if any(sd.id == submodel_descriptor.id for sd in aas_descriptor.submodel_descriptors):
            raise Conflict(f"Submodel Descriptor with Identifier {submodel_descriptor.id} already exists!")
        aas_descriptor.submodel_descriptors.append(submodel_descriptor)
        self.object_store.commit(aas_descriptor)
        created_resource_url = map_adapter.build(
            self.get_submodel_descriptor_by_id_through_superpath,
            {"aas_id": aas_descriptor.id, "submodel_id": submodel_descriptor.id},
            force_external=True,
        )
        return response_t(submodel_descriptor, status=201, headers={"Location": created_resource_url})

    def put_submodel_descriptor_by_id_through_superpath(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], map_adapter: MapAdapter, **_kwargs
    ) -> Response:
        aas_descriptor = self._get_aas_descriptor(url_args)
        new_submodel_descriptor = HTTPApiDecoder.request_body(
            request, server_model.SubmodelDescriptor, is_stripped_request(request)
        )
        submodel_id = url_args["submodel_id"]
        if new_submodel_descriptor.id != submodel_id:
            raise BadRequest(
                f"The id {new_submodel_descriptor.id!r} in the request body doesn't match the id {submodel_id!r} "
                f"in the path!"
            )
        submodel_descriptor = next((sd for sd in aas_descriptor.submodel_descriptors if sd.id == submodel_id), None)
        if submodel_descriptor is None:
            aas_descriptor.submodel_descriptors.append(new_submodel_descriptor)
            self.object_store.commit(aas_descriptor)
            created_resource_url = map_adapter.build(
                self.get_submodel_descriptor_by_id_through_superpath,
                {"aas_id": aas_descriptor.id, "submodel_id": submodel_id},
                force_external=True,
            )
            return response_t(new_submodel_descriptor, status=201, headers={"Location": created_resource_url})
        submodel_descriptor.update_from(new_submodel_descriptor)
        self.object_store.commit(aas_descriptor)
        return response_t()

    def delete_submodel_descriptor_by_id_through_superpath(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], **_kwargs
    ) -> Response:
        aas_descriptor = self._get_aas_descriptor(url_args)
        submodel_id = url_args["submodel_id"]
        submodel_descriptor = next((sd for sd in aas_descriptor.submodel_descriptors if sd.id == submodel_id), None)
        if submodel_descriptor is None:
            raise NotFound(f"Submodel Descriptor with Identifier {submodel_id} not found in AssetAdministrationShell!")
        aas_descriptor.submodel_descriptors.remove(submodel_descriptor)
        self.object_store.commit(aas_descriptor)
        return response_t()

    # ------ Submodel REGISTRY ROUTES -------
    def get_all_submodel_descriptors(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], **_kwargs
    ) -> Response:
        submodel_descriptors, paging_metadata = self._get_all_submodel_descriptors(request)
        return response_t(list(submodel_descriptors), paging_metadata=paging_metadata)

    def get_submodel_descriptor_by_id(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], **_kwargs
    ) -> Response:
        submodel_descriptor = self._get_submodel_descriptor(url_args)
        return response_t(submodel_descriptor)

    def post_submodel_descriptor(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], map_adapter: MapAdapter
    ) -> Response:
        submodel_descriptor = HTTPApiDecoder.request_body(
            request, server_model.SubmodelDescriptor, is_stripped_request(request)
        )
        try:
            self.object_store.add(submodel_descriptor)
        except KeyError as e:
            raise Conflict(f"Submodel Descriptor with Identifier {submodel_descriptor.id} already exists!") from e
        self.object_store.commit(submodel_descriptor)
        created_resource_url = map_adapter.build(
            self.get_submodel_descriptor_by_id, {"submodel_id": submodel_descriptor.id}, force_external=True
        )
        return response_t(submodel_descriptor, status=201, headers={"Location": created_resource_url})

    def put_submodel_descriptor_by_id(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], map_adapter: MapAdapter, **_kwargs
    ) -> Response:
        new_submodel_descriptor = HTTPApiDecoder.request_body(
            request, server_model.SubmodelDescriptor, is_stripped_request(request)
        )
        if new_submodel_descriptor.id != url_args["submodel_id"]:
            raise BadRequest(
                f"The id {new_submodel_descriptor.id!r} in the request body doesn't match the id "
                f"{url_args['submodel_id']!r} in the path!"
            )
        try:
            submodel_descriptor = self._get_submodel_descriptor(url_args)
        except NotFound:
            try:
                self.object_store.add(new_submodel_descriptor)
            except KeyError as e:
                raise Conflict(f"A Descriptor with Identifier {new_submodel_descriptor.id} already exists!") from e
            created_resource_url = map_adapter.build(
                self.get_submodel_descriptor_by_id, {"submodel_id": new_submodel_descriptor.id}, force_external=True
            )
            return response_t(new_submodel_descriptor, status=201, headers={"Location": created_resource_url})
        submodel_descriptor.update_from(new_submodel_descriptor)
        self.object_store.commit(submodel_descriptor)
        return response_t()

    def delete_submodel_descriptor_by_id(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], **_kwargs
    ) -> Response:
        self.object_store.remove(self._get_obj_ts(url_args["submodel_id"], server_model.SubmodelDescriptor))
        return response_t()


if __name__ == "__main__":
    from werkzeug.serving import run_simple

    run_simple("localhost", 8083, RegistryAPI(DictDescriptorStore()), use_debugger=True, use_reloader=True)
