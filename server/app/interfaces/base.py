# Copyright (c) 2026 the Eclipse BaSyx Authors
#
# This program and the accompanying materials are made available under the terms of the MIT License, available in
# the LICENSE file of this project.
#
# SPDX-License-Identifier: MIT
import abc
import datetime
import enum
import io
import itertools
import json
from typing import (
    Any,
    Callable,
    ClassVar,
    Dict,
    Final,
    Iterable,
    Iterator,
    List,
    Mapping,
    Optional,
    Tuple,
    Type,
    TypeVar,
    Union,
)

import werkzeug.exceptions
import werkzeug.routing
import werkzeug.utils
from basyx.aas import model
from basyx.aas.adapter import _ordering
from basyx.aas.adapter._generic import XML_NS_MAP
from basyx.aas.adapter.json import MetadataJsonEncoder, PathJsonEncoder, ReferenceJsonEncoder, ValueOnlyJsonEncoder
from basyx.aas.adapter.xml import XMLConstructables, read_aas_xml_element, xml_serialization
from basyx.aas.model import AbstractObjectStore
from basyx.aas.model.datatypes import NonNegativeInteger
from lxml import etree
from werkzeug import Request, Response
from werkzeug.exceptions import BadRequest, NotFound
from werkzeug.routing import MapAdapter

import app.model
from app.adapter import (
    Content,
    Modifiers,
    ServerAASToJsonEncoder,
    ServerStrictAASFromJsonDecoder,
    ServerStrictStrippedAASFromJsonDecoder,
)
from app.model import AssetAdministrationShellDescriptor, AssetLink, SubmodelDescriptor
from app.util.converters import base64url_decode

from . import _string_constraints

# The following string aliases are constrained by the decorator functions defined in the string_constraints module,
# wherever they are used for an instances attributes.
CodeType = str
ShortIdType = str
LocatorType = str
TextType = str
SchemeType = str

T = TypeVar("T")

JSON_CONTENT_TYPE: Final[str] = "application/json"
AASX_CONTENT_TYPE: Final[str] = "application/asset-administration-shell-package+xml"


@enum.unique
class MessageType(enum.Enum):
    UNDEFINED = enum.auto()
    INFO = enum.auto()
    WARNING = enum.auto()
    ERROR = enum.auto()
    EXCEPTION = enum.auto()

    def __str__(self):
        return self.name.capitalize()


@_string_constraints.constrain_code_type("code")
class Message:
    def __init__(
        self,
        code: CodeType,
        text: str,
        message_type: MessageType = MessageType.UNDEFINED,
        timestamp: Optional[datetime.datetime] = None,
    ):
        self.code: CodeType = code
        self.text: str = text
        self.message_type: MessageType = message_type
        self.timestamp: datetime.datetime = (
            timestamp if timestamp is not None else datetime.datetime.now(datetime.timezone.utc)
        )


class Result:
    def __init__(self, success: bool, messages: Optional[List[Message]] = None):
        if messages is None:
            messages = []
        self.success: bool = success
        self.messages: List[Message] = messages


ResponseData = Union[Result, object, List[object]]


class PagingMetadata:
    def __init__(self, cursor: Optional[str] = None):
        self.cursor = cursor


class APIResponse(abc.ABC, Response):
    @abc.abstractmethod
    def __init__(
        self,
        obj: Optional[ResponseData] = None,
        paging_metadata: Optional[PagingMetadata] = None,
        modifiers: Optional[Modifiers] = None,
        *args,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        if modifiers is not None:
            self.assert_supports_modifiers(modifiers)
        if obj is None:
            self.status_code = 204
        else:
            self.data = self.serialize(obj, paging_metadata, modifiers)

    @abc.abstractmethod
    def serialize(
        self,
        obj: ResponseData,
        paging_metadata: Optional[PagingMetadata],
        modifiers: Optional[Modifiers]
    ) -> str:
        pass

    @classmethod
    @abc.abstractmethod
    def assert_supports_modifiers(cls, mods: Modifiers) -> None:
        """
        Ensures the response format supports the requested serialization modifiers. Can be used to fast-fail on
        unsupported combinations of modifiers, even before object, retrieval.
        """


class JsonResponse(APIResponse):
    def __init__(self, *args, content_type="application/json", **kwargs):
        super().__init__(*args, **kwargs, content_type=content_type)

    @classmethod
    def assert_supports_modifiers(cls, mods: Modifiers) -> None:
        # JSON supports all serialization formats and modifiers
        return

    def serialize(
        self,
        obj: ResponseData,
        paging_metadata: Optional[PagingMetadata],
        modifiers: Optional[Modifiers]
    ) -> str:
        if modifiers is not None:
            encoder_cls, encoder_kwargs = pick_encoder(modifiers)
        else:
            encoder_cls = ResultToJsonEncoder
            encoder_kwargs = {}
        if paging_metadata is None:
            data = obj
        else:
            data = {"paging_metadata": paging_metadata, "result": obj}
        return json.dumps(data, cls=encoder_cls, separators=(",", ":"), **encoder_kwargs)


class XmlResponse(APIResponse):
    def __init__(self, *args, content_type="application/xml", **kwargs):
        super().__init__(*args, **kwargs, content_type=content_type)

    @classmethod
    def assert_supports_modifiers(cls, mods: Modifiers) -> None:
        """
        XML only supports the Normal and Reference serialization, Normal requires ``extent=WithBLOBValue`` and
        ``level=deep``. Supporting XML is a BaSyx Python SDK extension, as the specification only defines JSON.
        """
        if mods.content is Content.REFERENCE:
            return
        if mods.content is not Content.NORMAL:
            raise werkzeug.exceptions.NotAcceptable(
                f"The requested content type is not supported by /${mods.content.value}. "
                "Use 'application/json' instead."
            )
        if not mods.is_deep:
            raise werkzeug.exceptions.NotAcceptable(
                "The requested content type is not supported with ?level=core. Use 'application/json' instead."
            )
        if not mods.is_with_blob:
            raise werkzeug.exceptions.NotAcceptable(
                "The requested content type is not supported with ?extent=WithoutBlobValue. "
                "Use 'application/json' instead."
            )

    def serialize(
        self,
        obj: ResponseData,
        paging_metadata: Optional[PagingMetadata],
        modifiers: Optional[Modifiers]
    ) -> str:
        root_elem = etree.Element("response", nsmap=XML_NS_MAP)
        if paging_metadata is not None and paging_metadata.cursor is not None:
            root_elem.set("cursor", str(paging_metadata.cursor))
        if isinstance(obj, Result):
            result_elem = self.result_to_xml(obj, **XML_NS_MAP)
            for child in result_elem:
                root_elem.append(child)
        elif isinstance(obj, list) or isinstance(obj, SubmodelElementsWrapper):
            # There is no Reference encoder for XML, so Referables are converted to their ModelReference beforehand
            if modifiers is not None and modifiers.content is Content.REFERENCE:
                obj = [model.ModelReference.from_referable(item) for item in obj if isinstance(item, model.Referable)]
            for item in obj:
                item_elem = xml_serialization.object_to_xml_element(item)
                root_elem.append(item_elem)
        else:
            if modifiers is not None and modifiers.content is Content.REFERENCE:
                obj = model.ModelReference.from_referable(obj) if isinstance(obj, model.Referable) else None
            obj_elem = xml_serialization.object_to_xml_element(obj)
            for child in obj_elem:
                root_elem.append(child)
        etree.cleanup_namespaces(root_elem)
        xml_str = etree.tostring(root_elem, xml_declaration=True, encoding="utf-8")
        return xml_str  # type: ignore[return-value]

    @classmethod
    def result_to_xml(cls, result: Result, **kwargs) -> etree._Element:
        result_elem = etree.Element("result", **kwargs)
        success_elem = etree.Element("success")
        success_elem.text = xml_serialization.boolean_to_xml(result.success)
        messages_elem = etree.Element("messages")
        for message in result.messages:
            messages_elem.append(cls.message_to_xml(message))

        result_elem.append(success_elem)
        result_elem.append(messages_elem)
        return result_elem

    @classmethod
    def message_to_xml(cls, message: Message) -> etree._Element:
        message_elem = etree.Element("message")
        message_type_elem = etree.Element("messageType")
        message_type_elem.text = str(message.message_type)
        text_elem = etree.Element("text")
        text_elem.text = message.text
        code_elem = etree.Element("code")
        code_elem.text = message.code
        timestamp_elem = etree.Element("timestamp")
        timestamp_elem.text = message.timestamp.isoformat()

        message_elem.append(message_type_elem)
        message_elem.append(text_elem)
        message_elem.append(code_elem)
        message_elem.append(timestamp_elem)
        return message_elem


class XmlResponseAlt(XmlResponse):
    def __init__(self, *args, content_type="text/xml", **kwargs):
        super().__init__(*args, **kwargs, content_type=content_type)


RESPONSE_TYPES: Final[Mapping[str, Type[APIResponse]]] = {
    JSON_CONTENT_TYPE: JsonResponse,
    "application/xml": XmlResponse,
    "text/xml": XmlResponseAlt,
}

# content type served if the client states no preference
DEFAULT_CONTENT_TYPE: Final[str] = JSON_CONTENT_TYPE


class SubmodelElementsWrapper(Iterable[model.SubmodelElement]):
    """
    Marks an iterable of ``SubmodelElement``s as the result of a ``.../submodel-elements`` route, so that each result
    encoder can apply the representation of its serialization format to the listing as a whole.
    """

    def __init__(self, elements: Iterable[model.SubmodelElement]):
        self.elements = elements

    def __iter__(self):
        return iter(self.elements)


class ResultJsonMixin(json.JSONEncoder):
    """
    Serialization of the server's response objects. Combined with an encoder of the requested serialization format,
    which handles everything else. It has to precede that encoder in the bases, as not all of them call
    ``super().default()``.
    """

    @classmethod
    def _result_to_json(cls, result: Result) -> Dict[str, object]:
        return {"success": result.success, "messages": result.messages}

    @classmethod
    def _message_to_json(cls, message: Message) -> Dict[str, object]:
        return {
            "messageType": message.message_type,
            "text": message.text,
            "code": message.code,
            "timestamp": message.timestamp.isoformat(),
        }

    @classmethod
    def _paging_metadata_to_json(cls, metadata: PagingMetadata) -> Dict[str, object]:
        json_result: Dict[str, object] = dict()
        if metadata.cursor is not None:
            json_result["cursor"] = str(metadata.cursor)
        return json_result

    def _submodel_elements_wrapper_to_json(self, obj: SubmodelElementsWrapper) -> object:
        return list(obj)

    def default(self, obj: object) -> object:
        if isinstance(obj, Result):
            return self._result_to_json(obj)
        if isinstance(obj, Message):
            return self._message_to_json(obj)
        if isinstance(obj, MessageType):
            return str(obj)
        if isinstance(obj, PagingMetadata):
            return self._paging_metadata_to_json(obj)
        if isinstance(obj, SubmodelElementsWrapper):
            return self._submodel_elements_wrapper_to_json(obj)
        return super().default(obj)


class ResultToJsonEncoder(ResultJsonMixin, ServerAASToJsonEncoder):
    pass


class NoBlobValueResultToJsonEncoder(ResultToJsonEncoder):
    with_blob_value = False


class ResultMetadataJsonEncoder(ResultJsonMixin, MetadataJsonEncoder):
    pass


class ResultReferenceJsonEncoder(ResultJsonMixin, ReferenceJsonEncoder):
    pass


class ResultValueOnlyJsonEncoder(ResultJsonMixin, ValueOnlyJsonEncoder):
    """
    ValueOnly serialization. A ``.../submodel-elements`` listing is serialized as one ValueOnly object with the
    idShorts as names, like the ValueOnly representation of a Submodel (``GetSubmodelElementsValueResult``).
    """

    def _submodel_elements_wrapper_to_json(self, obj: SubmodelElementsWrapper) -> object:
        return self._submodel_element_iterable_to_value_only(obj)


class NoBlobValueResultValueOnlyJsonEncoder(ResultValueOnlyJsonEncoder):
    with_blob_value = False


class ResultPathJsonEncoder(ResultJsonMixin, PathJsonEncoder):

    def iter_paths(self, elements: Iterable[model.SubmodelElement]) -> Iterator[str]:
        """
        Lazily yields the idShortPaths of the given elements and their children, one top-level element at a time, so
        that pagination does not need to compute the paths behind the requested page.
        """
        for element in sorted(elements, key=_ordering.referable_sort_key):
            paths: List[str] = []
            self._append_children(paths, [element], prefix=[])
            yield from paths


def pick_encoder(mods: Modifiers) -> Tuple[Type[ResultJsonMixin], Dict[str, Any]]:
    """Pick a JSON encoder class + encoder-constructor kwargs for the given modifier combination.

    Encoders that take per-request axis state (e.g. ``deep``) receive it via kwargs here;
    ``json.dumps`` forwards them into the encoder's ``__init__``.
    """
    encoder: Type[ResultJsonMixin]
    match mods.content:
        case Content.NORMAL:
            encoder = ResultToJsonEncoder if mods.is_with_blob else NoBlobValueResultToJsonEncoder
            return encoder, {"deep": mods.is_deep}
        case Content.METADATA:
            return ResultMetadataJsonEncoder, {}
        case Content.VALUE:
            encoder = ResultValueOnlyJsonEncoder if mods.is_with_blob else NoBlobValueResultValueOnlyJsonEncoder
            return encoder, {"deep": mods.is_deep}
        case Content.REFERENCE:
            return ResultReferenceJsonEncoder, {}
        case Content.PATH:
            return ResultPathJsonEncoder, {"deep": mods.is_deep}


class BaseWSGIApp:
    url_map: werkzeug.routing.Map
    # content types an endpoint serves in addition to the RESPONSE_TYPES, by the name of the endpoint
    ENDPOINT_CONTENT_TYPES: ClassVar[Mapping[str, Tuple[str, ...]]] = {}

    # TODO: the parameters can be typed via builtin wsgiref with Python 3.11+
    def __call__(self, environ, start_response) -> Iterable[bytes]:
        response: Response = self.handle_request(Request(environ))
        return response(environ, start_response)

    @classmethod
    def _get_slice(cls, request: Request, iterator: Iterable[T]) -> Tuple[Iterator[T], Optional[PagingMetadata]]:
        limit_str = request.args.get("limit", default="100")
        cursor_str = request.args.get("cursor", default="1")
        try:
            limit, cursor = (
                NonNegativeInteger(int(limit_str)),
                NonNegativeInteger(int(cursor_str) - 1),
            )  # cursor is 1-indexed
        except ValueError:
            raise BadRequest("Limit must be a positive integer, cursor must be positive!")
        if limit < 1:
            raise BadRequest("Limit must be a positive integer, cursor must be positive!")
        start_index = cursor
        end_index = cursor + limit
        items = list(itertools.islice(iterator, start_index, end_index + 1))
        has_more = len(items) > limit
        paginated_slice = iter(items[:limit])
        next_cursor = str(cursor + limit + 1) if has_more else None

        paging_metadata = PagingMetadata(cursor=next_cursor)
        return paginated_slice, paging_metadata

    def handle_request(self, request: Request):
        map_adapter: MapAdapter = self.url_map.bind_to_environ(request.environ)
        # the content types an endpoint accepts are only known once the route is matched
        response_t: Type[APIResponse] = JsonResponse
        try:
            try:
                endpoint, values = map_adapter.match()
            except werkzeug.exceptions.HTTPException:
                response_t = self.get_response_type(request)
                raise
            response_t = self.get_response_type(request, self.ENDPOINT_CONTENT_TYPES.get(endpoint.__name__, ()))
            return endpoint(request, values, response_t=response_t, map_adapter=map_adapter)

        # any raised error that leaves this function will cause a 500 internal server error
        # so catch raised http exceptions and return them
        except werkzeug.exceptions.HTTPException as e:
            return self.http_exception_to_response(e, response_t)

    @staticmethod
    def get_response_type(request: Request, own_content_types: Tuple[str, ...] = ()) -> Type[APIResponse]:
        # endpoints build the responses of their own content types themselves, thus their errors are returned as JSON
        return RESPONSE_TYPES.get(get_content_type(request, own_content_types), JsonResponse)

    @staticmethod
    def http_exception_to_response(
        exception: werkzeug.exceptions.HTTPException, response_type: Type[APIResponse]
    ) -> APIResponse:
        headers = exception.get_headers()
        location = exception.get_response().location
        if location is not None:
            headers.append(("Location", location))
        if exception.code and exception.code >= 400:
            message = Message(
                type(exception).__name__,
                exception.description if exception.description is not None else "",
                MessageType.ERROR,
            )
            result = Result(False, [message])
        else:
            result = Result(False)
        return response_type(result, status=exception.code, headers=headers)


class ObjectStoreWSGIApp(BaseWSGIApp):
    object_store: AbstractObjectStore

    def _get_all_obj_of_type(self, type_: Type[T]) -> Iterator[T]:
        for obj in self.object_store:
            if isinstance(obj, type_):
                yield obj

    def _get_obj_ts(self, identifier: model.Identifier, type_: Type[T]) -> T:
        identifiable = self.object_store.get(identifier)
        if not isinstance(identifiable, type_):
            raise NotFound(f"No {type_.__name__} with {identifier} found!")
        return identifiable


class HTTPApiDecoder:
    # these are the types we can construct (well, only the ones we need)
    type_constructables_map = {
        model.AssetAdministrationShell: XMLConstructables.ASSET_ADMINISTRATION_SHELL,
        model.AssetInformation: XMLConstructables.ASSET_INFORMATION,
        model.ModelReference: XMLConstructables.MODEL_REFERENCE,
        model.SpecificAssetId: XMLConstructables.SPECIFIC_ASSET_ID,
        model.Qualifier: XMLConstructables.QUALIFIER,
        model.Submodel: XMLConstructables.SUBMODEL,
        model.SubmodelElement: XMLConstructables.SUBMODEL_ELEMENT,
        model.Reference: XMLConstructables.REFERENCE,
        model.ConceptDescription: XMLConstructables.CONCEPT_DESCRIPTION,
    }

    @classmethod
    def check_type_support(cls, type_: type):
        tolerated_types = (
            AssetAdministrationShellDescriptor,
            SubmodelDescriptor,
            AssetLink,
        )
        if type_ not in cls.type_constructables_map and type_ not in tolerated_types:
            raise TypeError(f"Parsing {type_} is not supported!")

    @classmethod
    def assert_type(cls, obj: object, type_: Type[T]) -> T:
        if not isinstance(obj, type_):
            raise BadRequest(f"Object {obj!r} is not of type {type_.__name__}!")
        return obj

    @classmethod
    def json_list(cls, data: Union[str, bytes], expect_type: Type[T], stripped: bool, expect_single: bool) -> List[T]:
        cls.check_type_support(expect_type)
        decoder: Type[ServerStrictAASFromJsonDecoder] = (
            ServerStrictStrippedAASFromJsonDecoder if stripped else ServerStrictAASFromJsonDecoder
        )
        try:
            parsed = json.loads(data, cls=decoder)
            if isinstance(parsed, list) and expect_single:
                raise BadRequest(f"Expected a single object of type {expect_type.__name__}, got {parsed!r}!")
            if not isinstance(parsed, list) and not expect_single:
                raise BadRequest(f"Expected List[{expect_type.__name__}], got {parsed!r}!")
            parsed = [parsed] if not isinstance(parsed, list) else parsed

            # TODO: the following is ugly, but necessary because references aren't self-identified objects
            #  in the json schema
            # TODO: json deserialization will always create an ModelReference[Submodel], xml deserialization determines
            #  that automatically
            mapping = {
                model.ModelReference: decoder._construct_model_reference,
                model.AssetInformation: decoder._construct_asset_information,
                model.SpecificAssetId: decoder._construct_specific_asset_id,
                model.Reference: decoder._construct_reference,
                model.Qualifier: decoder._construct_qualifier,
                app.model.AssetAdministrationShellDescriptor: decoder._construct_asset_administration_shell_descriptor,
                app.model.SubmodelDescriptor: decoder._construct_submodel_descriptor,
                app.model.AssetLink: decoder._construct_asset_link,
            }

            constructor: Optional[Callable[..., T]] = mapping.get(expect_type)  # type: ignore[assignment]
            args = []
            if expect_type is model.ModelReference:
                args.append(model.Submodel)

            if constructor is not None:
                # construct elements that aren't self-identified
                return [constructor(obj, *args) for obj in parsed]

        except (KeyError, ValueError, TypeError, json.JSONDecodeError, model.AASConstraintViolation) as e:
            raise BadRequest(str(e)) from e

        return [cls.assert_type(obj, expect_type) for obj in parsed]

    @classmethod
    def base64url_json_list(cls, data: str, expect_type: Type[T], stripped: bool, expect_single: bool) -> List[T]:
        data = base64url_decode(data)
        return cls.json_list(data, expect_type, stripped, expect_single)

    @classmethod
    def json(cls, data: Union[str, bytes], expect_type: Type[T], stripped: bool) -> T:
        return cls.json_list(data, expect_type, stripped, True)[0]

    @classmethod
    def base64url_json(cls, data: str, expect_type: Type[T], stripped: bool) -> T:
        data = base64url_decode(data)
        return cls.json_list(data, expect_type, stripped, True)[0]

    @classmethod
    def xml(cls, data: bytes, expect_type: Type[T], stripped: bool) -> T:
        cls.check_type_support(expect_type)
        try:
            xml_data = io.BytesIO(data)
            rv = read_aas_xml_element(
                xml_data, cls.type_constructables_map[expect_type], stripped=stripped, failsafe=False
            )
        except (KeyError, ValueError) as e:
            # xml deserialization creates an error chain. since we only return one error, return the root cause
            f: BaseException = e
            while f.__cause__ is not None:
                f = f.__cause__
            raise BadRequest(str(f)) from e
        except (etree.XMLSyntaxError, model.AASConstraintViolation) as e:
            raise BadRequest(str(e)) from e
        return cls.assert_type(rv, expect_type)

    @classmethod
    def request_body(cls, request: Request, expect_type: Type[T], stripped: bool) -> T:
        """
        TODO: werkzeug documentation recommends checking the content length before retrieving the body to prevent
              running out of memory. but it doesn't state how to check the content length
              also: what would be a reasonable maximum content length? the request body isn't limited by the xml/json
              schema
            In the meeting (25.11.2020) we discussed, this may refer to a reverse proxy in front of this WSGI app,
            which should limit the maximum content length.
        """
        valid_content_types = ("application/json", "application/xml", "text/xml")

        if request.mimetype not in valid_content_types:
            raise werkzeug.exceptions.UnsupportedMediaType(
                f"Invalid content-type: {request.mimetype}! Supported types: " + ", ".join(valid_content_types)
            )

        if request.mimetype == "application/json":
            return cls.json(request.get_data(), expect_type, stripped)
        return cls.xml(request.get_data(), expect_type, stripped)

    @classmethod
    def request_body_list(cls, request: Request, expect_type: Type[T], stripped: bool) -> List[T]:
        """
        Deserializes the request body to an instance (or list of instances)
        of the expected type.
        """
        # TODO: Refactor this method and request_body to avoid code duplication
        valid_content_types = ("application/json", "application/xml", "text/xml")

        if request.mimetype not in valid_content_types:
            raise werkzeug.exceptions.UnsupportedMediaType(
                f"Invalid content-type: {request.mimetype}! Supported types: " + ", ".join(valid_content_types)
            )

        if request.mimetype == "application/json":
            raw_data = request.get_data()
            try:
                parsed = json.loads(raw_data)
            except Exception as e:
                raise werkzeug.exceptions.BadRequest(f"Invalid JSON: {e}")
            # Prüfe, ob parsed ein Array ist:
            if isinstance(parsed, list):
                # Für jedes Element wird die Konvertierung angewandt.
                return [cls._convert_single_json_item(item, expect_type, stripped) for item in parsed]  # type: ignore
            else:
                return [cls._convert_single_json_item(parsed, expect_type, stripped)]
        else:
            return [cls.xml(request.get_data(), expect_type, stripped)]

    @classmethod
    def _convert_single_json_item(cls, data: Any, expect_type: Type[T], stripped: bool) -> T:
        """
        Converts a single JSON-Object (as a Python-Dict) to an object of type expect_type.
        Here the dictionary is first serialized back to a JSON-string and returned as bytes.
        """
        json_bytes = json.dumps(data).encode("utf-8")
        return cls.json(json_bytes, expect_type, stripped)


def get_content_type(request: Request, own_content_types: Tuple[str, ...] = ()) -> str:
    """
    Determine the content type to serve, based on the Accept header of the request.

    :param own_content_types: Content types the endpoint serves in addition to the :data:`RESPONSE_TYPES`
    :raises NotAcceptable: If the client accepts none of the content types
    """
    if len(request.accept_mimetypes) == 0 or request.accept_mimetypes.best in (None, "*/*"):
        return DEFAULT_CONTENT_TYPE
    content_types = (*RESPONSE_TYPES, *own_content_types)
    content_type = request.accept_mimetypes.best_match(content_types)
    if content_type is None:
        raise werkzeug.exceptions.NotAcceptable(
            "This server supports the following content types: " + ", ".join(content_types)
        )
    return content_type


def is_stripped_request(request: Request) -> bool:
    """
    Determines whether a request body is to be parsed as stripped object (``level=core``). Only used for parsing
    request bodies, responses are serialized according to :func:`~app.adapter.modifiers.parse_modifiers`.
    """
    # TODO: replace by parse_modifiers, see #650
    level = request.args.get("level")
    if level not in {"deep", "core", None}:
        raise BadRequest(f"Level {level} is not a valid level!")
    extent = request.args.get("extent")
    if extent is not None:
        raise werkzeug.exceptions.NotImplemented("The parameter extent is not yet implemented for this server!")
    return level == "core"
