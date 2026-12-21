IR-Datasets Integration
=======================

The **only** thing you need to know about TIRA's ir_datasets integration as a user is to replace your import of
ir_datasets like so:

.. code-block:: diff
    
   - import ir_datasets
   + from tira.third_party_integrations import ir_datasets

Now you can work with ir_datasets **exactly** like you usually would. The entire rest of this page only contains
background information on what happens behind the scenes and you can safely skip it if you are not interested.


.. rubric:: Behind the Scenes

The import ``from tira.third_party_integrations import ir_datasets`` returns an object that behaves differently
inside and outside the TIRA sandbox:

**Inside the sandbox** (when a submission is executed in TIRA), ``ir_datasets.load(...)`` ignores the passed id and
always returns the single input dataset that TIRA mounted into the container (``$inputDataset``). Your code
therefore runs unchanged on every dataset of a task, without internet access. A log message tells you that
``ir_datasets`` is patched.

**Outside the sandbox** (on your machine), ``ir_datasets.load(dataset_id)`` first tries the original ``ir_datasets``.
If the id is not known there, it loads the dataset in this order:

#. A local directory that contains a ``queries.jsonl`` (documents and qrels are loaded from the same directory).
#. A dataset in TIRA, passed as ``<task-id>/<dataset-id>``. The documents and queries (and, if you have access, the
   qrels) are downloaded to your TIRA cache.

.. code-block:: python

    from tira.third_party_integrations import ir_datasets

    dataset = ir_datasets.load("<task-id>/<dataset-id>")
    for query in dataset.queries_iter():
        ...

This works for datasets that are organized as information retrieval tasks, see :doc:`/organizers/organizing-tasks`.
