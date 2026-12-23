.. _ParticipatePage:

Participating in a Shared Task
==============================

This page is the reference for participating in a shared task. If you submit for the first time, follow the
:doc:`tutorial`, which goes from ``tira-cli verify-installation`` over a local dry-run to your first submission.

.. note:: This page assumes that you already created a user account. The examples use the task ``wows-eval``, but it
    works the same for any other task.


.. _JoinTask:

Joining a Task
--------------

To join a task, visit `tira.io/tasks <https://www.tira.io/tasks>`_, search for the task you would like to submit to,
and click its name to find the task's page.

Now you either have a button titled ``SUBMIT``, since you already
registered a group for this task, or it says ``REGISTER``. In the latter case, click on ``REGISTER``, fill out the form
that pops up appropriately, and confirm the registration by pressing ``Submit Registration``. After a reload, you should
see a ``SUBMIT`` button.

.. figure:: images/irbenchmarks_task_view.png
    :width: 300
    :align: center

    The task view for ``ir-benchmarks``. The ``REGISTER`` button could read ``SUBMIT``, if you are part of a group already.

Click on ``SUBMIT``. TIRA offers different types of submissions (see :ref:`PrepareSubmission`). Your API key (token)
for the command line is on the ``SUBMIT`` page.


.. _Requirements:

Requirements to your Software
-----------------------------

TIRA aims to enable double-blind evaluation of ideas and approaches in diverse domains. Therefore, we aim to make minimal requirements to the software that implements your ideas and approaches. We need that software is POSIX compatible and shipped in a Docker image and reads its inputs from a dynamic input directory (via the ``$inputDataset`` variable) and writes the results to a dynamic output directory (via the ``$outputDir`` variable).

On a high level, your software is compatible if it can be invoked like this:

.. code-block::

   your-software --input-directory $inputDataset --output-directory $outputDir

.. note:: Please note that TIRA makes environment variables available so that you do not need to pass the input and output directory via the command line, your software has access to the following environment variables:

   - ``inputDataset``: Points to the POSIX path containing the input dataset. The format and structure of the contents of this directory depend on your task.
   - ``outputDir``:  Points to the POSIX path containing where your software should store its predictions. The expected format structure how your software should store its predictions depends on your task.

For reproducibility and confidentiality reasons, the sandbox in TIRA has no internet access, so models and data must be part of the image (or mounted, see :doc:`tiracli`). If your approach depends on hosted language models, see :doc:`Usage of LLMs via REST API <llms-via-rest-api>`.


.. _PrepareSubmission:

Types of Submissions
--------------------

.. tab-set::

    .. tab-item:: Code Submission
        :sync: code-submission

        Code submissions are the recommended form of submitting to TIRA. Code submissions are compatible with CI/CD systems like `Github Actions <https://github.com/features/actions>`_ and build a docker image from a git repository while collecting important experimental metadata to improve transparency and reproducibility.

        The requirements for code submissions are:

        (1) Your approach is in a git repository (with a commit and a remote).
        (2) Your git repository is complete, i.e., contains all code and a Dockerfile to bundle the code.
        (3) Your git repository is clean.
            E.g., ``git status`` reports "nothing to commit, working tree clean".

        When those requirements are fulfilled, code submissions perform the following steps:

        (1) Build the docker image from the git repository while `tracking  important experimental meta data <https://github.com/tira-io/tirex-tracker>`_ (e.g., on git, code, etc.).
        (2) Run the docker image on a small spot check dataset to ensure it produces valid outputs.
        (3) Upload the docker image together with the meta data to TIRA.

        With ``--dry-run``, the first two steps run on your machine without uploading anything, and the requirements
        (1) to (3) do not apply. This is the fastest way to develop and debug your approach.

    .. tab-item:: Run Upload
        :sync: upload-submission

        The run upload is the simplest form of submitting and requires you to run the evaluation yourself and
        upload the :term:`runfile`. As such it has two notable drawbacks such that we discourage from using it:

        (1) Participants need access to the dataset. This may not be possible (e.g., due to legal reasons) or desirable
            (e.g., to avoid that future models profit from the author's analysis of the dataset).
        (2) The result is not verifiable -- the organizer can not ensure that your model actually produced the runfile.

        Run uploads are only possible for tasks that enable them.

.. hint:: If you want to use the simplest type of submission that the organizers can verify, we recommend a **Code Submission** as this works with Github Actions or other CI/CD automations.

.. note:: Images that you built yourself (e.g., in your own CI) are also submitted via ``tira-cli code-submission``.
    With ``--external-docker-registry`` you can upload the image to another public registry instead of the registry of
    TIRA.


.. _SubmitSubmission:

Submitting
----------

At this point, you came up with a brilliant idea and would like to submit it to TIRA for evaluation and to take pride in
your leaderboard position.

.. tab-set::

    .. tab-item:: Code Submission
        :sync: code-submission

        (1) Install the TIRA client via ``pip3 install tira``.

        (2) Authenticate your tira client using your API key (token) from your ``SUBMIT`` page:

            .. code-block:: bash

                tira-cli login --token <YOUR-TOKEN>

        (3) Ensure that your TIRA installation is valid by running ``tira-cli verify-installation``. A valid output should look like:

            .. figure:: images/tira-verify-installation.png
                :width: 700
                :align: center

        (4) Optional: test with a dry-run (see the :doc:`tutorial`):

            .. code-block:: bash

                tira-cli code-submission --path approach-xyz/ --task wows-eval --dry-run

        (5) Commit all changes and upload. Assuming that your code is in the directory ``approach-xyz`` and you submit
            to the task ``wows-eval``:

            .. code-block:: bash

                tira-cli code-submission --path approach-xyz/ --task wows-eval

            A valid output should look like:

            .. figure:: images/tira-code-submission.png
                :width: 900
                :align: center

        Use ``--command`` if your image has no entrypoint, ``--mount-hf-model`` to reuse local Hugging Face models,
        and ``--forward-environment-variable`` for secrets. All options are explained by
        ``tira-cli code-submission --help``.

    .. tab-item:: Run Upload
        :sync: upload-submission

        (1) Install the TIRA client via ``pip3 install tira`` and log in via ``tira-cli login --token <YOUR-TOKEN>``.

        (2) Run your system on the dataset yourself. Download the inputs of a public dataset via
            ``tira-cli download --dataset <task-id>/<dataset-id>``.

        (3) Check that your predictions are valid without uploading them:

            .. code-block:: bash

                tira-cli upload --directory my-predictions --dataset <dataset-id> --system my-system --dry-run

        (4) Upload the predictions (remove ``--dry-run``):

            .. code-block:: bash

                tira-cli upload --directory my-predictions --dataset <dataset-id> --system my-system

            The dataset and the system name can also come from an `ir-metadata <https://ir-metadata.org>`_ file in
            the directory. ``--tira-vm-id`` selects the team if you are in several teams, ``--metadata key=value`` adds
            custom fields that the task's upload form defines, and ``--anonymous`` uploads without authentication (you
            get a code to claim the submission later).


.. _ExecuteSubmission:

Execute Your Submission
-----------------------

Now that you have uploaded your code submission, you can execute it within TIRA (this is not needed for run uploads). Navigate to your task page and select your submission. Then, select the resources and dataset on which your submission should run, and click "RUN":


.. figure:: images/tira-execute-sandboxed.png
   :width: 700
   :align: center

You can also start executions with ``tira-cli run remote`` (see :doc:`tiracli`).

After your software was executed, you can directly see the outputs and evaluation scores for public training datasets. For private or test datasets, the organizers will manually review the output of your system and will contact you in case there are errors.
