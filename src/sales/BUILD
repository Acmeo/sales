python_sources(
    name="sales",
    resolve=parametrize("python-default", "python-dev"),
    # Per-file requirements are resolved via Pants import inference using
    # the module_mapping in 3rdparty/python/BUILD. Overrides below cover
    # runtime-only deps that inference cannot see.
    overrides={
        # SQLAlchemy loads the psycopg driver dynamically from the
        # "postgresql+psycopg://" URL scheme; no explicit `import psycopg`
        # in db.py for inference to pick up.
        "db.py": {"dependencies": ["3rdparty/python:reqs#psycopg"]},
    },
)
