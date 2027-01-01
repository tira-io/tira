REST-API
========

.. toctree::
    :maxdepth: 2
    :glob:
    :hidden:

    *

The v1 API is available at ``https://api.tira.io/v1``. It follows `JSON:API <https://jsonapi.org/format/>`_, and our
:doc:`guidelines <guidelines>` describe the details.

.. attention:: The v1 API is under development. Submissions, runs and evaluations are not part of it yet. The
    :download:`draft <../rest-api.yml>` contains our earlier plans, but some of them have changed since.

Resources
---------

======================  ======================  ================================================================
Endpoint                Methods                 Who may use it
======================  ======================  ================================================================
``/v1/organizations``   GET, POST, PATCH,       Everyone can read. Admins can do everything else, and organizers
                        DELETE                  can change their own organization.
``/v1/registrations``   GET, PATCH              Members of a team read and change what the team gave when it
                                                registered (``id`` is the team name and cannot be changed).
                                                Admins can do so for all teams. Logins only: API keys cannot.
``/v1/tasks``           GET, POST, PATCH        Everyone can read. Admins and organizers can create and change
                                                tasks, organizers only those of their own organization.
``/v1/datasets``        GET                     Everyone, but only admins and the organizers of its task see a
                                                hidden dataset.
``/v1/tokens``          GET, POST, DELETE       Users manage their own logins and API keys.
``/v1/user``            GET                     The user who sends the request
======================  ======================  ================================================================

Except for ``/v1/user``, each of them is a collection. A single resource is available below it, e.g.,
``/v1/tasks/touche``. This request returns the featured tasks of an organization, together with the organization itself:

.. code:: bash

    curl -g "https://api.tira.io/v1/tasks?filter[organizer]=webis&filter[featured]=true&include=organizer"

Logging in
----------
Public resources need no login. For everything else, clients send the header ``Authorization: Bearer <token>``. A website
gets the token of a user as follows:

#.  ``GET /.well-known/tira-configuration`` returns the login providers with their URLs, and the ``tokenUrl``.
#.  Send the browser to the URL of a login provider with a random ``state``, e.g.,
    ``/auth/discourse/login?state=<state>``.
#.  After the login, the browser returns to ``/login?code=<code>&state=<state>`` of the frontend. Make sure that the
    ``state`` is the one you have sent.
#.  ``POST`` the ``code`` to the ``tokenUrl`` within 60 seconds. The ``access_token`` in the response is valid for 30 days.
#.  To log out, send a ``DELETE`` request to the ``tokenUrl`` with the token.

API Keys
--------
Programs use an API key instead of a login. Only a logged in user can create one, not another API key:

.. code:: http

    POST /v1/tokens HTTP/1.1
    Host: api.tira.io
    Content-Type: application/vnd.api+json
    Authorization: Bearer <access_token>

    {
        "data": {
            "type": "tokens",
            "attributes": {
                "name": "Update our tasks",
                "scopes": ["tasks:read", "tasks:write"],
                "groups": ["tira_org_webis"],
                "limitedTo": ["organizations/webis"],
                "expiresAt": "2027-06-30T00:00:00Z"
            }
        }
    }

- The response contains the API key as ``key``. **It is shown only once.**
- ``scopes`` are the actions that the key allows: ``datasets:read``, ``datasets:write``, ``jobs:write``,
  ``organizations:read``, ``organizations:write``, ``reviews:read``, ``reviews:write``, ``runs:read``, ``runs:write``,
  ``software:read``, ``software:run``, ``software:write``, ``tasks:read``, ``tasks:write`` and ``users:read``. Those without
  a resource above (software, runs, reviews, jobs) only apply to the legacy API, where a key needs the scope of a route
  in addition to everything the route checks. Routes that no scope lists (e.g., registrations and the management of
  organizers) cannot be used with a key, and a ``:read`` scope never allows changes.
- A key can only carry the groups of teams, organizations and reviewers (``tira_vm_*``, ``tira_org_*``,
  ``tira_reviewer``), never those of admins.
- ``groups`` are the groups of the owner that the key may use, e.g., ``tira_org_webis`` for the organization ``webis``.
  ``GET /v1/user`` lists the ``groups`` of the owner. They are optional, **a key without them has no group** and
  therefore only works for what needs no group, such as reading public data. A key can only get groups that its owner
  has. A key does not include other (e.g., groups granted later).
- ``limitedTo`` is optional. The key then only works for these organizations, tasks and datasets, and for what belongs to
  them.
- ``expiresAt`` is at most one year from now.
- A key never allows more than its owner may do. If the owner leaves an organization, the key loses access to it as well.

``GET /v1/tokens`` lists the API keys and the logins (``name`` is ``Login``, ``groups`` is ``null``) of the user, i.e., their
active sessions. ``current`` is ``true`` for the token that sent the request. ``DELETE /v1/tokens/<id>`` revokes a key or
ends a login session.

``GET /v1/tokens/current`` returns the token that sent the request, with the same attributes and the ``owner`` (the
username), but never the key. Unlike the rest of ``/v1/tokens``, every valid token may call it, whatever its scopes.
This is the documented exception to the rule that a key needs a scope. Clients use it to show what a key may do and to check if it is still valid: an invalid, revoked or expired key gets
``401``, otherwise ``expiresAt`` tells how long it remains valid.

In the web UI, users manage them under :code:`Your API keys` of the account menu: they name a key, choose its permissions
(``scopes``), the teams and organizations it may act for (``groups``) and its expiry (30, 90, 180 or 365 days), copy the key
from the dialog that shows it once, revoke keys, and end sessions. Ending the session in use signs the user out.

Websites can call the API from any origin, because the API allows all origins and no cookies. Invalid requests return
problem details whose ``source.pointer`` names the attribute, e.g., ``/data/attributes/expiresAt``.
