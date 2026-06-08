python_sources(
    name="processes",
    resolve="python-default",
    # Per-file deps resolved via Pants import inference. Each entry point
    # only pulls the wheels its module (and the modules it imports)
    # actually use.
)

pex_binary(
    name="sales_api_bin",
    entry_point="sales.processes.sales_api",
    resolve="python-default",
    execution_mode="venv",
    layout="packed",
    include_tools=False,
    complete_platforms=[
        "//build-support/complete_platforms:linux_amd64_py312",
        "//build-support/complete_platforms:linux_aarch64_py312",
    ],
)

pex_binary(
    name="payment_handler_bin",
    entry_point="sales.processes.payment_handler",
    resolve="python-default",
    execution_mode="venv",
    layout="packed",
    include_tools=False,
    complete_platforms=[
        "//build-support/complete_platforms:linux_amd64_py312",
        "//build-support/complete_platforms:linux_aarch64_py312",
    ],
)

pex_binary(
    name="outbox_relay_bin",
    entry_point="sales.processes.outbox_relay",
    resolve="python-default",
    execution_mode="venv",
    layout="packed",
    include_tools=False,
    complete_platforms=[
        "//build-support/complete_platforms:linux_amd64_py312",
        "//build-support/complete_platforms:linux_aarch64_py312",
    ],
)

pex_binary(
    name="shipping_dispatcher_bin",
    entry_point="sales.processes.shipping_dispatcher",
    resolve="python-default",
    execution_mode="venv",
    layout="packed",
    include_tools=False,
    complete_platforms=[
        "//build-support/complete_platforms:linux_amd64_py312",
        "//build-support/complete_platforms:linux_aarch64_py312",
    ],
)

pex_binary(
    name="migrate_bin",
    entry_point="alembic.config:main",
    resolve="python-default",
    # alembic/env.py is loaded by Alembic from disk (files() target), so
    # Pants cannot infer its imports. Declare the runtime deps env.py
    # requires explicitly:
    #   from sales.config import get_settings
    #   from sales.models import inventory_reservation, order, outbox, payment_record
    #   from sqlmodel import SQLModel
    #   from sqlalchemy import engine_from_config, pool
    # psycopg is the postgres driver loaded dynamically by SQLAlchemy.
    dependencies=[
        "src/sales/config.py@resolve=python-default",
        "src/sales/models@resolve=python-default",
        "3rdparty/python:reqs#sqlmodel",
        "3rdparty/python:reqs#psycopg",
    ],
    execution_mode="venv",
    layout="packed",
    include_tools=False,
    complete_platforms=[
        "//build-support/complete_platforms:linux_amd64_py312",
        "//build-support/complete_platforms:linux_aarch64_py312",
    ],
)

docker_image(
    name="sales_api_image",
    source="Dockerfile.sales_api",
    dependencies=[":sales_api_bin"],
    image_tags=["latest"],
    repository="sales-api",
)

docker_image(
    name="payment_handler_image",
    source="Dockerfile.payment_handler",
    dependencies=[":payment_handler_bin"],
    image_tags=["latest"],
    repository="sales-payment-handler",
)

docker_image(
    name="outbox_relay_image",
    source="Dockerfile.outbox_relay",
    dependencies=[":outbox_relay_bin"],
    image_tags=["latest"],
    repository="sales-outbox-relay",
)

docker_image(
    name="shipping_dispatcher_image",
    source="Dockerfile.shipping_dispatcher",
    dependencies=[":shipping_dispatcher_bin"],
    image_tags=["latest"],
    repository="sales-shipping-dispatcher",
)

docker_image(
    name="migrate_image",
    source="Dockerfile.migrate",
    dependencies=[
        ":migrate_bin",
        "//alembic:migrations",
        "//:alembic_ini",
    ],
    image_tags=["latest"],
    repository="sales-migrate",
)
