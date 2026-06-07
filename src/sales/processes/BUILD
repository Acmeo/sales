python_sources(
    name="processes",
    resolve="python-default",
    dependencies=[
        "src/sales:sales@resolve=python-default",
        "3rdparty/python:reqs#uvicorn",
        "3rdparty/python:reqs#redis",
    ],
)

pex_binary(
    name="sales_api_bin",
    entry_point="sales.processes.sales_api",
    resolve="python-default",
    execution_mode="venv",
    layout="packed",
    include_tools=False,
    complete_platforms=["//build-support/complete_platforms:linux_aarch64_py312"],
)

pex_binary(
    name="payment_handler_bin",
    entry_point="sales.processes.payment_handler",
    resolve="python-default",
    execution_mode="venv",
    layout="packed",
    include_tools=False,
    complete_platforms=["//build-support/complete_platforms:linux_aarch64_py312"],
)

pex_binary(
    name="outbox_relay_bin",
    entry_point="sales.processes.outbox_relay",
    resolve="python-default",
    execution_mode="venv",
    layout="packed",
    include_tools=False,
    complete_platforms=["//build-support/complete_platforms:linux_aarch64_py312"],
)

pex_binary(
    name="shipping_dispatcher_bin",
    entry_point="sales.processes.shipping_dispatcher",
    resolve="python-default",
    execution_mode="venv",
    layout="packed",
    include_tools=False,
    complete_platforms=["//build-support/complete_platforms:linux_aarch64_py312"],
)

pex_binary(
    name="migrate_bin",
    entry_point="alembic.config:main",
    resolve="python-default",
    # env.py imports sales.config and sales.models.*; sqlmodel + psycopg are
    # pulled in transitively. Declared explicitly because the entry point
    # only infers alembic itself.
    dependencies=["src/sales:sales@resolve=python-default"],
    execution_mode="venv",
    layout="packed",
    include_tools=False,
    complete_platforms=["//build-support/complete_platforms:linux_aarch64_py312"],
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
