# Sales

This repository is the **Sales attributive totality** of an e-commerce reference
implementation accompanying a six-article series on distributed systems
architecture. The series argues that most distributed systems are *attributive
totalities* — their parts only acquire meaning in relation to the whole — and
that the canonical microservices reparto routinely confuses them with
*distributive totalities* (sets of independent peers). The reference shows what
the right cut looks like, end to end, for the `place_order` flow of an
e-commerce. The full list of articles is at the bottom of this README.

It hosts the use case of placing an order — covering order management, payment,
inventory reservation, pricing, tax, and shipping handoff — as a single coherent
totality, not as a constellation of independent microservices.

## Where this repo sits in the series

Sales is the **central attributive totality** of the e-commerce. Its formal
parts (Order, Payment, Inventory reservation, Pricing application, Tax
calculation, shipping handoff) only acquire meaning together: an order without a
payment is not an order; a payment without a stock reservation has no business
existing; pricing rules and tax calculation are in-process modules of Sales, not
standalone services. These parts share a single evolutionary clock — they
version together, release together, refactor together — which is why the
repository is one. The four runtime processes exist because operational
pressure varies across them (load profile, security isolation for payment,
asynchronous workloads), not because they are four things.

The articles describe what disappears when the cut is made here: no saga
between Order/Payment/Inventory, no internal outbox between Sales' processes
(only the outbox at the broker boundary survives, where Sales publishes to
*other* totalities), no compensation cascade, no reconciliation between
internal aggregates. The only compensation in the flow is against the external
payment gateway — which is a third party, not a fragment of Sales artificially
separated from it.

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

Splitting them into four repositories would confuse the unit of *deployment*
with the unit of *change*. A single domain change — a new invariant, a model
field, a status transition — routinely touches several of these processes at
once. Four repositories would fragment the shared model, force cross-repo
coordination and version negotiation for what is one logical edit, multiply the
CI/dependency/release surface, and obscure that Sales is one thing. Those are
real development, maintenance, and comprehension costs paid for no ontological
gain.

The inverse is the honest test: the day one of these processes stopped sharing
the Sales model and database and began evolving against its own contract, it
would no longer be a part of this totality — and *that* is when it would earn
its own repository. Until then, scaling each process independently is a
deployment concern, not a reason to cut the code apart.

## Stack

- Python 3.12
- FastAPI (HTTP)
- SQLModel + SQLAlchemy 2 (ORM)
- Alembic (migrations)
- PostgreSQL (production / integration) — SQLite (unit tests)
- Redis Streams (message broker, outbox boundary)
- Pants (build system for this monorepo)
- pytest, ruff, mypy

### Why Pants

Pants follows from the monorepo, not the other way round. One codebase produces
five Docker images — the four processes plus a migrations image — from shared
sources; Pants gives per-target builds, fine-grained caching, and a single
dependency lockfile across all of them, so the "one totality, many processes"
shape stays cheap to build and test as a unit. The satellites (catalog,
identity, …) are single-image services with no such multi-target need, which is
why they use plain `uv` instead. The tool choice is downstream of the boundary,
not the cause of it.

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

## The eight-repository reference

This repo is one of eight independent repositories making up the reference
implementation. They cleave along the **formal** / **material** distinction the
fourth article makes explicit — formal parts constitute the e-commerce's
identity; material parts sustain it without constituting it.

Formal parts (each its own totality at its own cut, formal part from the
e-commerce cut):

- **sales** — this repository: the central Sales totality.
- **catalog** — product master data; read by Sales over HTTP.
- **identity** — customers and session validation; read by Sales over HTTP.
- **notifications** — downstream projection consumer of the Sales outbox.
- **analytics** — downstream projection consumer of the Sales outbox.

Material parts (third parties from our cut, modelled as deliberate fakes):

- **fake-payment-gateway** — stand-in for an external payment provider.
- **fake-shipping-carrier** — stand-in for an external shipping carrier.

Integration:

- **place-order-integration** — wires everything together on real
  infrastructure (Postgres, Redis) and runs the end-to-end suite that
  exercises the three asymmetries the cut needs to handle.

Each repository has its own lifecycle, its own CI, and its own image builds.
They share no parent directory in the source tree.

## Article series

The implementation accompanies a six-article series by Alberto Casado Martin.

1. [The Illusion of Microservices Independence](https://www.linkedin.com/pulse/illusion-microservices-independence-alberto-casado-martin-9kwue/)
2. [Is Going Back to Monoliths Really the Solution?](https://www.linkedin.com/pulse/going-back-monoliths-really-solution-alberto-casado-martin-qlqxe/)
3. [The Forgotten Transition: From Analysis to Design, in a Field That Stopped Asking](https://www.linkedin.com/pulse/forgotten-transition-from-analysis-design-field-alberto-casado-martin-fiwle/)
4. [The Illusion of Method: How Domain-Driven Design Hides the Question It Claims to Answer](https://www.linkedin.com/pulse/illusion-method-how-domain-driven-design-hides-claims-casado-martin-sk5ee/)
5. [Place Order: Anatomy of a Bad Cut](https://www.linkedin.com/pulse/place-order-anatomy-bad-cut-alberto-casado-martin-9wz8e/)
6. [Place Order: A Cut That Holds](https://www.linkedin.com/pulse/place-order-cut-holds-alberto-casado-martin-escve/)
