.. _frontend:

Deploying the Frontend
======================

TIRA's frontend is developed and released in its own repository, `tira-io/tira-frontend <https://github.com/tira-io/tira-frontend>`_. Deploy it as described there. The frontend of this repository (``tira-io/tira``) was removed.

The frontend is configured using the following environment variables:

+----------------------+----------------------------------------------------------------------------------------------+
| Environment Variable | Description                                                                                  |
+======================+==============================================================================================+
| TIRA_REST_BASE_URL   | The URL at which the backend's REST-API can be reached.                                      |
+----------------------+----------------------------------------------------------------------------------------------+

The frontend configured in the official container is fixed to use **port 80**. Using Docker, you can, of course, remap it to any other port you prefer.

.. attention:: The frontend SHOULD be deployed behind a reverse proxy which delegates authentication using trusted headers. See :bdg-ref-secondary:`deployment` for more information on the deployment as a whole or :bdg-ref-secondary:`demo_deployment` for a stripped down example of a basic deployment for demo purposes.