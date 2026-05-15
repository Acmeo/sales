# Sales

This repository is the **Sales attributive totality** of an e-commerce reference
implementation accompanying a published article series on distributed systems
architecture.

It hosts the use case of placing an order — covering order management, payment,
inventory reservation, pricing, tax, and shipping handoff — as a single coherent
totality, not as a constellation of independent microservices.

## Four processes, one repository

The Sales totality is built and released as **one codebase** but deployed as
**four cooperating processes**, each producing its own Docker image:

- `sales-api` — synchronous HTTP entry point (FastAPI).
- `payment-handler` — payment-side coordination, isolated for security and
  regulatory reasons.
- `outbox-relay` — publishes domain events to the message broker for other
  totalities (Notifications, Analytics) to consume.
- `shipping-dispatcher` — hands off completed orders to the shipping pipeline.

All four share the **Sales domain model** and the **Sales database**. Their
internal coordination uses local transactions and shared state — there are no
sagas, distributed transactions, or compensation cascades between them. The
outbox pattern is used **only** at the boundary where Sales publishes events to
other totalities.

### Why one repo and not four

The four processes are not independent services. They are deployment units of a
single coherent totality, split apart for operational reasons (different load
profiles, security isolation for payment, asynchronous workloads) rather than
for ontological independence. Releasing them together preserves the integrity
of the domain model.

## Stack

- Python 3.12
- FastAPI (HTTP)
- SQLModel + SQLAlchemy 2 (ORM)
- Alembic (migrations)
- PostgreSQL (production / integration) — SQLite (unit tests)
- Redis Streams (message broker, outbox boundary)
- Pants (build system for this monorepo)
- pytest, ruff, mypy

## Getting started

### Install Pants

Follow the official installation guide:
<https://www.pantsbuild.org/stable/docs/getting-started/installing-pants>

### Generate lockfiles

```sh
pants generate-lockfiles
```

This produces `3rdparty/python/default.lock` (runtime) and
`3rdparty/python/dev.lock` (tests + dev tools).

### Run tests

```sh
pants test ::
```

(There are no tests yet — they will arrive in later prompts of the series.)

## The seven-repository system

This repo is one of seven independent repositories making up the reference
implementation:

- **sales** — this repository: the Sales totality.
- **catalog** — separate totality serving prices and availability over HTTP.
- **identity** — separate totality validating user sessions over HTTP.
- **notifications** — separate totality consuming Sales events asynchronously.
- **analytics** — separate totality consuming Sales events asynchronously.
- **fake-payment-gateway** — configurable fake of an external payment gateway
  (a third-party component, not an internal totality).
- **place-order-integration** — orchestration (docker-compose) and end-to-end
  integration tests exercising the whole system.

Each repository has its own lifecycle, its own CI, and its own Docker image
builds. They share no parent directory in the source tree.

## Article series

The article series this implementation accompanies will be linked here once
published: _TBD_.
