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
        "//:docker_build_context",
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
        "//:docker_build_context",
    ],
)
