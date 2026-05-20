# Root BUILD file for the Sales monorepo.

# Files needed inside the Pants sandbox when integration tests build the
# Docker image via docker-compose. The compose file at
# tests/integration/docker-compose.yml uses build.context: ../.. so every
# path COPYed by the Dockerfile must exist at the sandbox root.
files(
    name="docker_build_context",
    sources=[
        "Dockerfile",
        ".dockerignore",
        "alembic.ini",
        "alembic/env.py",
        "alembic/script.py.mako",
        "alembic/versions/*.py",
        "src/sales/**/*.py",
        "3rdparty/python/requirements.txt",
    ],
)
