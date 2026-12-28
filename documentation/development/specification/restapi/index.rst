REST-API
========

.. toctree::
    :maxdepth: 2
    :glob:
    :hidden:

    *

The v1 API is available at ``https://api.tira.io/v1``. It follows `JSON:API <https://jsonapi.org/format/>`_, and our
:doc:`guidelines <guidelines>` describe the details.

.. attention:: The v1 API is under development. Submissions and runs can be read and created so far, but not
    changed. Evaluations are read-only. The :download:`draft <../rest-api.yml>` contains our earlier plans, but some of
    them have changed since.

Resources
---------

================================  ================  ================================================================
Endpoint                          Methods           Who may use it
================================  ================  ================================================================
``/v1/organizations``             GET, POST,        Everyone can read. Admins can do everything else, and organizers
                                  PATCH, DELETE     can change their own organization.
``/v1/tasks``                     GET, POST, PATCH  Everyone can read. Admins and organizers can create and change
                                                    tasks, organizers only those of their own organization.
``/v1/tasks/<task>/submissions``  GET, POST         Teams see and create their own submissions. Admins and the
                                                    organizers of the task see all of them.
``/v1/tasks/<task>/runs``         GET               Everyone sees public runs, and teams also see their own. Admins
                                                    and the organizers of the task see all of them. Teams upload runs
                                                    `below their submissions <Submitting_>`_.
``/v1/tasks/<task>/evaluations``  GET               Everyone sees public scores, and teams also see their own once the
                                                    organizers have released them. Admins and the organizers of the
                                                    task see all of them.
``/v1/datasets``                  GET               Everyone, but only admins and the organizers of its task see a
                                                    hidden dataset.
``/v1/tokens``                    GET, POST,        Users manage their own logins and API keys.
                                  DELETE
``/v1/user``                      GET               The user who sends the request
================================  ================  ================================================================

Except for ``/v1/user``, each of them is a collection. A single resource is available below it, e.g.,
``/v1/tasks/touche``. This request returns the featured tasks of an organization, together with the organization itself:

.. code:: bash

    curl -g "https://api.tira.io/v1/tasks?filter[organizer]=webis&filter[featured]=true&include=organizer"

Without a login, this request returns the leaderboard of a dataset, i.e., its public evaluations:

.. code:: bash

    curl -g "https://api.tira.io/v1/tasks/touche/evaluations?filter[dataset]=<dataset>"

``/v1/tasks/<task>/runs/<run>/files`` returns the files of a run as a ZIP. The field ``access`` of the run tells who can
download them: only the ``organizers`` of the task, also the ``team`` that submitted the run, or everyone if it is
``public``. Admins always can. Evaluations have the same field and files, but their ``access`` is independent of the run
and also tells who can see the scores.

``/v1/tasks/<task>/submissions/<submission>/runs`` and ``…/evaluations`` only contain what belongs to one submission.

Submitting
----------
A submission is an approach of a team, e.g., BM25. A run is its output on one dataset. This creates a submission:

.. code:: http

    POST /v1/tasks/touche/submissions HTTP/1.1
    Host: api.tira.io
    Content-Type: application/vnd.api+json
    Authorization: Bearer <token>

    {
        "data": {
            "type": "submissions",
            "attributes": {
                "team": "my-team",
                "name": "BM25",
                "description": "BM25 with k1=1.2 and b=0.75",
                "paper": "https://example.org/paper.pdf",
                "metadata": {"track": "main"}
            }
        }
    }

- ``team`` is one of your own teams, also for admins and organizers. If the task requires a registration, the team must
  be registered.
- Organizers can decide that their task does not accept uploads. Creating a submission or uploading a run then returns a
  403.
- ``metadata`` answers the questions that the organizers ask about each submission. The field ``submissionForm`` of the
  task contains these questions. Missing required answers and answers to other questions are errors.
- ``description`` and ``paper`` are optional.

The response contains the ``id`` of the submission, e.g., ``upload-12``. The team can then upload its runs, one request
for each run. These requests are forms, because JSON cannot contain files:

.. code:: bash

    curl -H "Authorization: Bearer <token>" -F "dataset=<dataset>" -F "file=@run.txt" \
        "https://api.tira.io/v1/tasks/touche/submissions/upload-12/runs"

- ``dataset`` is the ID of a dataset of the task.
- ``file`` is a single file or a ZIP with all files of the run. The name of a single file does not matter.
- If the files do not have the format that the dataset requires, the response is a 400 that explains the problem, and
  nothing is stored.
- If the dataset has an evaluator, a worker computes the scores afterwards. They then appear below
  ``/v1/tasks/<task>/submissions/<submission>/evaluations`` for everybody who can see them.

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
                "limitedTo": ["organizations/webis"],
                "expiresAt": "2027-06-30T00:00:00Z"
            }
        }
    }

- The response contains the API key as ``key``. **It is shown only once.**
- ``scopes`` are the actions that the key allows: ``datasets:read``, ``evaluations:read``, ``organizations:read``,
  ``organizations:write``, ``runs:read``, ``runs:write``, ``submissions:read``, ``submissions:write``, ``tasks:read``,
  ``tasks:write`` and ``users:read``.
- ``limitedTo`` is optional. The key then only works for these organizations, tasks and datasets, and for what belongs to
  them.
- ``expiresAt`` is at most one year from now.
- A key never allows more than its owner may do. If the owner leaves an organization, the key loses access to it as well.

``DELETE /v1/tokens/<id>`` revokes a key.
