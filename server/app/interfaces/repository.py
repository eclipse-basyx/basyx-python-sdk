# Copyright (c) 2026 the Eclipse BaSyx Authors
#
# This program and the accompanying materials are made available under the terms of the MIT License, available in
# the LICENSE file of this project.
#
# SPDX-License-Identifier: MIT
"""
This module implements the "Specification of the Asset Administration Shell Part 2 Application Programming Interfaces".
"""

import io
import itertools
import json
from typing import Callable, Dict, Iterable, Iterator, List, Optional, Tuple, Type, Union

import werkzeug.exceptions
import werkzeug.routing
import werkzeug.utils
from basyx.aas import model
from basyx.aas.adapter import aasx
from basyx.aas.adapter._generic import serializable_id_short
from basyx.aas.adapter.json.formats.path_serialization import _PATH_SUPPORTED_TYPES
from basyx.aas.adapter.json.formats.value_only_serialization import TYPES_WITHOUT_VALUE_ONLY
from werkzeug import Request, Response
from werkzeug.datastructures import FileStorage
from werkzeug.exceptions import BadRequest, Conflict, NotFound
from werkzeug.routing import MapAdapter, Rule, Submount

from app._config import API_BASE_PATH
from app.adapter import (
    Content,
    Modifiers,
    parse_modifiers,
)
from app.interfaces.base import PagingMetadata, SubmodelElementsWrapper
from app.model import ServiceDescription, ServiceSpecificationProfileEnum
from app.util.converters import (
    ContentModifierConverter,
    IdentifierToBase64URLConverter,
    IdShortPathConverter,
    base64url_decode,
)

from .base import APIResponse, HTTPApiDecoder, ObjectStoreWSGIApp, ResultPathJsonEncoder, T, is_stripped_request

SUPPORTED_PROFILES: ServiceDescription = ServiceDescription(
    [
        ServiceSpecificationProfileEnum.AAS_REPOSITORY_FULL,
        ServiceSpecificationProfileEnum.SUBMODEL_REPOSITORY_FULL,
        ServiceSpecificationProfileEnum.AAS_REPOSITORY_READ,
        ServiceSpecificationProfileEnum.SUBMODEL_REPOSITORY_READ,
    ]
)

# The specification is ambiguous on whether Operation and Capability have a Metadata serialization.
# We treat them as having none: they are omitted from ``submodel-elements`` listings and rejected with 400
# when requested directly.
TYPES_WITHOUT_METADATA = (model.Capability, model.Operation)


def _has_value_only_representation(element: model.SubmodelElement) -> bool:
    """
    Determines whether a SubmodelElement, requested directly, can be serialized in the ValueOnly format

    A SubmodelElementList keeps all its elements in the ValueOnly format to preserve their indices, so it has no
    ValueOnly representation if its elements have none, also when they are nested in further lists. All elements of
    a list have the type ``type_value_list_element`` (AASd-108), so only lists of lists need to be traversed.
    """
    if isinstance(element, TYPES_WITHOUT_VALUE_ONLY):
        return False
    if isinstance(element, model.SubmodelElementList):
        if element.type_value_list_element in TYPES_WITHOUT_VALUE_ONLY:
            return False
        if element.type_value_list_element is model.SubmodelElementList:
            return all(_has_value_only_representation(child) for child in element.value)
    return True


class WSGIApp(ObjectStoreWSGIApp):
    def __init__(
        self,
        object_store: model.AbstractObjectStore,
        file_store: aasx.AbstractSupplementaryFileContainer,
        base_path: str = API_BASE_PATH,
    ):
        self.object_store: model.AbstractObjectStore = object_store
        self.file_store: aasx.AbstractSupplementaryFileContainer = file_store
        self.url_map = werkzeug.routing.Map(
            [
                Submount(
                    base_path,
                    [
                        Rule("/serialization", methods=["GET"], endpoint=self.not_implemented),
                        Rule("/description", methods=["GET"], endpoint=self.get_description),
                        Rule("/shells", methods=["GET"], endpoint=self.get_aas_all),
                        Rule("/shells", methods=["POST"], endpoint=self.post_aas),
                        Submount(
                            "/shells",
                            [
                                Rule("/$reference", methods=["GET"], endpoint=self.get_aas_all_reference),
                                Rule("/<base64url:aas_id>", methods=["GET"], endpoint=self.get_aas),
                                Rule("/<base64url:aas_id>", methods=["PUT"], endpoint=self.put_aas),
                                Rule("/<base64url:aas_id>", methods=["DELETE"], endpoint=self.delete_aas),
                                Submount(
                                    "/<base64url:aas_id>",
                                    [
                                        Rule("/$reference", methods=["GET"], endpoint=self.get_aas_reference),
                                        Rule(
                                            "/asset-information",
                                            methods=["GET"],
                                            endpoint=self.get_aas_asset_information,
                                        ),
                                        Rule(
                                            "/asset-information",
                                            methods=["PUT"],
                                            endpoint=self.put_aas_asset_information,
                                        ),
                                        Rule(
                                            "/asset-information/thumbnail",
                                            methods=["GET"],
                                            endpoint=self.get_aas_thumbnail,
                                        ),
                                        Rule(
                                            "/asset-information/thumbnail",
                                            methods=["PUT"],
                                            endpoint=self.put_aas_thumbnail,
                                        ),
                                        Rule(
                                            "/asset-information/thumbnail",
                                            methods=["DELETE"],
                                            endpoint=self.delete_aas_thumbnail,
                                        ),
                                        Rule("/submodel-refs", methods=["GET"], endpoint=self.get_aas_submodel_refs),
                                        Rule("/submodel-refs", methods=["POST"], endpoint=self.post_aas_submodel_refs),
                                        Rule(
                                            "/submodel-refs/<base64url:submodel_id>",
                                            methods=["DELETE"],
                                            endpoint=self.delete_aas_submodel_refs_specific,
                                        ),
                                        Submount(
                                            "/submodels",
                                            [
                                                Rule(
                                                    "/<base64url:submodel_id>",
                                                    methods=["PUT"],
                                                    endpoint=self.put_aas_submodel_refs_submodel,
                                                ),
                                                Rule(
                                                    "/<base64url:submodel_id>",
                                                    methods=["DELETE"],
                                                    endpoint=self.delete_aas_submodel_refs_submodel,
                                                ),
                                                Rule(
                                                    "/<base64url:submodel_id>", endpoint=self.aas_submodel_refs_redirect
                                                ),
                                                Rule(
                                                    "/<base64url:submodel_id>/<path:path>",
                                                    endpoint=self.aas_submodel_refs_redirect,
                                                ),
                                            ],
                                        ),
                                    ],
                                ),
                            ],
                        ),
                        Rule("/submodels", methods=["GET"], endpoint=self.get_submodel_all),
                        Rule("/submodels", methods=["POST"], endpoint=self.post_submodel),
                        Submount(
                            "/submodels",
                            [
                                Rule("/<content_modifier:content>", methods=["GET"], endpoint=self.get_submodel_all),
                                Rule("/<base64url:submodel_id>", methods=["GET"], endpoint=self.get_submodel),
                                Rule(
                                    "/<base64url:submodel_id>/<content_modifier:content>",
                                    methods=["GET"],
                                    endpoint=self.get_submodel,
                                ),
                                Rule("/<base64url:submodel_id>", methods=["PUT"], endpoint=self.put_submodel),
                                Rule("/<base64url:submodel_id>", methods=["DELETE"], endpoint=self.delete_submodel),
                                Rule("/<base64url:submodel_id>", methods=["PATCH"], endpoint=self.not_implemented),
                                Submount(
                                    "/<base64url:submodel_id>",
                                    [
                                        Rule("/$metadata", methods=["PATCH"], endpoint=self.not_implemented),
                                        Rule("/$value", methods=["PATCH"], endpoint=self.not_implemented),
                                        Rule(
                                            "/submodel-elements",
                                            methods=["GET"],
                                            endpoint=self.get_submodel_submodel_elements,
                                        ),
                                        Rule(
                                            "/submodel-elements",
                                            methods=["POST"],
                                            endpoint=self.post_submodel_submodel_elements_id_short_path,
                                        ),
                                        Submount(
                                            "/submodel-elements",
                                            [
                                                Rule(
                                                    "/<content_modifier:content>",
                                                    methods=["GET"],
                                                    endpoint=self.get_submodel_submodel_elements
                                                ),
                                                Rule(
                                                    "/<id_short_path:id_shorts>",
                                                    methods=["GET"],
                                                    endpoint=self.get_submodel_submodel_elements_id_short_path,
                                                ),
                                                Rule(
                                                    "/<id_short_path:id_shorts>",
                                                    methods=["POST"],
                                                    endpoint=self.post_submodel_submodel_elements_id_short_path,
                                                ),
                                                Rule(
                                                    "/<id_short_path:id_shorts>",
                                                    methods=["PUT"],
                                                    endpoint=self.put_submodel_submodel_elements_id_short_path,
                                                ),
                                                Rule(
                                                    "/<id_short_path:id_shorts>",
                                                    methods=["DELETE"],
                                                    endpoint=self.delete_submodel_submodel_elements_id_short_path,
                                                ),
                                                Rule(
                                                    "/<id_short_path:id_shorts>",
                                                    methods=["PATCH"],
                                                    endpoint=self.not_implemented,
                                                ),
                                                Submount(
                                                    "/<id_short_path:id_shorts>",
                                                    [
                                                        Rule(
                                                            "/<content_modifier:content>",
                                                            methods=["GET"],
                                                            endpoint=self.get_submodel_submodel_elements_id_short_path
                                                        ),
                                                        Rule(
                                                            "/$metadata",
                                                            methods=["PATCH"],
                                                            endpoint=self.not_implemented,
                                                        ),
                                                        Rule(
                                                            "/$value", methods=["PATCH"], endpoint=self.not_implemented
                                                        ),
                                                        Rule(
                                                            "/attachment",
                                                            methods=["GET"],
                                                            endpoint=self.get_submodel_submodel_element_attachment,
                                                        ),
                                                        Rule(
                                                            "/attachment",
                                                            methods=["PUT"],
                                                            endpoint=self.put_submodel_submodel_element_attachment,
                                                        ),
                                                        Rule(
                                                            "/attachment",
                                                            methods=["DELETE"],
                                                            endpoint=self.delete_submodel_submodel_element_attachment,
                                                        ),
                                                        Rule(
                                                            "/invoke", methods=["POST"], endpoint=self.not_implemented
                                                        ),
                                                        Rule(
                                                            "/invoke/$value",
                                                            methods=["POST"],
                                                            endpoint=self.not_implemented,
                                                        ),
                                                        Rule(
                                                            "/invoke-async",
                                                            methods=["POST"],
                                                            endpoint=self.not_implemented,
                                                        ),
                                                        Rule(
                                                            "/invoke-async/$value",
                                                            methods=["POST"],
                                                            endpoint=self.not_implemented,
                                                        ),
                                                        Rule(
                                                            "/operation-status/<base64url:handleId>",
                                                            methods=["GET"],
                                                            endpoint=self.not_implemented,
                                                        ),
                                                        Submount(
                                                            "/operation-results",
                                                            [
                                                                Rule(
                                                                    "/<base64url:handleId>",
                                                                    methods=["GET"],
                                                                    endpoint=self.not_implemented,
                                                                ),
                                                                Rule(
                                                                    "/<base64url:handleId>/$value",
                                                                    methods=["GET"],
                                                                    endpoint=self.not_implemented,
                                                                ),
                                                            ],
                                                        ),
                                                        Rule(
                                                            "/qualifiers",
                                                            methods=["GET"],
                                                            endpoint=self.get_submodel_submodel_element_qualifiers,
                                                        ),
                                                        Rule(
                                                            "/qualifiers",
                                                            methods=["POST"],
                                                            endpoint=self.post_submodel_submodel_element_qualifiers,
                                                        ),
                                                        Submount(
                                                            "/qualifiers",
                                                            [
                                                                Rule(
                                                                    "/<base64url:qualifier_type>",
                                                                    methods=["GET"],
                                                                    endpoint=self.get_submodel_submodel_element_qualifiers,
                                                                ),
                                                                Rule(
                                                                    "/<base64url:qualifier_type>",
                                                                    methods=["PUT"],
                                                                    endpoint=self.put_submodel_submodel_element_qualifiers,
                                                                ),
                                                                Rule(
                                                                    "/<base64url:qualifier_type>",
                                                                    methods=["DELETE"],
                                                                    endpoint=self.delete_submodel_submodel_element_qualifiers,
                                                                ),
                                                            ],
                                                        ),
                                                    ],
                                                ),
                                            ],
                                        ),
                                        Rule(
                                            "/qualifiers",
                                            methods=["GET"],
                                            endpoint=self.get_submodel_submodel_element_qualifiers,
                                        ),
                                        Rule(
                                            "/qualifiers",
                                            methods=["POST"],
                                            endpoint=self.post_submodel_submodel_element_qualifiers,
                                        ),
                                        Submount(
                                            "/qualifiers",
                                            [
                                                Rule(
                                                    "/<base64url:qualifier_type>",
                                                    methods=["GET"],
                                                    endpoint=self.get_submodel_submodel_element_qualifiers,
                                                ),
                                                Rule(
                                                    "/<base64url:qualifier_type>",
                                                    methods=["PUT"],
                                                    endpoint=self.put_submodel_submodel_element_qualifiers,
                                                ),
                                                Rule(
                                                    "/<base64url:qualifier_type>",
                                                    methods=["DELETE"],
                                                    endpoint=self.delete_submodel_submodel_element_qualifiers,
                                                ),
                                            ],
                                        ),
                                    ],
                                ),
                            ],
                        ),
                        Rule("/concept-descriptions", methods=["GET"], endpoint=self.get_concept_description_all),
                        Rule("/concept-descriptions", methods=["POST"], endpoint=self.post_concept_description),
                        Submount(
                            "/concept-descriptions",
                            [
                                Rule("/<base64url:concept_id>", methods=["GET"], endpoint=self.get_concept_description),
                                Rule("/<base64url:concept_id>", methods=["PUT"], endpoint=self.put_concept_description),
                                Rule(
                                    "/<base64url:concept_id>",
                                    methods=["DELETE"],
                                    endpoint=self.delete_concept_description,
                                ),
                            ],
                        ),
                    ],
                )
            ],
            converters={
                "base64url": IdentifierToBase64URLConverter,
                "content_modifier": ContentModifierConverter,
                "id_short_path": IdShortPathConverter,
            },
            strict_slashes=False,
        )

    # TODO: the parameters can be typed via builtin wsgiref with Python 3.11+
    def __call__(self, environ, start_response) -> Iterable[bytes]:
        response: Response = self.handle_request(Request(environ))
        return response(environ, start_response)

    def _get_obj_ts(self, identifier: model.Identifier, type_: Type[T]) -> T:
        identifiable = self.object_store.get(identifier)
        if not isinstance(identifiable, type_):
            raise NotFound(f"No {type_.__name__} with {identifier} found!")
        return identifiable

    def _get_all_obj_of_type(self, type_: Type[T]) -> Iterator[T]:
        for obj in self.object_store:
            if isinstance(obj, type_):
                yield obj

    def _resolve_reference(self, reference: model.ModelReference[model.base._RT]) -> model.base._RT:
        try:
            return reference.resolve(self.object_store)
        except (KeyError, TypeError, model.UnexpectedTypeError) as e:
            raise werkzeug.exceptions.InternalServerError(str(e)) from e

    @classmethod
    def _get_nested_submodel_element(
        cls, namespace: model.UniqueIdShortNamespace, id_shorts: List[str]
    ) -> model.SubmodelElement:
        if not id_shorts:
            raise ValueError("No id_shorts specified!")

        try:
            ret = namespace.get_referable(id_shorts)
        except KeyError as e:
            raise NotFound(e.args[0])
        except (TypeError, ValueError) as e:
            raise BadRequest(e.args[0])

        if not isinstance(ret, model.SubmodelElement):
            raise BadRequest(f"{ret!r} is not a submodel element!")
        return ret

    def _get_submodel_or_nested_submodel_element(self, url_args: Dict) -> Union[model.Submodel, model.SubmodelElement]:
        submodel = self._get_submodel(url_args)
        id_shorts: List[str] = url_args.get("id_shorts", [])
        try:
            return self._get_nested_submodel_element(submodel, id_shorts)
        except ValueError:
            return submodel

    @classmethod
    def _expect_namespace(cls, obj: object, needle: str) -> model.UniqueIdShortNamespace:
        if not isinstance(obj, model.UniqueIdShortNamespace):
            raise BadRequest(f"{obj!r} is not a namespace, can't locate {needle}!")
        return obj

    @classmethod
    def _namespace_submodel_element_op(
        cls, namespace: model.UniqueIdShortNamespace, op: Callable[[str], T], arg: str
    ) -> T:
        try:
            return op(arg)
        except KeyError as e:
            raise NotFound(f"Submodel element with id_short {arg} not found in {namespace!r}") from e

    @classmethod
    def _qualifiable_qualifier_op(cls, qualifiable: model.Qualifiable, op: Callable[[str], T], arg: str) -> T:
        try:
            return op(arg)
        except KeyError as e:
            raise NotFound(f"Qualifier with type {arg!r} not found in {qualifiable!r}") from e

    @classmethod
    def _get_submodel_reference(
        cls, aas: model.AssetAdministrationShell, submodel_id: model.NameType
    ) -> model.ModelReference[model.Submodel]:
        # TODO: this is currently O(n), could be O(1) as aas.submodel, but keys would have to precisely match, as they
        #  are hashed including their KeyType
        for ref in aas.submodel:
            if ref.get_identifier() == submodel_id:
                return ref
        raise NotFound(f"The AAS {aas!r} doesn't have a submodel reference to {submodel_id!r}!")

    def _get_shells(
        self, request: Request
    ) -> Tuple[Iterator[model.AssetAdministrationShell], Optional[PagingMetadata]]:
        aas: Iterator[model.AssetAdministrationShell] = self._get_all_obj_of_type(model.AssetAdministrationShell)

        id_short = request.args.get("idShort")
        if id_short is not None:
            aas = filter(lambda shell: shell.id_short == id_short, aas)

        asset_ids = request.args.getlist("assetIds")

        if asset_ids:
            specific_asset_ids = []
            global_asset_ids = []

            for asset_id in asset_ids:
                asset_id_json = base64url_decode(asset_id)
                asset_dict = json.loads(asset_id_json)
                try:
                    name = asset_dict["name"]
                    value = asset_dict["value"]
                except KeyError as e:
                    raise BadRequest(f"Invalid assetId format: missing field {e}") from e

                if name == "specificAssetId":
                    decoded_specific_id = HTTPApiDecoder.json_list(value, model.SpecificAssetId, False, True)[0]
                    specific_asset_ids.append(decoded_specific_id)
                elif name == "globalAssetId":
                    global_asset_ids.append(value)

            # Filter AAS based on both SpecificAssetIds and globalAssetIds
            aas = filter(
                lambda shell: (
                    (
                        not specific_asset_ids
                        or all(
                            specific_asset_id in shell.asset_information.specific_asset_id
                            for specific_asset_id in specific_asset_ids
                        )
                    )
                    and (not global_asset_ids or shell.asset_information.global_asset_id in global_asset_ids)
                ),
                aas,
            )

        paginated_aas, paging_metadata = self._get_slice(request, aas)
        return paginated_aas, paging_metadata

    def _get_shell(self, url_args: Dict) -> model.AssetAdministrationShell:
        return self._get_obj_ts(url_args["aas_id"], model.AssetAdministrationShell)

    def _get_submodels(self, request: Request) -> Tuple[Iterator[model.Submodel], Optional[PagingMetadata]]:
        paginated_submodels, paging_metadata = self._get_slice(request, self._filter_submodels(request))
        return paginated_submodels, paging_metadata

    def _filter_submodels(self, request: Request) -> Iterator[model.Submodel]:
        """
        Returns all Submodels matching the ``idShort`` and ``semanticId`` query parameters, without pagination.
        """
        submodels: Iterator[model.Submodel] = self._get_all_obj_of_type(model.Submodel)
        id_short = request.args.get("idShort")
        if id_short is not None:
            submodels = filter(lambda sm: sm.id_short == id_short, submodels)
        semantic_id = request.args.get("semanticId")
        if semantic_id is not None:
            spec_semantic_id = HTTPApiDecoder.base64url_json(
                semantic_id,
                model.Reference,  # type: ignore[type-abstract]
                False,
            )
            submodels = filter(lambda sm: sm.semantic_id == spec_semantic_id, submodels)
        return submodels

    def _get_submodel(self, url_args: Dict) -> model.Submodel:
        return self._get_obj_ts(url_args["submodel_id"], model.Submodel)

    def _get_submodel_submodel_elements(
        self, request: Request, url_args: Dict, mods: Modifiers
    ) -> Tuple[Iterator[model.SubmodelElement], Optional[PagingMetadata]]:
        submodel = self._get_submodel(url_args)

        # Elements without a representation in the requested format are filtered before slicing, so that every page
        # contains ``limit`` elements
        elements: Iterable[model.SubmodelElement] = iter(submodel.submodel_element)
        if mods.content is Content.VALUE:
            elements = (item for item in elements if not isinstance(item, TYPES_WITHOUT_VALUE_ONLY))
        elif mods.content is Content.METADATA:
            elements = (item for item in elements if not isinstance(item, TYPES_WITHOUT_METADATA))

        paginated_submodel_elements, paging_metadata = self._get_slice(request, elements)
        return paginated_submodel_elements, paging_metadata

    def _get_submodel_submodel_elements_id_short_path(self, url_args: Dict) -> model.SubmodelElement:
        submodel = self._get_submodel(url_args)
        submodel_element = self._get_nested_submodel_element(submodel, url_args["id_shorts"])
        return submodel_element

    def _get_concept_description(self, url_args):
        return self._get_obj_ts(url_args["concept_id"], model.ConceptDescription)

    # ------ all not implemented ROUTES -------
    def not_implemented(self, request: Request, url_args: Dict, **_kwargs) -> Response:
        raise werkzeug.exceptions.NotImplemented("This route is not implemented!")

    def get_description(self, request: Request, url_args: Dict, response_t: Type[APIResponse], **_kwargs) -> Response:
        return response_t(SUPPORTED_PROFILES.to_dict())

    # ------ AAS REPO ROUTES -------
    def get_aas_all(self, request: Request, url_args: Dict, response_t: Type[APIResponse], **_kwargs) -> Response:
        mods = parse_modifiers(request)
        if not mods.is_deep:
            raise BadRequest("Parameter 'level=core' is not allowed for AssetAdministrationShells.")
        aashells, paging_metadata = self._get_shells(request)
        return response_t(list(aashells), paging_metadata=paging_metadata)

    def post_aas(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], map_adapter: MapAdapter
    ) -> Response:
        aas = HTTPApiDecoder.request_body(request, model.AssetAdministrationShell, False)
        try:
            self.object_store.add(aas)
        except KeyError as e:
            raise Conflict(f"AssetAdministrationShell with Identifier {aas.id} already exists!") from e
        created_resource_url = map_adapter.build(self.get_aas, {"aas_id": aas.id}, force_external=True)
        return response_t(aas, status=201, headers={"Location": created_resource_url})

    def get_aas_all_reference(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], **_kwargs
    ) -> Response:
        mods = parse_modifiers(request, Content.REFERENCE)
        response_t.assert_supports_modifiers(mods)
        aashells, paging_metadata = self._get_shells(request)
        return response_t(list(aashells), paging_metadata=paging_metadata, modifiers=mods)

    # --------- AAS ROUTES ---------
    def get_aas(self, request: Request, url_args: Dict, response_t: Type[APIResponse], **_kwargs) -> Response:
        mods = parse_modifiers(request)
        if not mods.is_deep:
            raise BadRequest("Parameter 'level=core' is not allowed for AssetAdministrationShells.")
        aas = self._get_shell(url_args)
        return response_t(aas)

    def get_aas_reference(self, request: Request, url_args: Dict, response_t: Type[APIResponse], **_kwargs) -> Response:
        mods = parse_modifiers(request, Content.REFERENCE)
        response_t.assert_supports_modifiers(mods)
        aas = self._get_shell(url_args)
        return response_t(aas, modifiers=mods)

    def put_aas(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], map_adapter: MapAdapter, **_kwargs
    ) -> Response:
        new_aas = HTTPApiDecoder.request_body(request, model.AssetAdministrationShell, is_stripped_request(request))
        if new_aas.id != url_args["aas_id"]:
            raise BadRequest(
                f"The id {new_aas.id!r} in the request body doesn't match the id {url_args['aas_id']!r} in the path!"
            )
        try:
            aas = self._get_shell(url_args)
        except NotFound:
            try:
                self.object_store.add(new_aas)
            except KeyError as e:
                raise Conflict(f"An Identifiable with Identifier {new_aas.id} already exists!") from e
            created_resource_url = map_adapter.build(self.get_aas, {"aas_id": new_aas.id}, force_external=True)
            return response_t(new_aas, status=201, headers={"Location": created_resource_url})
        aas.update_from(new_aas)
        self.object_store.commit(aas)
        return response_t()

    def delete_aas(self, request: Request, url_args: Dict, response_t: Type[APIResponse], **_kwargs) -> Response:
        aas = self._get_shell(url_args)
        self.object_store.remove(aas)
        return response_t()

    def get_aas_asset_information(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], **_kwargs
    ) -> Response:
        mods = parse_modifiers(request)
        if not mods.is_deep:
            raise BadRequest("Parameter 'level=core' is not allowed for AssetInformation.")
        aas = self._get_shell(url_args)
        return response_t(aas.asset_information)

    def put_aas_asset_information(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], **_kwargs
    ) -> Response:
        aas = self._get_shell(url_args)
        aas.asset_information = HTTPApiDecoder.request_body(request, model.AssetInformation, False)
        self.object_store.commit(aas)
        return response_t()

    def get_aas_thumbnail(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], **_kwargs
    ) -> Response:
        shell = self._get_shell(url_args)
        thumbnail = shell.asset_information.default_thumbnail
        if thumbnail is None or not thumbnail.path:
            raise NotFound(f"{shell!r} has no default thumbnail set!")
        if not thumbnail.path.startswith("/"):
            raise BadRequest(f"{shell!r} references an external thumbnail: {thumbnail.path}")
        bytes_io = io.BytesIO()
        try:
            self.file_store.write_file(thumbnail.path, bytes_io)
        except KeyError:
            raise NotFound(f"No thumbnail file found at path: {thumbnail.path}")
        return Response(bytes_io.getvalue(), content_type=thumbnail.content_type or "application/octet-stream")

    def put_aas_thumbnail(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], **_kwargs
    ) -> Response:
        shell = self._get_shell(url_args)
        filename = request.form.get("fileName")
        if filename is None:
            raise BadRequest("No 'fileName' specified!")
        elif not filename.startswith("/"):
            raise BadRequest(f"Given 'fileName' doesn't start with a slash (/): {filename}")

        file_storage: Optional[FileStorage] = request.files.get("file")
        if file_storage is None:
            raise BadRequest("Missing file to upload")

        # A part without a Content-Type header has an empty mimetype, but an empty ContentType is invalid
        content_type = file_storage.mimetype or None
        # Validate before the file store changes, so that invalid input leaves the current thumbnail intact
        try:
            thumbnail = model.Resource(filename, content_type)
        except ValueError as e:
            raise BadRequest(str(e)) from e
        thumbnail.path = self.file_store.add_file(
            filename, file_storage.stream, content_type or "application/octet-stream"
        )

        old_thumbnail = shell.asset_information.default_thumbnail
        shell.asset_information.default_thumbnail = thumbnail
        self.object_store.commit(shell)
        # Delete the previous file only once the shell no longer references it
        if old_thumbnail is not None and old_thumbnail.path and old_thumbnail.path.startswith("/") \
                and old_thumbnail.path != thumbnail.path:
            try:
                self.file_store.delete_file(old_thumbnail.path)
            except KeyError:
                pass
        return response_t()

    def delete_aas_thumbnail(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], **_kwargs
    ) -> Response:
        shell = self._get_shell(url_args)
        thumbnail = shell.asset_information.default_thumbnail
        if thumbnail is None or not thumbnail.path:
            raise NotFound(f"{shell!r} has no default thumbnail set!")
        if not thumbnail.path.startswith("/"):
            raise BadRequest(f"{shell!r} references an external thumbnail: {thumbnail.path}")
        try:
            self.file_store.delete_file(thumbnail.path)
        except KeyError:
            pass
        shell.asset_information.default_thumbnail = None
        self.object_store.commit(shell)
        return response_t()

    def get_aas_submodel_refs(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], **_kwargs
    ) -> Response:
        mods = parse_modifiers(request)
        if not mods.is_deep:
            raise BadRequest("Parameter 'level=core' is not allowed for Submodel References.")
        aas = self._get_shell(url_args)
        submodel_refs: Iterator[model.ModelReference[model.Submodel]]
        sorted_submodel_refs = sorted(aas.submodel, key=lambda ref: ref.key[0].value)
        submodel_refs, paging_metadata = self._get_slice(request, sorted_submodel_refs)
        return response_t(list(submodel_refs), paging_metadata=paging_metadata)

    def post_aas_submodel_refs(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], map_adapter: MapAdapter, **_kwargs
    ) -> Response:
        aas = self._get_shell(url_args)
        sm_ref = HTTPApiDecoder.request_body(request, model.ModelReference, False)
        if sm_ref in aas.submodel:
            raise Conflict(f"{sm_ref!r} already exists!")
        aas.submodel.add(sm_ref)
        self.object_store.commit(aas)
        created_resource_url = map_adapter.build(
            self.delete_aas_submodel_refs_specific,
            {"aas_id": aas.id, "submodel_id": sm_ref.key[0].value},
            force_external=True,
        )
        return response_t(sm_ref, status=201, headers={"Location": created_resource_url})

    def delete_aas_submodel_refs_specific(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], **_kwargs
    ) -> Response:
        aas = self._get_shell(url_args)
        aas.submodel.remove(self._get_submodel_reference(aas, url_args["submodel_id"]))
        self.object_store.commit(aas)
        return response_t()

    def put_aas_submodel_refs_submodel(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], **_kwargs
    ) -> Response:
        aas = self._get_shell(url_args)
        sm_ref = self._get_submodel_reference(aas, url_args["submodel_id"])
        submodel = self._resolve_reference(sm_ref)
        new_submodel = HTTPApiDecoder.request_body(request, model.Submodel, is_stripped_request(request))
        if new_submodel.id != submodel.id:
            raise BadRequest(
                f"The id {new_submodel.id!r} in the request body doesn't match the id {submodel.id!r} in the path!"
            )
        submodel.update_from(new_submodel)
        self.object_store.commit(submodel)
        return response_t()

    def delete_aas_submodel_refs_submodel(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], **_kwargs
    ) -> Response:
        aas = self._get_shell(url_args)
        sm_ref = self._get_submodel_reference(aas, url_args["submodel_id"])
        submodel = self._resolve_reference(sm_ref)
        self.object_store.remove(submodel)
        aas.submodel.remove(sm_ref)
        self.object_store.commit(aas)
        return response_t()

    def aas_submodel_refs_redirect(
        self, request: Request, url_args: Dict, map_adapter: MapAdapter, response_t=None, **_kwargs
    ) -> Response:
        aas = self._get_shell(url_args)
        # the following makes sure the reference exists
        self._get_submodel_reference(aas, url_args["submodel_id"])
        redirect_url = map_adapter.build(
            self.get_submodel, {"submodel_id": url_args["submodel_id"]}, force_external=True
        )
        if "path" in url_args:
            redirect_url += "/" + url_args["path"]
        if request.query_string:
            redirect_url += "?" + request.query_string.decode("ascii")
        return werkzeug.utils.redirect(redirect_url, 307)

    # ------ SUBMODEL REPO ROUTES -------
    def get_submodel_all(self, request: Request, url_args: Dict, response_t: Type[APIResponse], **_kwargs) -> Response:
        mods = parse_modifiers(request, url_args.get("content"))
        response_t.assert_supports_modifiers(mods)

        # In $path serialization Submodels are mapped 1:n to path items
        # so pagination is needed on the idShortPath encoding, not the Submodels
        if mods.content is Content.PATH:
            return self.get_submodel_all_path(mods, request, response_t)
        submodels, paging_metadata = self._get_submodels(request)
        return response_t(list(submodels), paging_metadata=paging_metadata, modifiers=mods)

    def get_submodel_all_path(self, mods: Modifiers, request: Request, response_t: Type[APIResponse]) -> Response:
        encoder = ResultPathJsonEncoder(deep=mods.is_deep)
        paths = itertools.chain.from_iterable(
            encoder.iter_paths(submodel.submodel_element) for submodel in self._filter_submodels(request)
        )
        paginated_paths, paging_metadata = self._get_slice(request, paths)  # slice on IdShortPaths
        return response_t(list(paginated_paths), paging_metadata=paging_metadata, modifiers=mods)

    def post_submodel(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], map_adapter: MapAdapter
    ) -> Response:
        submodel = HTTPApiDecoder.request_body(request, model.Submodel, is_stripped_request(request))
        try:
            self.object_store.add(submodel)
        except KeyError as e:
            raise Conflict(f"Submodel with Identifier {submodel.id} already exists!") from e
        created_resource_url = map_adapter.build(self.get_submodel, {"submodel_id": submodel.id}, force_external=True)
        return response_t(submodel, status=201, headers={"Location": created_resource_url})

    # --------- SUBMODEL ROUTES ---------

    def delete_submodel(self, request: Request, url_args: Dict, response_t: Type[APIResponse], **_kwargs) -> Response:
        self.object_store.remove(self._get_obj_ts(url_args["submodel_id"], model.Submodel))
        return response_t()

    def get_submodel(self, request: Request, url_args: Dict, response_t: Type[APIResponse], **_kwargs) -> Response:
        mods = parse_modifiers(request, url_args.get("content"))
        response_t.assert_supports_modifiers(mods)
        submodel = self._get_submodel(url_args)
        return response_t(submodel, modifiers=mods)

    def put_submodel(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], map_adapter: MapAdapter, **_kwargs
    ) -> Response:
        new_submodel = HTTPApiDecoder.request_body(request, model.Submodel, is_stripped_request(request))
        if new_submodel.id != url_args["submodel_id"]:
            raise BadRequest(
                f"The id {new_submodel.id!r} in the request body doesn't match the id {url_args['submodel_id']!r} "
                f"in the path!"
            )
        try:
            submodel = self._get_submodel(url_args)
        except NotFound:
            try:
                self.object_store.add(new_submodel)
            except KeyError as e:
                raise Conflict(f"An Identifiable with Identifier {new_submodel.id} already exists!") from e
            created_resource_url = map_adapter.build(
                self.get_submodel, {"submodel_id": new_submodel.id}, force_external=True
            )
            return response_t(new_submodel, status=201, headers={"Location": created_resource_url})
        submodel.update_from(new_submodel)
        self.object_store.commit(submodel)
        return response_t()

    def get_submodel_submodel_elements(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], **_kwargs
    ) -> Response:
        mods = parse_modifiers(request, url_args.get("content"))
        response_t.assert_supports_modifiers(mods)

        # In $path serialization SubmodelElements are mapped 1:n to path items
        # so pagination is needed on the idShortPath encoding, not the SubmodelElements
        if mods.content is Content.PATH:
            return self.get_submodel_submodel_elements_path(mods, request, response_t, url_args)
        submodel_elements, paging_metadata = self._get_submodel_submodel_elements(request, url_args, mods)
        return response_t(SubmodelElementsWrapper(submodel_elements), paging_metadata=paging_metadata, modifiers=mods)

    def get_submodel_submodel_elements_path(
        self, mods: Modifiers, request: Request, response_t: type[APIResponse], url_args: dict
    ) -> Response:
        submodel_elements = self._get_submodel(url_args).submodel_element
        paths = ResultPathJsonEncoder(deep=mods.is_deep).iter_paths(submodel_elements)
        paginated_paths, paging_metadata = self._get_slice(request, paths) # slice on IdShortPaths
        return response_t(list(paginated_paths), paging_metadata=paging_metadata, modifiers=mods)

    def get_submodel_submodel_elements_id_short_path(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], **_kwargs
    ) -> Response:
        mods = parse_modifiers(request, url_args.get("content"))
        response_t.assert_supports_modifiers(mods)
        submodel_element = self._get_submodel_submodel_elements_id_short_path(url_args)

        if mods.content is Content.VALUE:
            if not _has_value_only_representation(submodel_element):
                raise BadRequest(f"SubmodelElement {url_args['id_shorts']} has no ValueOnly representation!")
        elif mods.content is Content.PATH:
            # Leaf elements have no Path representation.
            if not isinstance(submodel_element, _PATH_SUPPORTED_TYPES):
                raise BadRequest(f"SubmodelElement {url_args['id_shorts']} has no Path representation!")
            # The idShortPaths of $path start with the idShort of the requested element, so elements without an
            # idShort (children of a SubmodelElementList) have no Path representation.
            if serializable_id_short(submodel_element) is None:
                raise BadRequest(
                    f"SubmodelElement {url_args['id_shorts']} has no idShort, so it has no Path representation!"
                )
        elif mods.content is Content.METADATA:
            if isinstance(submodel_element, TYPES_WITHOUT_METADATA):
                raise BadRequest(f"SubmodelElement {url_args['id_shorts']} has no Metadata representation!")

        return response_t(submodel_element, modifiers=mods)

    def post_submodel_submodel_elements_id_short_path(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], map_adapter: MapAdapter
    ):
        parent = self._get_submodel_or_nested_submodel_element(url_args)
        if not isinstance(parent, model.UniqueIdShortNamespace):
            raise BadRequest(f"{parent!r} is not a namespace, can't add child submodel element!")
        # TODO: remove the following type: ignore comment when mypy supports abstract types for Type[T]
        # see https://github.com/python/mypy/issues/5374
        new_submodel_element = HTTPApiDecoder.request_body(
            request,
            model.SubmodelElement,  # type: ignore[type-abstract]
            is_stripped_request(request),
        )
        try:
            parent.add_referable(new_submodel_element)
        except model.AASConstraintViolation as e:
            if e.constraint_id != 22:
                raise
            raise Conflict(
                f"SubmodelElement with idShort {new_submodel_element.id_short} already exists within {parent}!"
            )
        self.object_store.commit(self._get_submodel(url_args))
        submodel = self._get_submodel(url_args)
        created_resource_url = map_adapter.build(
            self.get_submodel_submodel_elements_id_short_path,
            {"submodel_id": submodel.id, "id_shorts": new_submodel_element.get_id_short_path_as_a_list()},
            force_external=True,
        )
        return response_t(new_submodel_element, status=201, headers={"Location": created_resource_url})

    def put_submodel_submodel_elements_id_short_path(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], map_adapter: MapAdapter, **_kwargs
    ) -> Response:
        # TODO: remove the following type: ignore comment when mypy supports abstract types for Type[T]
        # see https://github.com/python/mypy/issues/5374
        new_submodel_element = HTTPApiDecoder.request_body(
            request,
            model.SubmodelElement,  # type: ignore[type-abstract]
            is_stripped_request(request),
        )
        id_shorts: List[str] = url_args["id_shorts"]
        submodel = self._get_submodel(url_args)
        try:
            submodel_element = self._get_nested_submodel_element(submodel, id_shorts)
        except NotFound:
            parent = self._get_nested_submodel_element(submodel, id_shorts[:-1]) if len(id_shorts) > 1 else submodel
            namespace = self._expect_namespace(parent, id_shorts[-1])
            if new_submodel_element.id_short != id_shorts[-1]:
                raise BadRequest(
                    f"The idShort {new_submodel_element.id_short!r} in the request body doesn't match the idShort "
                    f"{id_shorts[-1]!r} in the path!"
                )
            namespace.add_referable(new_submodel_element)
            self.object_store.commit(submodel)
            created_resource_url = map_adapter.build(
                self.get_submodel_submodel_elements_id_short_path,
                {"submodel_id": submodel.id, "id_shorts": id_shorts},
                force_external=True,
            )
            return response_t(new_submodel_element, status=201, headers={"Location": created_resource_url})
        # A different idShort would rename the element and move it to a different path. Elements of a
        # SubmodelElementList are addressed by their index instead.
        if not isinstance(submodel_element.parent, model.SubmodelElementList) \
                and new_submodel_element.id_short != submodel_element.id_short:
            raise BadRequest(
                f"The idShort {new_submodel_element.id_short!r} in the request body doesn't match the idShort "
                f"{submodel_element.id_short!r} of the element in the path!"
            )
        submodel_element.update_from(new_submodel_element)
        self.object_store.commit(submodel)
        return response_t()

    def delete_submodel_submodel_elements_id_short_path(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], **_kwargs
    ) -> Response:
        sm_or_se = self._get_submodel_or_nested_submodel_element(url_args)
        parent: model.UniqueIdShortNamespace = self._expect_namespace(sm_or_se.parent, sm_or_se.id_short)
        self._namespace_submodel_element_op(parent, parent.remove_referable, sm_or_se.id_short)
        self.object_store.commit(self._get_submodel(url_args))
        return response_t()

    def get_submodel_submodel_element_attachment(self, request: Request, url_args: Dict, **_kwargs) -> Response:
        submodel_element = self._get_submodel_submodel_elements_id_short_path(url_args)
        if not isinstance(submodel_element, (model.Blob, model.File)):
            raise BadRequest(f"{submodel_element!r} is not a Blob or File, no file content to download!")
        if submodel_element.value is None:
            raise NotFound(f"{submodel_element!r} has no attachment!")

        value: bytes
        if isinstance(submodel_element, model.Blob):
            value = submodel_element.value
        else:
            if not submodel_element.value.startswith("/"):
                raise BadRequest(f"{submodel_element!r} references an external file: {submodel_element.value}")
            bytes_io = io.BytesIO()
            try:
                self.file_store.write_file(submodel_element.value, bytes_io)
            except KeyError:
                raise NotFound(f"No such file: {submodel_element.value}")
            value = bytes_io.getvalue()

        # Blob and File both have the content_type attribute
        return Response(value, content_type=submodel_element.content_type)  # type: ignore[attr-defined]

    def put_submodel_submodel_element_attachment(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], **_kwargs
    ) -> Response:
        submodel_element = self._get_submodel_submodel_elements_id_short_path(url_args)

        # spec allows PUT only for File, not for Blob
        if not isinstance(submodel_element, model.File):
            raise BadRequest(f"{submodel_element!r} is not a File, no file content to update!")
        elif submodel_element.value is not None:
            raise Conflict(f"{submodel_element!r} already references a file!")

        filename = request.form.get("fileName")
        if filename is None:
            raise BadRequest("No 'fileName' specified!")
        elif not filename.startswith("/"):
            raise BadRequest(f"Given 'fileName' doesn't start with a slash (/): {filename}")

        file_storage: Optional[FileStorage] = request.files.get("file")
        if file_storage is None:
            raise BadRequest("Missing file to upload")
        elif file_storage.mimetype != submodel_element.content_type:
            raise werkzeug.exceptions.UnsupportedMediaType(
                f"Request body is of type {file_storage.mimetype!r}, "
                f"while {submodel_element!r} has content_type {submodel_element.content_type!r}!"
            )

        submodel_element.value = self.file_store.add_file(filename, file_storage.stream, submodel_element.content_type)
        self.object_store.commit(self._get_submodel(url_args))
        return response_t()

    def delete_submodel_submodel_element_attachment(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], **_kwargs
    ) -> Response:
        submodel_element = self._get_submodel_submodel_elements_id_short_path(url_args)
        if not isinstance(submodel_element, (model.Blob, model.File)):
            raise BadRequest(f"{submodel_element!r} is not a Blob or File, no file content to delete!")
        elif submodel_element.value is None:
            raise NotFound(f"{submodel_element!r} has no attachment!")

        if isinstance(submodel_element, model.Blob):
            submodel_element.value = None
        else:
            if not submodel_element.value.startswith("/"):
                raise BadRequest(f"{submodel_element!r} references an external file: {submodel_element.value}")
            try:
                self.file_store.delete_file(submodel_element.value)
            except KeyError:
                pass
            submodel_element.value = None

        self.object_store.commit(self._get_submodel(url_args))
        return response_t()

    def get_submodel_submodel_element_qualifiers(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], **_kwargs
    ) -> Response:
        sm_or_se = self._get_submodel_or_nested_submodel_element(url_args)
        qualifier_type = url_args.get("qualifier_type")
        if qualifier_type is None:
            return response_t(list(sm_or_se.qualifier))
        return response_t(self._qualifiable_qualifier_op(sm_or_se, sm_or_se.get_qualifier_by_type, qualifier_type))

    def post_submodel_submodel_element_qualifiers(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], map_adapter: MapAdapter
    ) -> Response:
        sm_or_se = self._get_submodel_or_nested_submodel_element(url_args)
        qualifier = HTTPApiDecoder.request_body(request, model.Qualifier, is_stripped_request(request))
        if sm_or_se.qualifier.contains_id("type", qualifier.type):
            raise Conflict(f"Qualifier with type {qualifier.type} already exists!")
        sm_or_se.qualifier.add(qualifier)
        self.object_store.commit(self._get_submodel(url_args))
        created_resource_url = map_adapter.build(
            self.get_submodel_submodel_element_qualifiers,
            {
                "submodel_id": url_args["submodel_id"],
                "id_shorts": url_args.get("id_shorts") or None,
                "qualifier_type": qualifier.type,
            },
            force_external=True,
        )
        return response_t(qualifier, status=201, headers={"Location": created_resource_url})

    def put_submodel_submodel_element_qualifiers(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], map_adapter: MapAdapter
    ) -> Response:
        sm_or_se = self._get_submodel_or_nested_submodel_element(url_args)
        new_qualifier = HTTPApiDecoder.request_body(request, model.Qualifier, is_stripped_request(request))
        qualifier_type = url_args["qualifier_type"]
        qualifier = self._qualifiable_qualifier_op(sm_or_se, sm_or_se.get_qualifier_by_type, qualifier_type)
        qualifier_type_changed = qualifier_type != new_qualifier.type
        if qualifier_type_changed and sm_or_se.qualifier.contains_id("type", new_qualifier.type):
            raise Conflict(f"A qualifier of type {new_qualifier.type!r} already exists for {sm_or_se!r}")
        sm_or_se.remove_qualifier_by_type(qualifier.type)
        sm_or_se.qualifier.add(new_qualifier)
        self.object_store.commit(self._get_submodel(url_args))
        if qualifier_type_changed:
            created_resource_url = map_adapter.build(
                self.get_submodel_submodel_element_qualifiers,
                {
                    "submodel_id": url_args["submodel_id"],
                    "id_shorts": url_args.get("id_shorts") or None,
                    "qualifier_type": new_qualifier.type,
                },
                force_external=True,
            )
            return response_t(new_qualifier, status=201, headers={"Location": created_resource_url})
        return response_t(new_qualifier)

    def delete_submodel_submodel_element_qualifiers(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], **_kwargs
    ) -> Response:
        sm_or_se = self._get_submodel_or_nested_submodel_element(url_args)
        qualifier_type = url_args["qualifier_type"]
        self._qualifiable_qualifier_op(sm_or_se, sm_or_se.remove_qualifier_by_type, qualifier_type)
        self.object_store.commit(self._get_submodel(url_args))
        return response_t()

    # --------- CONCEPT DESCRIPTION ROUTES ---------
    def get_concept_description_all(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], **_kwargs
    ) -> Response:
        mods = parse_modifiers(request)
        if not mods.is_deep:
            raise BadRequest("Parameter 'level=core' is not allowed for ConceptDescriptions.")
        concept_descriptions: Iterator[model.ConceptDescription] = self._get_all_obj_of_type(model.ConceptDescription)
        concept_descriptions, paging_metadata = self._get_slice(request, concept_descriptions)
        return response_t(list(concept_descriptions), paging_metadata=paging_metadata)

    def post_concept_description(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], map_adapter: MapAdapter
    ) -> Response:
        concept_description = HTTPApiDecoder.request_body(
            request, model.ConceptDescription, is_stripped_request(request)
        )
        try:
            self.object_store.add(concept_description)
        except KeyError as e:
            raise Conflict(f"ConceptDescription with Identifier {concept_description.id} already exists!") from e
        created_resource_url = map_adapter.build(
            self.get_concept_description, {"concept_id": concept_description.id}, force_external=True
        )
        return response_t(concept_description, status=201, headers={"Location": created_resource_url})

    def get_concept_description(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], **_kwargs
    ) -> Response:
        mods = parse_modifiers(request)
        if not mods.is_deep:
            raise BadRequest("Parameter 'level=core' is not allowed for ConceptDescriptions.")
        concept_description = self._get_concept_description(url_args)
        return response_t(concept_description)

    def put_concept_description(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], map_adapter: MapAdapter, **_kwargs
    ) -> Response:
        new_concept_description = HTTPApiDecoder.request_body(
            request, model.ConceptDescription, is_stripped_request(request)
        )
        if new_concept_description.id != url_args["concept_id"]:
            raise BadRequest(
                f"The id {new_concept_description.id!r} in the request body doesn't match the id "
                f"{url_args['concept_id']!r} in the path!"
            )
        try:
            concept_description = self._get_concept_description(url_args)
        except NotFound:
            try:
                self.object_store.add(new_concept_description)
            except KeyError as e:
                raise Conflict(f"An Identifiable with Identifier {new_concept_description.id} already exists!") from e
            created_resource_url = map_adapter.build(
                self.get_concept_description, {"concept_id": new_concept_description.id}, force_external=True
            )
            return response_t(new_concept_description, status=201, headers={"Location": created_resource_url})
        concept_description.update_from(new_concept_description)
        self.object_store.commit(concept_description)
        return response_t()

    def delete_concept_description(
        self, request: Request, url_args: Dict, response_t: Type[APIResponse], **_kwargs
    ) -> Response:
        self.object_store.remove(self._get_concept_description(url_args))
        return response_t()


if __name__ == "__main__":
    from basyx.aas.examples.data.example_aas import create_full_example
    from werkzeug.serving import run_simple

    run_simple(
        "localhost",
        8080,
        WSGIApp(create_full_example(), aasx.DictSupplementaryFileContainer()),
        use_debugger=True,
        use_reloader=True,
    )
