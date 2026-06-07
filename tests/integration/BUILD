# Files needed by the integration tests at runtime inside the Pants sandbox:
# the compose file (consumed by testcontainers) and the WireMock mappings
# (mounted into the WireMock containers as volumes).
files(
    name="compose_files",
    sources=[
        "docker-compose.yml",
        "wiremock/**/*.json",
    ],
)

_SALES_IMAGES = [
    "src/sales/processes:sales_api_image",
    "src/sales/processes:payment_handler_image",
    "src/sales/processes:outbox_relay_image",
    "src/sales/processes:shipping_dispatcher_image",
    "src/sales/processes:migrate_image",
]

python_test_utils(
    name="test_utils",
    resolve="python-dev",
    tags=["integration"],
    dependencies=[
        "3rdparty/python:dev#pytest",
        "3rdparty/python:dev#testcontainers",
        "3rdparty/python:reqs#httpx",
        "3rdparty/python:reqs#psycopg",
        "3rdparty/python:reqs#redis",
        ":compose_files",
    ],
)

python_tests(
    name="tests",
    resolve="python-dev",
    tags=["integration"],
    dependencies=[
        "3rdparty/python:dev#pytest",
        "3rdparty/python:dev#testcontainers",
        "3rdparty/python:reqs#httpx",
        "3rdparty/python:reqs#psycopg",
        "3rdparty/python:reqs#redis",
        ":compose_files",
    ],
    # Pants packages these docker_image targets (building them in the local
    # Docker daemon) before running the tests; docker-compose then pulls
    # them by tag.
    runtime_package_dependencies=_SALES_IMAGES,
)
