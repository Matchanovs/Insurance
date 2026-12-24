# ClaimsOS

Credit life insurance claims (death, group I disability) for insurers in Uzbekistan: from the bank's email to the
closed claim. Specification: [docs/SPEC.md](docs/SPEC.md). Rules for changing the code: [CLAUDE.md](CLAUDE.md).

## Run it on your computer

You need [Docker Desktop](https://www.docker.com/products/docker-desktop/) and nothing else.

```bash
docker compose up --build --wait
```

Then either a company with invented data (prints the logins and the password):

```bash
docker compose exec web python manage.py seed_demo
```

or your own empty company; `--all-roles` lets one user try every step:

```bash
docker compose exec web python manage.py bootstrap_tenant --all-roles
```

Open http://localhost:8000. Stop with `docker compose down`; the data stays in Docker volumes.

What to try, phase by phase, in Uzbek: [docs/phases/](docs/phases/README.md).

## Tests

```bash
docker compose --profile test run --rm test pytest -q -n auto --dist loadgroup -p no:cacheprovider
```

They use a real Postgres and a real mail server (GreenMail), both started by compose.

## Compare the template with your real protocols

Put the signed `.docx` files in `samples/private/` (never committed), then print an empty facts file, fill it in,
and compare. The text must be identical.

```bash
docker compose run --rm -v "$PWD/samples/private:/app/samples/private" web python manage.py check_protocol --example > samples/private/facts1.json
```

```bash
docker compose run --rm -v "$PWD/samples/private:/app/samples/private" web python manage.py check_protocol samples/private/1.docx --facts samples/private/facts1.json --template samples/private/template.docx
```

## Server

Step by step in Uzbek: [docs/DEPLOY.md](docs/DEPLOY.md).
