.. _frontend:

Deploying the Frontend
======================

TIRA's frontend is developed and released in its own repository, `tira-io/tira-frontend <https://github.com/tira-io/tira-frontend>`_. Deploy it as described there. The frontend of this repository (``tira-io/tira``) was removed.

The frontend is a static site and is configured when it is built, not when it runs. The Docker image takes two build arguments:

+----------------------+----------------------------------------------------------------------------------------------+
| Build argument       | Description                                                                                  |
+======================+==============================================================================================+
| TIRA_API_URL         | The URL at which the backend's REST API v1 and the login can be reached.                     |
+----------------------+----------------------------------------------------------------------------------------------+
| TIRA_LEGACY_API_URL  | The URL of the legacy API, i.e., of the Discourse forum.                                     |
+----------------------+----------------------------------------------------------------------------------------------+

Both default to ``https://127.0.0.1:8080``, the backend of the development stack, and the published image
``ghcr.io/tira-io/tira-frontend`` is built with these defaults. **It only works with the development stack.** For any other
environment, build your own image, e.g., ``docker build --build-arg TIRA_API_URL=https://api.example.org --build-arg
TIRA_LEGACY_API_URL=https://forum.example.org -t tira-frontend .`` in the repository of the frontend, and set
``TIRA_FRONTEND_URL`` of the backend to the address at which you serve it (see :ref:`the login setup <login_setup>`).
Users manage their API keys and sessions in the frontend (:code:`Your API keys` in the account menu).

The frontend configured in the official container is fixed to use **port 80**. Using Docker, you can, of course, remap it to any other port you prefer.

.. attention:: The frontend SHOULD be deployed behind a reverse proxy which delegates authentication using trusted headers. See :bdg-ref-secondary:`deployment` for more information on the deployment as a whole or :bdg-ref-secondary:`demo_deployment` for a stripped down example of a basic deployment for demo purposes.