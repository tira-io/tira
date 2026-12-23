.. _organizer_tutorial:

Tutorial: From Zero to a Shared Task in TIRA
============================================

This tutorial takes you from a fresh machine to a shared task that is ready to be uploaded to TIRA. You start with the
smallest possible task and add one feature per level:

.. list-table::
   :header-rows: 1
   :widths: 8 32 60

   * - Level
     - Dataset
     - What you learn
   * - 0
     - (none)
     - Install the client and verify that your machine can run TIRA with ``tira-cli verify-installation``.
   * - 1
     - ``spam-smoke-test``
     - A complete task with a baseline and **built-in evaluation measures**. No evaluator code is needed.
   * - 2
     - ``spam-custom-evaluator``
     - A **custom evaluator** in a Docker image, with unit tests and helpful error messages for invalid runs.
   * - 3
     - ``mini-retrieval``
     - A **retrieval task**: several input files, the TREC ``run.txt`` and ``qrels.txt`` formats, and IR measures.
   * - 4
     - ``spam-test``
     - A **confidential test split**.
   * - 5
     - (none)
     - Publish the evaluator, create the task on tira.io, and upload.

Everything is validated locally, and nothing is uploaded until level 5. All example code of this tutorial is
tested and lives in the TIRA repository at
`documentation/organizers/tutorial-example <https://github.com/tira-io/tira/tree/main/documentation/organizers/tutorial-example>`_
(`download as zip <https://github.com/tira-io/tira/releases/latest/download/shared-task.zip>`_).

.. tip::

   If you prefer to let a coding agent do the work, :doc:`local-shared-task` contains the same workflow as a checklist
   and prompt for agents. This tutorial explains the *why* behind each step.


Level 0: Install and Verify
---------------------------

You need Python 3, Git, and a running Docker (Docker Desktop, or Docker Engine with your user in the
``docker`` group). Install the TIRA client, dataset-card libraries, and evaluation backends:

.. code-block:: bash

   python3 -m pip install tira datasets huggingface_hub evaluate trectools

Then run:

.. code-block:: bash

   tira-cli verify-installation --local-only

``--local-only`` checks only your machine and needs no account. A healthy installation looks like this:

.. code-block:: text

   tira-cli verify-installation
   ✓ TIRA home is writable.
   ✓ Docker is installed (socket: unix:///var/run/docker.sock).
   ✓ Docker mounts are read- and writable.
   ✓ The tirex-tracker works and will track experimental metadata.

   Result:
   ✓ Your TIRA installation is valid.

.. list-table::
   :header-rows: 1
   :widths: 35 65

   * - Failing check
     - Typical fix
   * - TIRA home is writable
     - Set ``TIRA_CACHE_DIR`` to a directory that you can write to.
   * - Docker is installed
     - Install Docker and start the daemon (``docker ps`` must work without ``sudo``).
   * - Docker mounts are read- and writable
     - Directories of your machine must be mountable into containers (on Docker Desktop, allow the file sharing of
       your temporary directory).
   * - The tirex-tracker works
     - The tracker records metadata of experiments. If it fails, re-run with ``-v`` and check the reported error.

Without ``--local-only``, the command additionally checks that your API key is valid and that Docker images can be
built and pushed to the TIRA registry. Run the full verification at the end of the tutorial (level 5) after you
have created the task and logged in via ``tira-cli login --token <TOKEN>``.


Set Up the Repository
---------------------

Download the example of the latest TIRA release (a small archive, so you do not need to clone the TIRA repository)
and put it into a Git repository of your own. ``--dry-run`` works in any directory (also without Git, commits,
or a remote), but a real upload requires a repository with a commit, a remote, and a clean working tree, because TIRA
records the commit from which the image is built. Version control is also the best way to share your task with your
co-organizers:

.. code-block:: bash

   curl -fsSLO https://github.com/tira-io/tira/releases/latest/download/shared-task.zip
   unzip shared-task.zip
   cd shared-task
   git init -b main
   git remote add origin https://github.com/<you>/shared-task.git
   git add -A && git commit -m "Initial shared task"

The repository has this layout. Each dataset is a directory with a dataset card (``README.md``) and the data. The
baselines and the evaluator are independent directories next to the datasets, so that all datasets can share them:

.. code-block:: text

   shared-task/
   |-- datasets/
   |   |-- spam-smoke-test/          # level 1
   |   |   |-- README.md             #   the dataset card
   |   |   |-- inputs/instances.jsonl
   |   |   `-- truths/labels.jsonl
   |   |-- spam-custom-evaluator/    # level 2
   |   |-- mini-retrieval/           # level 3
   |   `-- spam-test/                # level 4
   |-- baseline/                     # the spam baseline
   |-- baseline-retrieval/           # the retrieval baseline
   `-- evaluator/                    # the spam evaluator (level 2 and 4)

.. note::

   The name of a dataset directory is used as the dataset's name in TIRA. Do not pass ``.`` or ``..`` as
   ``--path``.

How TIRA Sees a Dataset
~~~~~~~~~~~~~~~~~~~~~~~

Every dataset has two partitions, and they are the heart of the setup:

* **System inputs** (``inputs``) are mounted into submitted systems as ``$inputDataset``.
* **Truths** (``truths``) are only visible to the evaluator. Participants never see them.

TIRA runs a software on the inputs, validates its output, and hands the output (``$inputRun``) and the truths
(``$inputDataset`` of the evaluator) to the evaluator, which writes its results to ``$outputDir``.


Level 1: The Smallest Possible Task
-----------------------------------

The task: classify short messages as spam (label ``1``) or ham (label ``0``). The system inputs are ``id`` and ``text``
pairs, the truths are ``id`` and ``label`` pairs, and a system must produce ``predictions.jsonl`` with ``id`` and
``label``.

The data is tiny, so that local runs take seconds. Keep the same names and structure when you later add the real
data:

.. literalinclude:: tutorial-example/datasets/spam-smoke-test/inputs/instances.jsonl
   :caption: datasets/spam-smoke-test/inputs/instances.jsonl
   :language: json

.. literalinclude:: tutorial-example/datasets/spam-smoke-test/truths/labels.jsonl
   :caption: datasets/spam-smoke-test/truths/labels.jsonl
   :language: json

The baseline is a program in a Docker image. It reads ``instances.jsonl`` from the input directory and writes
``predictions.jsonl`` to the output directory:

.. literalinclude:: tutorial-example/baseline/predict.py
   :caption: baseline/predict.py
   :language: python

.. literalinclude:: tutorial-example/baseline/Dockerfile
   :caption: baseline/Dockerfile
   :language: docker

Now the dataset card. Its YAML front matter tells TIRA which files are inputs and truths and how to validate and
evaluate them:

.. literalinclude:: tutorial-example/datasets/spam-smoke-test/README.md
   :caption: datasets/spam-smoke-test/README.md
   :language: yaml
   :end-before: # Spam Smoke Test

The most important fields:

``configs`` / ``data_files``
   Hugging Face style definition of the two partitions. ``split: train`` marks the dataset as a training dataset.

``resolve_inputs_to`` / ``resolve_truths_to``
   The directory that becomes the root of the partition. Files are packaged relative to it, so the baseline finds
   ``instances.jsonl`` directly in ``$inputDataset``.

``default_upload_name``
   The file name that TIRA suggests to participants who upload runs. It is required.

``input_format``, ``truth_format``, ``baseline.format``
   Validators. TIRA rejects data and runs that do not match, which gives participants fast feedback. ``*.jsonl``
   needs at least two lines and supports ``required_fields``. The complete list of formats is in
   ``tira.check_format.SUPPORTED_FORMATS`` (run ``python3 -c "from tira.check_format import SUPPORTED_FORMATS;
   print(sorted(SUPPORTED_FORMATS))"``).

``baseline.command``
   The **complete** command that is executed in the container (it replaces the image's entrypoint, so start with
   ``python3 /predict.py``). ``$inputDataset`` and ``$outputDir`` are replaced by TIRA.

``baseline.link``
   The directory with the baseline's Dockerfile, relative to the dataset card (or a public GitHub ``/tree/main/``
   URL).

``evaluator.measures``
   Built-in measures. For classification, ``accuracy``, ``precision``, ``recall``, and ``f1`` are computed with the
   Hugging Face ``evaluate`` library. These metrics need integer labels, so the truths and the predictions use ``1`` and
   ``0`` instead of strings (if you must keep string labels, ``re_map`` in the run format ``config`` translates them).
   ``id_field`` and ``value_field`` identify the instance id and the predicted label.

Validate the packaging of the data first. ``--skip-baseline`` skips the Docker build and run:

.. code-block:: bash

   tira-cli dataset-submission --path datasets/spam-smoke-test --task spam --split train --dry-run --skip-baseline

Then run the complete workflow: package data, build the baseline, run it in a sandbox, validate its output, and
evaluate it:

.. code-block:: bash

   tira-cli dataset-submission --path datasets/spam-smoke-test --task spam --split train --dry-run

On success, the last line shows the evaluation of your baseline:

.. code-block:: text

   ✓ The configuration of the dataset datasets/spam-smoke-test is valid.
   ✓ The system inputs are valid.
   ✓ The truth data is valid.
   ✓ The baseline is loaded from .../baseline.
   ✓ The baseline .../baseline is embedded in a Docker image.
   ✓ The evaluation of the baseline produced valid outputs: {'accuracy': 0.875, 'precision': 0.8, 'recall': 1.0, 'f1': 0.8889}.

The baseline is not perfect on purpose: it flags message 4 ("Are you free to review my pull request today?") as spam,
which shows that the evaluation does what you expect. ``--task`` is only used for the upload, so any name works in a
dry run.

.. note::

   The built-in Hugging Face measures download the metric definitions on first use, so the machine that runs this
   step needs internet access. These measures are computed by trusted code of the TIRA client, not in a container.


Level 2: A Custom Evaluator
---------------------------

Built-in measures are the easiest option and the right choice for standard tasks. As soon as your task needs
different measures (e.g., a domain-specific score), you write an evaluator. An evaluator is a program in a Docker
image that gets:

``$inputRun``
   the directory with the run (the output of a system or the baseline),

``$inputDataset``
   the directory with the truths, and

``$outputDir``
   the directory in which it writes ``evaluation.prototext``.

The prototext file contains one block per measure:

.. code-block:: text

   measure {
     key: "accuracy"
     value: "0.875"
   }

A good evaluator tells participants what is wrong with an invalid run. They can see its output for their own runs, so
print a clear message and exit with a non-zero code instead of failing with a stack trace:

.. literalinclude:: tutorial-example/evaluator/evaluator.py
   :caption: evaluator/evaluator.py
   :language: python

Test the scoring logic without Docker. Include tests for valid, malformed, and incomplete runs:

.. literalinclude:: tutorial-example/evaluator/test_evaluator.py
   :caption: evaluator/test_evaluator.py
   :language: python

.. code-block:: bash

   cd evaluator && python3 -m unittest -v && cd ..

.. literalinclude:: tutorial-example/evaluator/Dockerfile
   :caption: evaluator/Dockerfile
   :language: docker

The dataset card differs from level 1 only in the ``evaluator`` block:

.. literalinclude:: tutorial-example/datasets/spam-custom-evaluator/README.md
   :caption: datasets/spam-custom-evaluator/README.md (excerpt)
   :language: yaml
   :start-at: evaluator:
   :end-before: ---

An ``image`` that is a directory (relative to the dataset card) is built locally. This lets you iterate without
publishing anything. Run the complete workflow:

.. code-block:: bash

   tira-cli dataset-submission --path datasets/spam-custom-evaluator --task spam --split train --dry-run

The evaluator runs in a sandbox without network access, with the run as ``$inputRun``, the truths as
``$inputDataset``, and a writable ``$outputDir``. Expect:

.. code-block:: text

   ✓ The evaluation of the baseline produced valid outputs: {"accuracy": 0.875, "precision": 0.8, "recall": 1.0, "f1": 0.8889}.

.. important::

   The directory shortcut is for local development only. A real upload needs an image that TIRA can pull. You publish
   it in level 5.

Evaluators that are not written in Python work the same way.


Level 3: A Retrieval Task
-------------------------

Many shared tasks are retrieval tasks. They differ in three ways: the system inputs consist of several files, runs are
TREC ``run.txt`` files, and the truths are ``qrels.txt`` files. For these standard formats you do not need an
evaluator.

.. code-block:: text

   datasets/mini-retrieval/
   |-- README.md
   |-- inputs/
   |   |-- queries.jsonl       {"qid": "q1", "query": "solar panels"}
   |   `-- documents.jsonl     {"docno": "d01", "text": "Solar panels convert ..."}
   `-- truths/
       `-- qrels.txt           q1 0 d01 2     (qid, 0, docno, graded relevance)

.. literalinclude:: tutorial-example/baseline-retrieval/retrieve.py
   :caption: baseline-retrieval/retrieve.py
   :language: python

.. literalinclude:: tutorial-example/datasets/mini-retrieval/README.md
   :caption: datasets/mini-retrieval/README.md
   :language: yaml
   :end-before: # Mini Retrieval

What changed compared to the spam task:

* ``input_format`` is ``arbitrary`` because the inputs are two ``.jsonl`` files and ``*.jsonl`` expects exactly one.
  The ``arbitrary`` format accepts any content, so describe the files precisely in the README.
* ``truth_format`` is ``qrels.txt`` and ``baseline.format`` is ``run.txt``. A run needs at least five lines and, by
  default, three queries (here lowered with ``minimum_queries``).
* ``evaluator.measures`` uses ``nDCG@10``, ``P@10``, and ``RR``. These are computed by trusted code on ``run.txt`` and
  ``qrels.txt``.
* ``default_upload_name`` is ``run.txt``.

.. code-block:: bash

   tira-cli dataset-submission --path datasets/mini-retrieval --task retrieval --split train --dry-run

The tiny corpus makes the naive baseline look perfect on nDCG, which is fine for a smoke test. Use a real subsample for
the datasets participants test against.


Level 4: A Confidential Test Split
----------------------------------

In a real shared task, participants develop on training data and are evaluated on a test dataset whose truths they never
see. The dataset card decides the type of the dataset: the split name ``test`` registers a *test* dataset, a split name
that contains ``train`` registers a *training* dataset. Everything else stays the same, so a system that works on the
training dataset works unchanged on the test dataset.

The example ``spam-test`` shows the differences:

.. literalinclude:: tutorial-example/datasets/spam-test/README.md
   :caption: datasets/spam-test/README.md (excerpt)
   :language: yaml
   :start-at: split: test
   :end-before: ---

* ``split: test`` makes it a test dataset. Pass the same name to ``--split``.

.. code-block:: bash

   tira-cli dataset-submission --path datasets/spam-test --task spam --split test --dry-run

Keep the truths of a test dataset confidential:

* Do **not** commit them to the public repository (add ``datasets/*-test/truths`` to ``.gitignore``, or use a private
  repository for the test dataset).
* ``tira-cli dataset-submission`` packages the files that are in the directory that you pass, so run the upload from a
  checkout that contains the truths.
* Make sure that the ``inputs`` directory contains no labels, because it is uploaded as the system inputs.

Larger Datasets and Other Layouts
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The same card structure scales to realistic tasks:

* **Many files per instance.** Use glob patterns in ``data_files`` (e.g., ``path: ["*/*/*.txt"]`` for inputs and
  ``["*/*/*.json"]`` for truths) and ``resolve_inputs_to: "."``. See the
  `PAN 2026 multi-author analysis smoke test <https://github.com/pan-webis-de/pan-code/tree/master/clef26/multi-author-analysis/smoketest>`_
  for nested inputs and truths with a custom evaluator image.
* **Upper size limits and more format options.** ``input_format.config`` takes options such as ``max_size_mb``.
* **Baselines from a public repository.** Set ``baseline.link`` to a GitHub URL
  (``https://github.com/<owner>/<repo>/tree/main/<directory>``) and use ``baseline.file`` if the Dockerfile has a
  non-default name.
* **Large datasets.** Upload final datasets to Zenodo and import them to TIRA (see :doc:`organizing-tasks`).
* **Reference setups.** These recent repositories show complete tasks:

  * `Touché 2026 causality extraction <https://github.com/touche-webis-de/touche-code/tree/main/clef26/causality-extraction>`_
    (spot-check dataset, naive baseline, and evaluator),
  * `Touché 2026 fallacy detection <https://github.com/touche-webis-de/touche-code/tree/main/clef26/fallacy-detection>`_
    (data, naive baseline, and evaluator),
  * `PAN 2026 multi-author analysis <https://github.com/pan-webis-de/pan-code/tree/master/clef26/multi-author-analysis>`_
    (evaluator with tests, output verifier, naive baseline, and smoke test).


Level 5: Publish and Upload
---------------------------

When all four datasets pass the dry run, you do the last steps once per dataset.

1. **Publish the evaluator image.** TIRA must be able to pull it, and a pinned version keeps past evaluations
   reproducible (do not use ``latest`` for a final task):

   .. code-block:: bash

      docker build --tag ghcr.io/<you>/spam-evaluator:1.0.0 evaluator/
      docker push ghcr.io/<you>/spam-evaluator:1.0.0

   Then replace the directory by the image in the dataset card and re-run the dry run:

   .. code-block:: yaml

      evaluator:
        image: "ghcr.io/<you>/spam-evaluator:1.0.0"
        command: "python3 /evaluator.py --run ${inputRun} --truths ${inputDataset} --output ${outputDir}"

   Datasets with built-in ``measures`` need no image.

2. **Publish the baseline** so that participants can reproduce it. Its repository can be the one that you have
   created (see :doc:`organizing-tasks`, "Upload Public Baselines", for ``tira-run`` examples).

3. **Get an organizer account and log in.** Ask an admin at `tira.io <https://www.tira.io/>`_ to add you to the
   `tira_reviewer <https://www.tira.io/g/tira_reviewer>`_ group, create the task via "Add Task", and copy your API token
   from tira.io:

   .. code-block:: bash

      tira-cli login --token <TOKEN>
      tira-cli verify-installation --task <TASK-ID> --team <TEAM-ID>

   Use the task ID and your organizer team ID. The full verification also checks your API key and image uploads.

4. **Upload.** Run the same command as in the dry run, without ``--dry-run``. ``--task`` is now the id of the task on
   tira.io:

   .. code-block:: bash

      tira-cli dataset-submission --path datasets/spam-smoke-test --task <TASK-ID> --split train

   This registers the dataset, uploads the system inputs and the truths, and configures the evaluator. The baseline
   image is **not** uploaded by this command, only built and tested locally.

   Uploaded datasets are confidential by default, including training splits. On the task page, open "Manage Datasets",
   select the smoke test under "Edit existing Dataset", set "Public Access to the Data and Submissions" to public,
   and submit the changes. Keep test datasets confidential.

5. **Test the uploaded evaluation configuration locally.** Evaluate predictions against the new dataset:

   .. code-block:: bash

      tira-cli evaluate --predictions my-predictions --dataset <DATASET-ID>

6. **Review before you announce.** Inspect the generated archives, verify that no truths are in the inputs, check the
   licenses, and let a second person review the evaluation results. For tasks with test data, an admin unblinds
   the evaluations only after checking that they do not leak confidential information.


Troubleshooting
---------------

.. list-table::
   :header-rows: 1
   :widths: 40 60

   * - Message
     - Cause and fix
   * - ``The git repository ... is not clean``, ``No remotes found for the git repository``, ``No commits in the git repository``
     - Only a real upload (without ``--dry-run``) requires a clean Git repository with a commit and a remote. Run
       ``git add -A && git commit`` and ``git remote add origin <url>``.
   * - ``sh: 1: --input: not found``
     - ``baseline.command`` replaces the entrypoint. Start the command with the program (``python3 /predict.py ...``).
   * - ``No unique *.jsonl file was found, only the files [] were available``
     - The run is empty or has several ``.jsonl`` files. Check the output of the baseline and that it writes into
       ``$outputDir``.
   * - ``The *.jsonl file contains only 1 lines``
     - ``*.jsonl`` needs at least two lines. Lower ``minimum_lines`` in the format ``config`` or add data.
   * - ``The run file contains only N lines`` or ``only N queries``
     - ``run.txt`` needs five lines and three queries by default. Set ``minimum_queries`` in ``config`` for tiny
       datasets.
   * - ``invalid literal for int() with base 10: 'spam'``
     - Hugging Face measures need integer labels. Use integers in truths and runs, or add ``re_map`` to the run format ``config``.
   * - ``Please specify a non-empty 'default_upload_name'``
     - Add ``default_upload_name`` to ``tira_configs``.
   * - ``I could not import the datasets library``
     - ``python3 -m pip install datasets huggingface_hub``.
   * - The evaluator works locally, but fails in TIRA
     - The image is probably not published or private, or it needs network access or writes outside ``$outputDir``.
       Evaluators run in a sandbox without network access.
