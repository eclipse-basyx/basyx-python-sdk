# Eclipse BaSyx Python SDK - HTTP Server

This package contains a Dockerfile to spin up an exemplary HTTP/REST server following the [Specification of the AAS Part 2 API][6] with ease.
The server currently implements the following interfaces:

- [Asset Administration Shell Repository Service][4]
- [Submodel Repository Service][5]
- [Asset Administration Shell Registry Service][12]
- [Submodel Registry Service][14]
- [Discovery Service][13]

It uses the [HTTP API][1] and the [*AASX*][7], [*JSON*][8], and [*XML*][9] Adapters of the [BaSyx Python SDK][3], to serve regarding files from a given directory.
The files are only read, changes won't persist.

Alternatively, the container can also be told to use the [Local-File Backend][2] instead, which stores Asset Administration Shells (AAS) and Submodels as individual *JSON* files and allows for persistent changes (except supplementary files, i.e. files referenced by `File` SubmodelElements).
See [below](#options) on how to configure this.

## Docker Hub

Pre-built images are published to [Docker Hub][11] on every release.
Pull the latest version via:
```
$ docker pull eclipsebasyx/basyx-python-repository:latest
```

Or pin to a specific release by replacing `<version>` with the desired release number:
```
$ docker pull eclipsebasyx/basyx-python-repository:<version>
```

## Building

If you need to build an image locally (e.g. for development) run the following build command in this directory:
```
$ docker build -t basyx-python-repository -f docker/repository/Dockerfile --build-context sdk=../sdk --build-context license=.. .
```
Note that the image is built from the `server` directory. The local `sdk` directory is passed in as an additional build context named `sdk`.
To include the package license, a second additional build context `license` passes in the repository root.

Note that when cloning this repository on Windows, Git may convert the line separators to CRLF. This breaks [`entrypoint.sh`](docker/common/entrypoint.sh) and [`stop-supervisor.sh`](docker/common/stop-supervisor.sh). Ensure both files use LF line separators (`\n`) before building. 

## Running

### Storage

The repository and registry servers make use of two directories:

- **`/input`** - *start-up data*: Directory from which the server loads its start-up data during start-up. The repository server loads AAS and Submodel files in *AASX*, *JSON* or *XML* format, while the registry server loads AAS and Submodel descriptors from *JSON* files only. The server will not modify these files.
- **`/storage`** - *persistent store*: Directory where the server's data is stored as individual *JSON* files if the server is [configured](#options) for persistence. The repository server stores AAS and Submodels, while the registry server stores AAS and Submodel descriptors. The server will modify these files.

The directories can be mapped via the `-v` option from another image or a local directory.
To mount the host directories into the container, `-v ./input:/input -v ./storage:/storage` can be used.
Both local directories `./input` and `./storage` will be created in the current working directory, if they don't already exist.

### Port

The HTTP server inside the container listens on port 80 by default.
To expose it on the host on port 8080, use the option `-p 8080:80` when running it.

### Options

The container can be configured via environment variables. The most important ones are summarised below:

| Variable              | Description                                                                                                                                                                                                                                                                                                                                                                    | Default      |
|-----------------------|--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|--------------|
| `API_BASE_PATH`       | Base path under which the API is served. Overrides the default from `app/config.toml`.                                                                                                                                                                                                                                                                                          | `/api/v3.1`  |
| `INPUT`               | Path inside the container pointing to the directory from which the server takes its start-up data. The repository server takes *AASX*, *JSON* and *XML* files, while the registry server takes AAS/Submodel descriptors from *JSON* files only.                                                                                                                                | `/input`     |
| `STORAGE`             | Path inside the container pointing to the directory used by the repository or registry server to persistently store data (*JSON*).                                                                                                                                                                                                                                             | `/storage`   |
| `STORAGE_PERSISTENCY` | Flag to enable data persistence via the [LocalFileBackend][2]. AAS/Submodels (repository server) or AAS/Submodel descriptors (registry server) are stored as *JSON* files in the directory specified by `STORAGE`. Supplementary files, i.e. files referenced by `File` SubmodelElements, are not stored. If disabled, any changes made via the API are only stored in memory. | `False`      |
| `STORAGE_OVERWRITE`   | Flag to enable storage overwrite if `STORAGE_PERSISTENCY` is enabled. Any AAS/Submodel from the `INPUT` directory already present in the LocalFileBackend replaces its existing version. If disabled, the existing version is kept.                                                                                                                                            | `False`      |


This implies the following start-up behaviour:

- Any AAS/Submodel found in `INPUT` is loaded during start-up.
- If `STORAGE_PERSISTENCY = True`:
  - Any AAS/Submodel *not* present in the LocalFileBackend is added to it.
  - Any AAS/Submodel *already present* is skipped, unless `STORAGE_OVERWRITE = True`, in which case it is replaced.
- Supplementary files (e.g., `File` SubmodelElements) are never persisted by the LocalFileBackend.

## Building and Running the Image with Docker Compose

Example configurations can be found in the `./example_configurations` directory.
Each example has a `compose.yml` that pulls the pre-built images from DockerHub (`docker compose up`)
and a `compose.dev.yml` that builds the images locally from source (`docker compose -f compose.dev.yml up`).

Currently, we offer: 

- [combined](example_configurations/combined/README.md): Repository, registry and discovery server together
- [repository_standalone](example_configurations/repository_standalone/README.md): Standalone repository server
- [registry_standalone](example_configurations/registry_standalone/README.md): Standalone registry server
- [discovery_standalone](example_configurations/discovery_standalone/README.md): Standalone discovery server

## Testing

See [`test/README.md`](test/README.md) for an overview of the server's test suite (endpoint tests, shared-logic
tests, entrypoint tests and Docker integration tests) and how to write and run tests against it. For the exact
commands to run the checks locally before opening a Pull Request, see
[`CONTRIBUTING.md`](../CONTRIBUTING.md#testing-the-server).

## Running without Docker (Debugging Only)

The server can also be run directly on the host system without Docker, NGINX and supervisord. Although this is not suitable for production, it may be useful for debugging.

> [!warning]
> Not supported for production systems!

1. Install the local SDK and the local server package.
   ```bash
   $ pip install ../sdk
   $ pip install .
   ```

2. Run the server by executing the main function in [`./app/interfaces/repository.py`](./app/interfaces/repository.py).
   ```bash
   $ python -m app.interfaces.repository
   ```

The server can be accessed at http://localhost:8080/api/v3.1/ from your host system. 

## Serialization Modifiers
All serialization modifiers of the specification are implemented for the Submodel Repository routes (`$reference`
also for the Asset Administration Shell Repository routes):

- Content (`$metadata`, `$value`, `$reference`, `$path`)
- Level (`?level=deep`, `?level=core`)
- Extent (`?extent=WithBLOBValue`, `?extent=WithoutBLOBValue`)

All combinations are supported with `Accept: application/json`. With `Accept: application/xml`, the server supports
the Normal serialization with `?extent=WithBLOBValue` and `?level=deep` (the default), as well as `$reference`. All
other combinations are rejected with `406 Not Acceptable`. Note that the specification only defines JSON for these
routes, so XML support is an extension of this server.

## Currently Unimplemented
Several features and routes are currently not supported:

- Correlation ID: Not implemented because it was deemed unnecessary for this server.

- Extent Parameter (`withBlobValue/withoutBlobValue`):
   Not implemented due to the lack of support in JSON/XML serialization.

- Serialization and Description Routes:
   - `/serialization`
   - `/description`
   These routes are not implemented at this time.

- Value, Path, and PATCH Routes:
   - All `/…/value$`, `/…/path$`, and `PATCH` routes are currently not implemented.

- Operation Invocation Routes: The following routes are not implemented because operation invocation
   is not yet supported by the `basyx-python-sdk`:
   - `POST /submodels/{submodelIdentifier}/submodel-elements/{idShortPath}/invoke`
   - `POST /submodels/{submodelIdentifier}/submodel-elements/{idShortPath}/invoke/$value`
   - `POST /submodels/{submodelIdentifier}/submodel-elements/{idShortPath}/invoke-async`
   - `POST /submodels/{submodelIdentifier}/submodel-elements/{idShortPath}/invoke-async/$value`
   - `GET /submodels/{submodelIdentifier}/submodel-elements/{idShortPath}/operation-status/{handleId}`
   - `GET /submodels/{submodelIdentifier}/submodel-elements/{idShortPath}/operation-results/{handleId}`
   - `GET /submodels/{submodelIdentifier}/submodel-elements/{idShortPath}/operation-results/{handleId}/$value`

## Acknowledgments

This Dockerfile is inspired by the [tiangolo/uwsgi-nginx-docker][10] repository.

[1]: https://github.com/eclipse-basyx/basyx-python-sdk/pull/238
[2]: https://basyx-python-sdk.readthedocs.io/en/latest/backend/local_file.html
[3]: https://github.com/eclipse-basyx/basyx-python-sdk
[4]: https://app.swaggerhub.com/apis/Plattform_i40/AssetAdministrationShellRepositoryServiceSpecification/V3.1.1_SSP-001
[5]: https://app.swaggerhub.com/apis/Plattform_i40/SubmodelRepositoryServiceSpecification/V3.1.1_SSP-001
[6]: https://industrialdigitaltwin.io/aas-specifications/IDTA-01002/v3.1.2/index.html
[7]: https://basyx-python-sdk.readthedocs.io/en/latest/adapter/aasx.html#adapter-aasx
[8]: https://basyx-python-sdk.readthedocs.io/en/latest/adapter/json.html
[9]: https://basyx-python-sdk.readthedocs.io/en/latest/adapter/xml.html
[10]: https://github.com/tiangolo/uwsgi-nginx-docker
[11]: https://hub.docker.com/r/eclipsebasyx/basyx-python-repository
[12]: https://app.swaggerhub.com/apis/Plattform_i40/AssetAdministrationShellRegistryServiceSpecification/V3.1.1_SSP-001
[13]: https://app.swaggerhub.com/apis/Plattform_i40/DiscoveryServiceSpecification/V3.1.1_SSP-001
[14]: https://app.swaggerhub.com/apis/Plattform_i40/SubmodelRegistryServiceSpecification/V3.1.1_SSP-001
