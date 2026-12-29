.. _demo_deployment:

Demo Deployment
===============

.. todo:: This documentation is still a stub and represents a target state; that is, it does not work yet.

.. code:: yaml

    services:
        tira-backend:
            image: ghcr.io/tira-io/tira-backend
            restart: unless-stopped
            environment:
                TIRA_BROKER_URL: "amqp://broker.tira.local"
                TIRA_RESULTS_BACKEND_URL: "redis://results.tira.local:6379/0"
            external_links:
                - "broker:broker.tira.local"
        tira-frontend:
            build:
                context: https://github.com/tira-io/tira-frontend.git
                args:
                    TIRA_API_URL: https://api.tira.local
                    TIRA_LEGACY_API_URL: https://api.tira.local
            restart: unless-stopped
        tira-worker-1:
            image: ghcr.io/tira-io/tira-worker
            restart: unless-stopped
            environment:
                TIRA_BROKER_URL: "amqp://broker.tira.local"
                TIRA_RESULTS_BACKEND_URL: "redis://results.tira.local:6379/0"
                TIRA_API_KEY: "so-secret"
                TIRA_WELLKNOWN_URL: "https://api.tira.local/.well-known/tira/client"
            external_links:
                - "nginx:api.tira.local"
                - "broker:broker.tira.local"
        auth:
            image: ghcr.io/authelia/authelia
            restart: unless-stopped
            volumes:
                - ./authelia/configuration.dev.yml:/config/configuration.yml
                - ./authelia/users-database.yml:/config/users_database.yml
        broker:
            image: rabbitmq:4-management
            restart: unless-stopped
            ports:
            - "5672:5672"
        results-backend:
            image: redis:8-alpine
            restart: unless-stopped
            ports:
            - "6379:6379"
        s3mock:
            image: adobe/s3mock
            restart: unless-stopped
            ports:
            - "9090:9090"
            - "9191:9191"
        nginx:
            image: ghcr
            ports:
                - "8080:80"
            volumes:
                - ./nginx/tira.conf:/config/nginx/site-confs/tira.conf
                - ./nginx/tira-backend.conf:/config/nginx/site-confs/tira-backend.conf
                - ./nginx/auth.conf:/config/nginx/site-confs/auth.conf
                - ./nginx/snippets/:/config/nginx/snippets/
                - ./nginx/certs/:/etc/nginx/certs/


And add the following entries to your hosts file:

.. code::

    127.0.0.1   www.tira.local
    127.0.0.1   api.tira.local
    127.0.0.1   auth.tira.local

.. hint:: On Linux and MacOS you can find the hosts file under ``/etc/hosts``.


.. umlet-figure:: ../../development/images/architecturestack.uxf

    The architecture of TIRA's deployment. For the demo deployment we use nginx and Authelia, which are replaced with
    Discourse and Disraptor for production. The reverse proxy delegates authentication to the authentication provider
    and adds trusted header fields to the requests to TIRA's backend and frontend.