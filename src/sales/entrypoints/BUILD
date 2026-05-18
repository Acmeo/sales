python_sources(
    name="entrypoints",
    resolve="python-default",
    dependencies=[
        "src/sales:sales@resolve=python-default",
        "3rdparty/python:reqs#uvicorn",
        "3rdparty/python:reqs#redis",
    ],
)

pex_binary(
    name="sales_api_pex",
    entry_point="sales_api.py",
    resolve="python-default",
)

pex_binary(
    name="payment_handler_pex",
    entry_point="payment_handler.py",
    resolve="python-default",
)

pex_binary(
    name="outbox_relay_pex",
    entry_point="outbox_relay.py",
    resolve="python-default",
)

pex_binary(
    name="shipping_dispatcher_pex",
    entry_point="shipping_dispatcher.py",
    resolve="python-default",
)
