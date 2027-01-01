# General Code Rules
- **Write as little code as possible.** Use what Django and Django REST framework already provide before writing your
  own. Do not add options, abstractions or endpoints that nothing needs yet.
- **The module boundaries are strict.** Never add an import that breaks them, not even temporarily. See
  [Modules](#modules).
- **Do not build on the legacy code.** New code uses the Django ORM directly, not `tira_model` or `HybridDatabase`.
  Change legacy endpoints only to fix bugs; new features go into the v1 API.
- **Choose names that say what something contains**, e.g. `external_id` instead of `uid`. If a class needs a comment to
  explain its name, look for a better name.
- **Comments explain the purpose** to somebody who does not know the code yet. Do not repeat the code or explain an
  internal term with another internal term.
- **Configure through the environment**, never through a second copy of a file or by patching a file in a script. See
  [Configuration](#configuration).
- **Security must not depend on somebody remembering it.** Missing secrets stop the startup, and access that is not
  explicitly allowed is denied.
- **Test every change.** Run the whole suite from `test/` with `pytest -q`; it takes about half a minute. If it takes
  minutes, a test is probably waiting for the network, which is a bug.
- **Run the linters** from `application/`: `black .`, `isort .`, `flake8 .` and `mypy .`. CI runs all four.
- **One topic per commit.** Preparations such as a cleanup get their own commit before the feature.

# Where to Find Documentation
The documentation is in [`documentation/`](../documentation) (Sphinx, reStructuredText) and published at
<https://docs.tira.io>. Update it together with the code.

| Topic | File |
|---|---|
| Development environment | [`development/devenvironment.rst`](../documentation/development/devenvironment.rst) |
| Rules for the REST API | [`development/specification/restapi/guidelines.rst`](../documentation/development/specification/restapi/guidelines.rst) |
| Draft of the REST API | [`development/specification/rest-api.yml`](../documentation/development/specification/rest-api.yml) (not binding for v1) |
| Deployment | [`organizers/deployment/`](../documentation/organizers/deployment) |
| Changelog | [`development/changelog.rst`](../documentation/development/changelog.rst) |
| All settings of a deployment | the comments in [`config/tira-application-config.yml`](config/tira-application-config.yml) |

# Project Constraints (move to docs at some point)
These constraints matter to everybody who works on TIRA, not only to agents. They belong in
`development/contributing/guidelines.rst` and `development/contributing/internals.rst`, which only contain placeholders
so far. Once a section has moved, replace it with a link.

## Modules
| Module | Responsibility | May import |
|---|---|---|
| `tira_auth` | **Who is this?** Users, login providers, tokens | nothing from TIRA |
| `tira_api`  | **What is there, and who may do what?** The v1 REST API | `tira_auth`, the models of `tira_app` |
| `tira_app` | Models and the legacy API | neither of the two |

- `tira_auth` hands over only the user, their profile and the scopes of the token. A profile contains the groups as
  plain strings. What a group such as `tira_org_webis` *means* is decided in `tira_api` alone.
- Each resource of the v1 API is one file in `tira_api/v1` that contains its serializer, permissions and view. Permissions
  are combined from the building blocks in `tira_api/_common/permissions.py`, the only place that knows what a group means.
- A new login provider is a new class in `tira_auth` and an entry in the configuration. If anything else has to change,
  the boundary is broken.
- Nothing outside the legacy API knows about Disraptor, because it will be removed. `django_admin/legacy_auth.py` bridges
  tokens to the legacy API, and `django_admin/legacy_scopes.py` lists the scope that a key needs for each legacy view
  (unlisted views are for logins only). Which groups a key may carry is decided in `tira_api`, not in `tira_auth`.

## Configuration
- Everything that differs between deployments is in `config/tira-application-config.yml`. Each value comes from an
  environment variable: `!ENV ${TIRA_S3_BUCKET:tira-mirrored-resources}`.
- Only `django_admin/settings.py` reads this file and the environment. Other modules use Django's `settings`. (The
  legacy Disraptor authentication still breaks this rule.)
- Secrets have no fallback value. An unset variable then arrives as an empty string, which the code must reject. Do not
  write `${NAME:""}` either: the value would be two quotation marks, which looks like a valid secret.
- Values for the development environment belong in `.devcontainer/docker-compose.dev.yml`.
- Values for the tests belong in `[tool.pytest_env]` in `pyproject.toml`. `test/settings_test.py` imports the production
  settings and only replaces data that the tests refer to.
- Tests must never reach an external service such as S3 or Discourse, even if the shell contains real credentials.

## Users and Personal Data
- TIRA has no passwords. Users log in through an external provider, and a `UserExternalID` links that account to a
  `User`.
- A `User` is only an id. Outside `tira_auth`, refer to users with a foreign key to `User`, never to `UserExternalID` or
  a username.
- Name, avatar and groups come from the provider and are only cached. Do not store them in a model. The one exception:
  API keys store the groups they were granted.
- Tokens are stored as hashes and are shown only once, when they are created.

## REST API v1
- Resources, errors, filters and changes with `PATCH` follow [JSON:API](https://jsonapi.org).
- A collection is nested if clients only need it within its parent: `/tasks/…/registrations`. It is flat if they need it
  across parents, with a filter for the parent: `/tasks?filter[organizer]=…`.
- A collection can be available at several levels if clients need it. All its URLs then share one view and only differ in
  the parent they limit it to. Evaluations will be the example: `/tasks/…/submissions/…/evaluations` for the page of a
  submission, and `/tasks/…/evaluations` for the leaderboard.
- An empty collection is a `200` with an empty list. Something the user may not see is a `404`.
- A new resource also needs its scopes in `SCOPES` (`tokens.py`) and `belongs_to` in its view. Without them, API keys
  cannot use it.
- Relationships point from child to parent, e.g. from a task to its organization. The other direction is a filter.
- Clients authenticate with `Authorization: Bearer …`. Logins and API keys use the same kind of token.

## Migrations
- Create migrations once, when a pull request is otherwise finished, so that no intermediate states end up in
  production.
- The tests do not notice if the first migration of a new app is missing. Check for it before merging.
