---
applyTo: "application/src/tira_api/**,application/src/tira_auth/**,application/test/tira_api_tests/**,application/test/tira_auth_tests/**,documentation/development/specification/restapi/**"
excludeAgent: "cloud-agent"
---

# Review of the v1 REST API

Clients will depend on this API for years, so review its design as strictly as its code.

Read these two files before you review. They contain the rules; this file only says how to check them.

- `documentation/development/specification/restapi/guidelines.rst`: how the API behaves
- `application/AGENTS.md`: how the code is structured

## How to report

- Report every violation, even if the code works or other code does the same. Name the rule and the smallest fix.
- A `MUST` has no exceptions. A deviation from a `SHOULD` needs a reason in the pull request or the code.
- If a change contradicts a rule on purpose, the same pull request has to change the rule.
- Do not cite `rest-api.yml`, which is an outdated draft, or the legacy API in `tira_app` as a model for v1.
- Do not comment on formatting, imports or types. The linters check them.
- Do not suggest abstractions, options or endpoints that nothing needs yet. Do report code that Django, Django REST
  framework or its JSON:API extension already provides.

## What to check for each changed resource

Go through the requests of a guest, a user, an organizer of another organization, an organizer of this one, an admin,
and an API key with too few scopes. Report each case with a wrong result.

**Access**
- Does the view inherit from `Resource`? Otherwise the scopes of API keys are not checked.
- Are rows that the user may not see missing from the queryset? A permission class does not hide them from a list.
- Can hidden rows or fields leak in another way: `include`, relationships, filters, counts, error messages?
- Does every write go through `perform_create` and `perform_update` of `Resource`? They also check the saved result.
  Overriding them or adding an action can let somebody move an object to an organization of others.
- Is there a new check of a group name outside `_common/permissions.py`?

**Data**
- Does `fields` list every field explicitly? Report `__all__`, `exclude`, secrets, and personal data of other users.
- Can clients set a field that only the server should set?
- What happens to dependent rows on `DELETE`? Check `on_delete` in `tira_app/model.py`; `SET_NULL` leaves orphans.
- Does a list need additional queries for each row? Do counts over several joins multiply rows?

**Compatibility**
- Does a change rename or remove a field, filter, URL or status code that clients may already use?
- Does the URL collide with a legacy endpoint below `/v1/`? Does a changed setting also affect the legacy API?

**Tests**
- Is there a test for each permission that is denied, not only for those that are granted?
- Would a test fail if the new check, filter or condition were removed? If not, name the missing test.
- Are the documentation and the changelog updated?
