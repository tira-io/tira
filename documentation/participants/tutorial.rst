.. _participant_tutorial:

Tutorial: Your First Submission to TIRA
=======================================

This tutorial takes you from a fresh machine to a code submission on TIRA. You first build and test everything locally,
and you only need an account for the last levels:

.. list-table::
   :header-rows: 1
   :widths: 8 32 60

   * - Level
     - Goal
     - What you learn
   * - 0
     - Install and verify
     - Install ``tira-cli`` and check with ``tira-cli verify-installation`` that your machine can run TIRA submissions.
   * - 1
     - A first approach
     - The contract of every approach: read ``$inputDataset``, write ``$outputDir``, and bundle everything in a Docker
       image.
   * - 2
     - Test locally
     - A **dry-run** builds your image, runs it on a public dataset of the task, and validates the output format.
       Nothing is uploaded.
   * - 3
     - Fix problems
     - How to read the validation messages.
   * - 4
     - Submit
     - Register, log in, and upload your code with ``tira-cli code-submission``.
   * - 5
     - Execute and inspect
     - Run the approach on TIRA, look at the evaluation, and download the results.
   * - 6
     - Real-world approaches
     - Models, LLMs, environment variables, and extra data.

The example approach lives in the TIRA repository at
`documentation/participants/tutorial-example <https://github.com/tira-io/tira/tree/main/documentation/participants/tutorial-example>`_
(`download as zip <https://github.com/tira-io/tira/releases/latest/download/my-approach.zip>`_)
and was tested against the public smoke test of the task ``wows-eval``. All steps work the same for every other
task, only the output format differs. Organizers can follow the :doc:`../organizers/tutorial` to see the other side.


Level 0: Install and Verify
---------------------------

You need Python 3, Git, and a running Docker (Docker Desktop, or Docker Engine with your user in the ``docker``
group).

.. code-block:: bash

   python3 -m pip install tira
   tira-cli verify-installation --local-only

A valid installation prints:

.. code-block:: text

   ✓ TIRA home is writable.
   ✓ Docker is installed (socket: unix:///var/run/docker.sock).
   ✓ Docker mounts are read- and writable.
   ✓ The tirex-tracker works and will track experimental metadata.

   Result:
   ✓ Your TIRA installation is valid.

``--local-only`` skips the checks that need an account. Without it, ``tira-cli verify-installation`` also checks your
API key and that your Docker images can be built and pushed to TIRA, so run it once more at level 4.


Level 1: A First Approach
-------------------------

TIRA makes minimal requirements. An approach is a directory with a ``Dockerfile``. When the container starts, TIRA
sets two environment variables:

* ``inputDataset``: the directory with the inputs. The format depends on the task.
* ``outputDir``: the (empty) directory where your approach must write its predictions.

The task description tells you which files to read and write. In this tutorial, we use the smoke test of the task
``wows-eval``: ``inputs.jsonl`` contains one JSON object per line with an ``id``, a ``query``, and a passage
(``unknown``). The approach must write ``outputs.jsonl`` with an ``id`` and a ``probability_relevant`` for each line.

The approach estimates the relevance by the fraction of query terms that occur in the passage:

.. literalinclude:: tutorial-example/my-approach/run.py
   :caption: my-approach/run.py
   :language: python

.. literalinclude:: tutorial-example/my-approach/Dockerfile
   :caption: my-approach/Dockerfile
   :language: docker

.. note::

   The ``ENTRYPOINT`` is the command that TIRA runs. If your image has no entrypoint, pass the full command via
   ``--command``, e.g., ``--command 'python3 /run.py'``.


Level 2: Test Locally with a Dry-Run
------------------------------------

Run the approach on the task's public dataset without uploading anything:

.. code-block:: bash

   tira-cli code-submission --path my-approach --task wows-eval --dry-run

``--dry-run`` downloads the dataset into your TIRA cache, builds the Docker image, runs it on the dataset
(``$inputDataset`` and ``$outputDir`` point to temporary directories), and validates the output:

.. code-block:: text

   ✓ The dataset pointwise-smoke-test-20250128-training is available locally.
   ✓ The code in my-approach is not in a git repository (fine for a dry-run).
   ✓ The code is embedded into the docker image my-approach-e7a3d.
   ✓ The docker image produced valid outputs on the dataset pointwise-smoke-test-20250128-training.
     (You can verify them at /tmp/tira-262_ab82)

A dry-run works in any directory. It does not need a Git repository, commits, a remote, or a clean working tree, so
you can iterate quickly. Use ``--dataset <dataset-id>`` to select a specific dataset, otherwise a public dataset of the
task is used.

.. tip::

   The sandbox on TIRA has **no internet access**. A dry-run does not enforce this, so test with your network disabled
   or make sure that models and data are part of the image (see level 6).


Level 3: Fix Problems
---------------------

Validation errors name the problem and the offending line. If the example forgets the output field, the dry-run stops
with:

.. code-block:: text

   The output is not valid. Problems: The json line misses the required field "probability_relevant": "{"id": ...}".

Typical problems:

.. list-table::
   :header-rows: 1
   :widths: 40 60

   * - Message
     - Cause and fix
   * - ``The output is not valid``
     - The output does not match the format of the task. Compare your output (the path is printed) with the task
       description.
   * - ``Building the docker image failed``
     - The ``docker build`` output above the message tells you what failed.
   * - ``No dockerfile ... exists``
     - ``--path`` must be the directory with the ``Dockerfile``, or pass ``--file``.
   * - ``Neither Docker nor Podman is installed``
     - Start Docker and run ``tira-cli verify-installation`` again.
   * - Images build but TIRA rejects them
     - Docker Desktop with containerd can produce incompatible images, see level 4.

For a fast edit-run cycle, run your code directly on the data you find in the printed output directory and use
``tira-cli evaluate`` to evaluate your predictions locally, if the truths of the dataset are public:

.. code-block:: bash

   tira-cli evaluate --predictions my-predictions --dataset <dataset-id>


Level 4: Submit
---------------

#. Create an account on `tira.io <https://www.tira.io>`_ (or on the TIRA instance of your shared task), open the
   task page, and click ``REGISTER``, and later ``SUBMIT``.
#. Log in with your token from the ``SUBMIT`` page. This stores it in your TIRA home directory:

   .. code-block:: bash

      tira-cli login --token <YOUR-TOKEN>

#. Put your approach into a Git repository, commit everything, and add a remote. TIRA records where the code came
   from, so a real submission requires a **clean** repository:

   .. code-block:: bash

      cd my-approach
      git init -b main
      git remote add origin https://github.com/<you>/my-approach.git
      git add -A && git commit -m "My first approach"
      git status    # nothing to commit, working tree clean

#. Verify the complete installation, including the credentials:

   .. code-block:: bash

      tira-cli verify-installation --task wows-eval --team <YOUR-TEAM-ID>

   Use your team ID from the task on TIRA.

#. Upload. Without ``--dry-run``, TIRA also runs the image on a spot-check dataset before the upload:

   .. code-block:: bash

      tira-cli code-submission --path . --task wows-eval

Resubmit after every change (commit first). Each submission records the Git repository and commit, so that the
organizers and you can reproduce it.


Level 5: Execute and Inspect
----------------------------

An uploaded approach is just a registered image, and it must still be executed on datasets:

* In the web interface, open the task page, select your approach, choose a dataset and the resources, and click
  ``RUN``.
* Or from the command line:

  .. code-block:: bash

     tira-cli run remote --approach wows-eval/<your-team>/<approach-name> --dataset <dataset-id>

For public datasets, you directly see outputs and evaluation. For private test datasets, organizers review the
outputs and contact you if there are errors. Download your outputs and evaluations later with:

.. code-block:: bash

   tira-cli download --approach wows-eval/<your-team>/<approach-name> --dataset <dataset-id> --all-runs --output runs

To re-run any registered approach on your own machine, see ``tira-cli run local`` in :doc:`tiracli`.


Level 6: Real-World Approaches
------------------------------

Real approaches need more than the standard library. Because the sandbox has no internet, everything must be
available offline:

* **Python dependencies**: install them in the ``Dockerfile`` (``RUN pip3 install -r requirements.txt``).
* **Hugging Face models**: either download them in the ``Dockerfile`` or reuse your local cache. With
  ``--mount-hf-model <model> ...`` models from ``$HOME/.cache/huggingface/hub`` are mounted into the container, so
  that the image stays small. The integrations for Hugging Face, PyTerrier, and ``ir_datasets`` work inside and outside
  the sandbox, see :doc:`intro`.
* **Hosted LLMs**: the sandbox offers a REST API for models, see :doc:`llms-via-rest-api`. Pass secrets (e.g., an API
  key for local tests) with ``--forward-environment-variable NAME``.
* **Other runs and data**: ``--mount-directory '$variable=DIRECTORY/RUN'`` mounts a local directory or the output of
  another approach (read-only), available as ``$variable``. ``--mount-cache`` does the same on a writable copy.
* **Network access**: if the task allows it, mark the approach with ``--allow-network``.
* **Different platform**: ``--platform host`` builds for your CPU architecture to test locally (e.g., on Apple
  Silicon). Only ``linux/amd64`` images run on TIRA.
* **Workflows**: a few tasks (e.g., TREC AutoJudge or PAN watermarking) need properties set via
  ``--set 'key=value'``. The task description says so.

Check all options with ``tira-cli code-submission --help``.

.. tip::

   Automate submissions with GitHub Actions or another CI system: install ``tira``, run ``tira-cli login --token
   $TIRA_TOKEN``, and call ``tira-cli code-submission`` on every commit to your main branch.
