.. _TIRACLIPage:

TIRA CLI
========

You don't always need to write code to interact with TIRA. For your convenience, we offer a handy command line interface (CLI) for quick and efficient interactions with the TIRA platform.

.. note:: ``tira-cli`` is the preferred command. The legacy ``tira-run`` command is still needed when directly
    executing a container image that is not registered as a TIRA approach.


Introduction
~~~~~~~~~~~~
The TIRA CLI is part of the TIRA client for Python. To install it, install the TIRA client using

.. code:: bash

    $ pip install tira

If everything worked, the CLI's help page should display the following:

.. code-block:: bash

    $ tira-cli --help
    usage: tira-cli [-h] [-v]
                    {download,upload,evaluate,login,verify-installation,code-submission,dataset-submission,admin,run} ...

    positional arguments:
      {download,upload,evaluate,login,verify-installation,code-submission,dataset-submission,admin,run}
        download            Download runs or datasets from TIRA.io
        upload              Upload runs or datasets to TIRA.io
        evaluate            Evaluate runs locally.
        login               Login your TIRA client to the TIRA server.
        verify-installation Verify that your local TIRA client is correctly installed.
        code-submission     Make a code submission from a git repository.
        dataset-submission  Submit a new task/dataset to TIRA.
        admin               Control TIRA admin endpoints.
        run                 Run approaches in TIRA or locally.

    options:
      -h, --help            show this help message and exit
      -v, --version         show program's version number and exit


.. tip:: To quickly find out more about ``tira-cli`` or a specific subcommand, use ``tira-cli --help`` or
    ``tira-cli <subcommand> --help``.

.. important:: If you encounter any problems, check with ``tira-cli --version`` if you are up to date. Please include
    this information as well whenever you file a bug ticket for the CLI.


tira-cli login
~~~~~~~~~~~~~~

Store your API key (the token from the ``SUBMIT`` page of a task) so that all other commands are authenticated.
The token is checked against the server and saved in the TIRA home directory:

.. code-block:: bash

    tira-cli login --token <YOUR-TOKEN>

With ``--print-docker-auth``, the command also prints the credentials of the Docker registry of TIRA
(``TIRA_DOCKER_REGISTRY_USER`` and ``TIRA_DOCKER_REGISTRY_TOKEN``), e.g., for CI systems.


tira-cli verify-installation
~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Verify that the local client and its dependencies are ready before building submissions or running approaches:

.. code-block:: bash

    tira-cli verify-installation


tira-cli run local
~~~~~~~~~~~~~~~~~~

Execute an approach registered in TIRA on a local or published dataset:

.. code-block:: bash

    tira-cli run local \
      --approach trec-auto-judge/webis/Naive-AutoJudge \
      --input kiddie-20260605-training \
      --out tira-output

Use ``tira-cli run local --help`` for resource limits, environment forwarding, and directory mounts. To execute an
unregistered image directly, continue to use ``tira-run --image ... --command ...``.

Local executions run in a restricted container (all Linux capabilities are dropped). Directories that are mounted into
the container must therefore be readable (input) or readable and writable (output) for all users, otherwise the
execution fails with an error that names the directory and the ``chmod`` command to fix it.

To run the containers with a different OCI runtime, e.g., ``runsc`` of `gVisor <https://gvisor.dev/>`_, set the
``TIRA_OCI_RUNTIME`` environment variable or the ``tira_oci_runtime`` key in ``~/.tira/.tira-settings.json``:

.. code-block:: bash

    TIRA_OCI_RUNTIME=runsc tira-cli run local --approach ... --input ...

If both are configured, they must be identical, otherwise the command fails. The runtime must be registered in your
container engine (for Docker, e.g., via ``sudo runsc install`` and a restart of the Docker daemon). The OCI
runtime is shown in the output of ``tira-cli verify-installation``.


tira-cli run remote
~~~~~~~~~~~~~~~~~~~

Start remote executions of approaches on one or more datasets in TIRA:

.. code-block:: bash

    tira-cli run remote \
      --approach trec-auto-judge/webis/Naive-AutoJudge \
      --dataset kiddie-20260605-training

The ``--approach`` argument is optional. If it is omitted, ``tira-cli`` discovers all approaches that already have a
valid evaluation on one of the ``--dataset`` datasets and that require exactly the environment variables passed via
``--forward-environment-variable``. The discovered approaches are printed first, and then only the executions that
are still missing are started on all given datasets:

.. code-block:: bash

    tira-cli run remote \
      --dataset kiddie-20260605-training kiddie-20260605-test \
      --forward-environment-variable OPENAI_API_KEY


tira-cli upload
~~~~~~~~~~~~~~~

Upload the predictions (a run) of your system for a dataset. Check first that the predictions are valid:

.. code-block:: bash

    tira-cli upload --directory my-predictions --dataset <dataset-id> --system my-system --dry-run
    tira-cli upload --directory my-predictions --dataset <dataset-id> --system my-system

The dataset and the system can also be read from an `ir-metadata <https://ir-metadata.org>`_ file in the directory.
Use ``--tira-vm-id`` to select the team, ``--metadata key=value`` for custom upload fields of the task, and
``--anonymous`` to upload without authentication. See :doc:`participate` for when to prefer a code submission.


tira-cli code-submission
~~~~~~~~~~~~~~~~~~~~~~~~

Build a Docker image from a Git repository, test it, and upload it to a task. ``--dry-run`` tests everything locally
without uploading and does not need a clean Git repository. The :doc:`tutorial` explains all steps:

.. code-block:: bash

    tira-cli code-submission --path my-approach --task <task-id> --dry-run
    tira-cli code-submission --path my-approach --task <task-id>


tira-cli download
~~~~~~~~~~~~~~~~~

To download every run of one approach on a dataset, use ``--all-runs``. Each run is stored in a separate
subdirectory named after its TIRA run ID:

.. code:: bash

    tira-cli download \
      --approach trec-auto-judge/webis/tinyjudge \
      --dataset rag25-gen-20260608-test \
      --all-runs \
      --output data/experiment-runs
