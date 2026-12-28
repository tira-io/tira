Organizing Tasks
================

This page is the reference for organizing a shared task on TIRA. If you set up a task for the first time, follow the
:doc:`tutorial` (it explains every step with tested example code) or use :doc:`local-shared-task` (the same workflow as
a checklist for coding agents). The page explains what happens on TIRA.

.. tip::

   The workflow in a nutshell: you prepare a **dataset card** (``README.md``) with the system inputs, the truths, a
   baseline, and an evaluator in a Git repository, validate everything locally with
   ``tira-cli dataset-submission --dry-run``, and upload it with ``tira-cli dataset-submission``. Evaluations run on
   TIRA's workers, so there is no per-organizer runner or CI integration to set up.


.. dropdown:: :material-regular:`looks_one;1.5em` Prepare and Validate the Task Locally
   :chevron: down-up

   Prepare the dataset (system inputs and truths), a baseline, and an evaluator in a Git repository, and validate them with ``tira-cli dataset-submission --dry-run``. The :doc:`tutorial` goes from the smallest possible task over custom evaluators and retrieval tasks to confidential test splits. A dry-run works in any directory, a real upload requires a clean Git repository with a commit and a remote.


.. dropdown:: :material-regular:`looks_two;1.5em` Apply for an Organizer Account
   :chevron: down-up

   You can host your own instance of TIRA. If you want to organize your task at TIRA.io, you can create an account at `tira.io <https://www.tira.io/>`_ and ask an admin to add you to the `tira_reviewer <https://www.tira.io/g/tira_reviewer>`_ group. Then, copy your API token and log in with the command line client (``pip3 install tira``):

   .. code-block:: bash

      tira-cli login --token <YOUR-TOKEN>
      tira-cli verify-installation --local-only


.. dropdown:: :material-regular:`looks_3;1.5em` Publish the Docker Image of a Custom Evaluator
   :chevron: down-up

   Built-in measures (e.g., ``accuracy``, ``nDCG@10``) run on TIRA's workers and need no evaluator image. A custom evaluator is a Docker image that gets a run and the truth data to create the run's evaluation (see `Add an Evaluator`_). In a dry-run, ``evaluator.image`` can be a directory of your repository that is built locally. TIRA only stores the reference to the image, so you must **publish the image in a public registry** (e.g., Docker Hub or the GitHub Container Registry) and use its name in the dataset card for the real upload.


.. dropdown:: :material-regular:`looks_4;1.5em` Create the Task on TIRA
   :chevron: down-up

   We assume that you have `a reviewer login to tira <#apply-for-an-organizer-account>`__.

   (1) Visit the overview of all tasks at `tira.io <https://www.tira.io/>`__.
   (2) Click on "Add Task" and fill out the form: the name, the description, your organizer (team), the website, and whether participants must register or work in teams. In the settings, you can also configure a help text for the command line, tabs of the submission form, and whether software may request network access.
   (3) Click on your newly created task. The task ID is the identifier you pass to ``tira-cli dataset-submission --task``.


.. dropdown:: :material-regular:`looks_5;1.5em` Upload the Datasets
   :chevron: down-up

   For every dataset directory (see `Add a new Dataset`_), run the command with ``--dry-run`` first, and then without it:

   .. code-block:: bash

      tira-cli dataset-submission --path datasets/my-task-smoke-test --task my-task --split train --dry-run
      tira-cli dataset-submission --path datasets/my-task-smoke-test --task my-task --split train

   The command validates the data, runs the baseline and the evaluator locally, creates the dataset on your task, uploads the system inputs and the truths, and configures the evaluator. The directory name becomes the dataset name. A ``--split`` that contains ``train`` creates a training dataset, any other split a test dataset. Open the task on TIRA to review the dataset and to edit its metadata ("Edit existing Dataset").


.. dropdown:: :material-regular:`looks_6;1.5em` Upload Public Baselines
   :chevron: down-up

   In the best case, you provide the code, a published docker image, and instructions on how to compile the code into a docker image to simplify participation in your shared tasks.

   In a dataset card, ``tira_configs.baseline.link`` may be either a public GitHub directory URL or a path relative to
   the directory containing the dataset ``README.md``. For example, use ``../../baseline`` when the dataset card is in
   ``datasets/my-task`` and the baseline is in the repository's top-level ``baseline`` directory.

   We have some examples on baselines that you can adopt for your shared task, e.g.:

   - The `minimal Touché-2026 causality extraction baseline <https://github.com/touche-webis-de/touche-code/tree/main/clef26/causality-extraction/task1-naive-baseline>`__
   - The `PAN-2026 multi-author analysis baselines and smoke test <https://github.com/pan-webis-de/pan-code/tree/master/clef26/multi-author-analysis>`__
   - The `LongEval PyTerrier retrieval baseline <https://github.com/clef-longeval/longeval-code/tree/main/clef25/pyterrier-baseline>`__
   - The `clickbait spoiling baselines from SemEval-2023 <https://github.com/pan-webis-de/pan-code/tree/master/semeval23/baselines>`__
   - The `ValueEval baseline from SemEval-2023 <https://github.com/touche-webis-de/touche-code/tree/main/semeval23/human-value-detection/1-baseline>`__
   - The baselines for `Touché-2023 at CLEF <https://github.com/touche-webis-de/touche-code/tree/main/clef23/evidence-retrieval-for-causal-questions/baseline-pyterrier>`__
   - The baseline for `PAN-2023 at CLEF <https://github.com/pan-webis-de/pan-code/tree/master/clef23/trigger-detection/baselines>`__

   Participants can test their software before they upload it. They run ``tira-cli code-submission --dry-run`` on a public smoke-test dataset of your task (see the :doc:`participant tutorial <../participants/tutorial>`) or use the :code:`tira-run` command to test an image locally. Both execute software as it would be executed in TIRA.

   You can find some examples of shared tasks that use :code:`tira-run` in their baselines to simplify participation here:

   - https://github.com/touche-webis-de/touche-code/tree/main/clef23/evidence-retrieval-for-causal-questions/baseline-pyterrier
   - https://github.com/touche-webis-de/touche-code/tree/main/clef23/multilingual-stance-classification

   We recommend that you have for all of your baselines an :code:`tira-run` example so that you can point participants to this example if their software submission fails in TIRA. For this, you need:

   - The baseline should be publicly available, e.g., at Dockerhub
   - You need a small sample of the data (can be artificial, but must have the same structure/format as the test data)

   Assuming that you have published the baseline for your task at dockerhub under the name :code:`<DOCKER_IMAGE_BASELINE>`
   and that the baseline is executed via the command :code:`<BASELINE_SOFTWARE_COMMAND>` inside the container and that you have a directory :code:`tira-sample-input` with the sample data in the git repository of your baseline, you can add the following documentation (replace the placeholders with the correct values) to your README:

   .. code::

      You can test Docker images that you would submit to TIRA locally via `tira-run`.
      The `tira-run` command executes software as it would be executed in TIRA (i.e., with sandboxing using the same command pattern).

      We recommend that you test your software locally on the sample dataset `tira-sample-input` before uploading it to TIRA to ensure that your software works correctly (this also simplifies debugging as everything is under your control and runs on your machine).

      Please install `tira-run` via `pip3 install tira`.

      After `tira-run` is installed, you can execute the baseline on the sample dataset `tira-sample-input` via this command:
      `tira-run --input-directory ${PWD}/tira-sample-input --image <DOCKER_IMAGE_BASELINE> --command <BASELINE_SOFTWARE_COMMAND>`

      This command should create the following output in `tira-output`: <TODO_ADD_EXAMPLE_OUTPUT>


------

Add an Evaluator
~~~~~~~~~~~~~~~~

An evaluator is configured in the ``evaluator`` block of the dataset card (see the :doc:`tutorial`) or, for existing datasets, in the dataset settings on TIRA ("Edit existing Dataset"). There are two kinds:

* **Built-in measures** (``evaluator.measures``): trusted code of the TIRA client, e.g., ``accuracy``, ``precision``, ``recall``, and ``f1`` (computed by the `Hugging Face evaluate <https://github.com/tira-io/hf-evaluator>`__ library, which needs **integer labels** in the truths and the runs) or IR measures such as ``nDCG@10`` for ``run.txt`` files. They need no Docker image. If a measure is missing, `create an issue <https://github.com/tira-io/tira/issues>`_.
* **A custom evaluator** (``evaluator.image`` and ``evaluator.command``): a Docker image that runs in the sandbox.

Custom evaluators get three variables as input in TIRA:

(1) the :code:`$inputDataset` variable contains the ground-truth data,
(2) the :code:`$inputRun` variable contains the to-be-evaluated run, and
(3) the :code:`$outputDir` variable points to the directory at which the evaluator should create the
     :code:`evaluation.prototext` file containing the evaluation results.

The default output format of an evaluator is :code:`prototext`. In the dataset settings, you can configure a different output format for the evaluator: :code:`json` (:code:`evaluation.json`, an object that maps measures to values), :code:`*.jsonl` (:code:`evaluation.jsonl`, one :code:`{"key": ..., "value": ...}` object per line), :code:`*.tsv` (:code:`evaluation.tsv`, :code:`measure<TAB>value`), or :code:`trec-eval-leaderboard` (:code:`evaluation.txt`, lines of :code:`run query measure value` where TIRA uses the entries of the query :code:`all`).

To run the evaluator of a dataset always on a specific worker, configure :code:`evaluator.queue` in the dataset card (:code:`tira-cli` upload, see :doc:`local-shared-task`) and start a worker that listens only on this queue. The queue defaults to :code:`evaluator`.

If your evaluator needs secrets or settings via environment variables (e.g., :code:`OPENAI_API_KEY`), add their names in the dataset settings under "Environment variables forwarded to the evaluator" (via the API: :code:`forward_environment_variable`, a JSON list such as :code:`["OPENAI_API_KEY"]`). Only the names are stored. The values are read from the environment of the process that runs the evaluation (e.g., the TIRA worker or your local :code:`tira-cli`) and are forwarded to the evaluator container. The evaluation fails with a clear message if a variable is not set.

Evaluators should produce helpful guidance for runs that are not valid (e.g., clarify the inconsistency with a message printed to stdout instead of failing with an exception). Users can see the output (stdout and stderr) and the evaluation results of unblinded evaluations (in case it is a test dataset an admin manually unblinds the evaluation after ensuring it does not leak confidential data) or all training/validation evaluations (i.e., evaluations that use a training or validation dataset as input).

Your custom evaluator must be compiled as a docker image and published in a public registry (e.g., Docker Hub) so that TIRA can load your image. Here are some recent evaluators that you can use as blueprint for your own evaluator:

- The :doc:`tutorial` contains a tested `evaluator with unit tests <https://github.com/tira-io/tira/tree/main/documentation/organizers/tutorial-example/evaluator>`__.
- The `PAN-2026 multi-author analysis evaluator <https://github.com/pan-webis-de/pan-code/tree/master/clef26/multi-author-analysis/evaluator>`__ includes a Dockerfile and unit tests for its scoring logic.
- The `Touché-2026 causality extraction evaluator <https://github.com/touche-webis-de/touche-code/tree/main/clef26/causality-extraction/task3-evaluator>`__ is a compact example that writes ``evaluation.prototext``.
- The `huggingface evaluator <https://github.com/tira-io/hf-evaluator>`__ is an evaluator that supports all evaluations in huggingface evaluate. This should be the default evaluator in most cases.
- The `evaluator for multilingual stance detection of Touché23 <https://github.com/touche-webis-de/touche-code/blob/main/clef23/multilingual-stance-classification/evaluation/evaluation.py>`__ together with `instructions on how to build the docker image <https://github.com/touche-webis-de/touche-code/tree/main/clef23/multilingual-stance-classification#build-the-evaluator>`__
- The `clickbait-spoiling-eval.py <https://github.com/pan-webis-de/pan-code/blob/master/semeval23/clickbait-spoiling-eval.py>`__ script used in the Clickbait Spoiling task at SemEval 23 together with `instructions on how to build the docker image <https://github.com/pan-webis-de/pan-code/tree/master/semeval23#development>`__ and the `command to add in TIRA <https://github.com/pan-webis-de/pan-code/tree/master/semeval23#integration-in-tira>`__.
- The `ValueEval 2023 evaluator <https://github.com/touche-webis-de/touche-code/tree/main/semeval23/human-value-detection/evaluator>`__ used in SemEval-2023.
- `ir_measures <https://github.com/tira-io/ir-experiment-platform/tree/main/ir-measures>`__ for the evaluation of IR experiments.



------


.. _add-a-dataset:

Add a new Dataset
~~~~~~~~~~~~~~~~~

.. note:: TIRA can run evaluations on confidential and public datasets. Shared tasks on confidential datasets require software submissions whereas shared tasks on public datasets can enable run submissions.

TIRA expects that every dataset is partitioned into two parts:

1. **System inputs**: This partition is passed as input to the systems that are expected to make predictions based on those inputs. Systems submitted to TIRA only have access to this part of the dataset. The system inputs should be easy to process, for instance, we recommend to use `.jsonl <https://jsonlines.org/>`_ as this data format is well supported in many diverse frameworks.
2. **Truth labels**: This partition contains the ground truth labels used to evaluate system predictions. Submitted systems do not have access to the truth labels, only the evaluator of the organizer can process the ground truth labels, to calculate evaluation measures for the output of systems. It is possible to upload the truth labels after the shared task, e.g., when the truth labels require to annotate outputs of all submitted systems.

The recommended way to add a dataset is ``tira-cli dataset-submission`` with a dataset card, see the :doc:`tutorial` and :doc:`local-shared-task`. The card describes the system inputs, the truths, the formats, the baseline, and the evaluator.

The web interface cannot create datasets: the button "New dataset" in the admin area of a task only points to this section. In the web interface, you can edit, download, and delete existing datasets.

As soon as the system inputs are ready, you define the expected output format in which systems should produce their predictions. TIRA has a set of (optional) validators (e.g., ``*.jsonl``, ``run.txt``, and ``*.tsv``, see `check_format.py <https://github.com/tira-io/tira/blob/main/python-client/tira/check_format.py>`_) for standard output formats that allow to give participants fast feedback in case their predictions have an invalid format. We recommend to use .jsonl as output format for NLP tasks and .run files for IR tasks (if a format that you would like to use is not yet supported, `please create an issue <https://github.com/tira-io/tira/issues>`_, we are able to include new formats fastly during the setup of a shared task). Use the format ``arbitrary`` if no validator fits.

If your dataset allows it and is final, we recommend that you upload it to `Zenodo <https://zenodo.org>`_ and import it to TIRA from Zenodo. Zenodo allows per-request access to datasets, so you can make the inputs publicly available to participants and leave the ground truth labels in a private record (potentially publishing it after the shared task). Zenodo aims to `operate for the next 20+ years <https://about.zenodo.org/policies/>`_, making it a perfect choice for research data produced for/in shared tasks. It is fine to have non-final datasets only in TIRA, but for final datasets, uploading them to Zenodo and importing them to TIRA from Zenodo has major benefits. TIRA can either import .zip files from Zenodo (e.g., like `zenodo.org/records/12722918/dl-top-10-docs-20240701-inputs.zip <https://zenodo.org/records/12722918/files/dl-top-10-docs-20240701-inputs.zip>`_) or the files directly.

It is important that datasets for the same task use the same format for their system inputs, including the structure and names of the files so that software submissions can run on different datasets without modification. For that reason, we renamed the :code:`arguments-training.tsv` and the :code:`labels-training.tsv` that we import from Zenodo into :code:`inputs.tsv` respectively :code:`labels.tsv`. If you split a task into a training and a test dataset, use one dataset directory (and one ``tira-cli dataset-submission`` call) per split.

.. note::

   The names of some fields in the dataset settings and the REST API (e.g., ``git_runner_image`` and ``git_runner_command``) are historic. They contain the Docker image and the command of the custom evaluator.

We recommend that you add a tiny and public smoke test dataset with ca. 10 instances so that participants can easily test their approaches (the :doc:`tutorial` shows how). If you named your public smoke test dataset `<dataset-id>` in the task `<task-id>`, participants can access it via:

.. tab-set::

   .. tab-item:: Python

      .. code:: python

       # dependencies installed via: pip3 install tira
       from tira.rest_api_client import Client

       tira = Client()
       inputs = tira.pd.inputs("<task-id>", "<dataset-id>")

   .. tab-item:: Bash

      .. code:: bash

       # the tira command is installed via pip3 install tira
       tira-cli download --dataset <task-id>/<dataset-id>

   .. tab-item:: ir_datasets

      .. code:: python

       # dependencies installed via: pip3 install tira ir_datasets
       from tira.third_party_integrations import ir_datasets

       dataset = ir_datasets.load("<task-id>/<dataset-id>")

This code will work inside and outside the TIRA sandbox (within the sandbox that has no access to the internet, the code above will use the dataset mounted read only into the container as announced via environment variables).


Now that the data is available, please configure next its evaluation by adding an `Evaluator <#add-an-evaluator>`_.



------

Test your Evaluator
~~~~~~~~~~~~~~~~~~~

As soon as you have `added a dataset <#add-a-new-dataset>`_ and `configured the evaluator <#add-an-evaluator>`_, you can test it locally and in TIRA.io. In the following, we assume that you have predictions in a directory ``my-predictions``.

.. tab-set::

   .. tab-item:: Local Testing

      Please use the ``tira-cli evaluate`` command to test your evaluator locally by passing the ID of the dataset and the directory that contains the predictions for the dataset:

      .. code:: bash

        tira-cli evaluate --predictions my-predictions --dataset DATASET-ID

      If the evaluator works as expected, the output will look like this:

      .. image:: run-evaluator-locally.png

      A ``tira-cli dataset-submission --dry-run`` evaluates the output of your baseline in the same way before the dataset is uploaded.

   .. tab-item:: Test in TIRA.io

       The simplest option to test that your evaluator works in TIRA.io is to upload the predictions so that the evaluator will run.


------

Delete a Task
~~~~~~~~~~~~~

Only administrators can delete a task (organizers ask them to). All datasets of the task must be deleted first: as long as a dataset of the task is not deleted, the deletion is refused and the web interface shows which datasets are left.

Deleting a task hides it from everyone except administrators, and participants can no longer register or submit. Datasets, runs, and evaluations stay in TIRA. The task ID is renamed to ``<task-id>__DELETED__<n>`` so that the original ID can be used for a new task. Administrators see the deleted tasks below the task list ("Deleted tasks") and can restore them there, as long as the original ID is not in use.


------

Maintenance
~~~~~~~~~~~

* Operating tira.io (valid tokens of active accounts, mounting the shared file system, reloading data): :doc:`deployment/maintenance`.
* Old virtual-machine-based shared tasks (master VMs, VirtualBox): :doc:`deployment/legacy-virtual-machines`.
