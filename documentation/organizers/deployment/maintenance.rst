Maintenance of tira.io
======================

Verify all Active Accounts
--------------------------

Participants of active shared tasks in TIRA use access tokens that might expire if teams participate over multiple years. You can ensure that all the access tokens (for the TIRA UI for uploading runs and/or metadata and for the Docker registry to upload docker images) are valid via the following command (executed within the tira backend pod in kubernetes)

.. code:: bash

   ./manage.py verify_active_accounts

Next, delete the invalid tokens, they will get re-created when the page is visited again.


.. code:: bash

   ./manage dbshell
   SELECT * FROM tira_discoursetokenforuser WHERE vm_id_id = 'VM-ID';


Ensure CephFS is mounted
------------------------

On the hosts ``gammaweb01``, ``gammaweb02``, and ``gammaweb03``, add the following line to ``/etc/fstab``:

.. code:: text

   ceph.dw.webis.de:/tira		/mnt/ceph/tira	ceph	name=tira,recover_session=clean,_netdev,shared	0 0

Mount it via:

.. code:: bash

   sudo mount /mnt/ceph/tira


Changes do not show up on the website
-------------------------------------

Go to `tira-admin <https://tira.io/tira-admin>`__ and then to :code:`System Actions > Reload Data`.
