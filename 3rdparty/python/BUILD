python_requirements(
    name="reqs",
    source="requirements.txt",
    resolve=parametrize("python-default", "python-dev"),
    module_mapping={
        "sqlmodel": ["sqlmodel", "sqlalchemy"],
        "pydantic": ["pydantic", "pydantic_core"],
        "pydantic-settings": ["pydantic_settings"],
        "psycopg": ["psycopg"],
    },
)

python_requirements(
    name="dev",
    source="requirements-dev.txt",
    resolve="python-dev",
)
