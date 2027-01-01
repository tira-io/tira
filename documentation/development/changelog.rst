Changelog
=========

v1.0.0 (in development)
-------------------------
.. attention::
    TIRA v1.0.0 is under active development and may change considerably before the final release.

Features Added
~~~~~~~~~~~~~~
- Standardized REST-API. Organizations, tasks, datasets, team registrations and API keys are available so far, see
  :doc:`specification/restapi/index`.
- Login without Disraptor. It must be set up once, see :doc:`/organizers/deployment/application`.
- API keys that expire, can be revoked and can be limited to certain actions, organizations, tasks and datasets
- API keys only get the groups of their owner that are chosen with ``groups`` (none by default). ``GET /v1/user`` lists the
  ``groups`` of the owner, and ``GET /v1/tokens`` the logins and API keys, with ``current`` for the own token. ``GET /v1/tokens/current`` tells every token
  about itself, so a client can check if its key is valid and for how long.
- API keys need a scope for each route of the legacy API in addition to what the route checks, and can no longer carry
  the groups of admins. Existing keys may lose access and must be re-created with the new scopes. Registrations can only
  be used with a login.
- ``/.well-known/tira-configuration`` tells clients where to find the API and the login
- TIRA CLI

Removed
~~~~~~~
- Legacy REST-API and gRPC endpoints (superseded by a more standardized REST-API)
- ``/v1/tirex/…``, ``/v1/datasets/``, ``/v1/systems/`` and the unused drafts of the evaluations, organizers, runs, tasks and
  user endpoints below ``/v1``
- TIRA Run command (superseeded by TIRA CLI)







0.0.136
-------
For more information, we refer to the `Release Page <https://github.com/tira-io/tira/releases/tag/0.0.136>`_.

- First Release using the Release Pipeline
