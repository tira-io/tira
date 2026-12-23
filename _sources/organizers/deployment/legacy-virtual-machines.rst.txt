Legacy: Virtual Machines
========================

.. warning::

   TIRA does not use virtual machines anymore. Shared tasks are organized with datasets, Docker-based software
   submissions, and evaluators, see :doc:`../tutorial`. This page keeps the instructions for old VirtualBox-based
   installations (e.g., to maintain the archived Touché and PAN shared tasks) and will be removed.


Moderate a Task with a Master VM
--------------------------------

#. Log in to tira.io with a reviewer account.
#. (optional) Add a new organizer using :code:`Add organizer` on the website.
#. Create a master-vm (see `Set up the master VM`_).
#. Reload the VMs on the Admin Panel on the website.
#. Add a new task using :code:`Add Task` on the website. Requires a master-vm.
#. Add a new dataset using :code:`Add Dataset` on the page of the respective task. You can also add the evaluator
   data during this step.
#. Install the evaluator on the master-vm in accordance to the data entered during step 6.


Set up the master VM
--------------------

#. Create the virtual machine using :code:`tira vm-create`. The name should end with *-master*.
#. Connect to the TIRA host container:

   .. code:: bash

      docker exec -ti $(docker ps | grep 'tira-io/tira-host' | awk '{print $1}') bash

#. Give yourself permission to the VM's group on tira.io.
#. Give the master VM access to the test and truth directories.

   .. code:: bash

      vboxmanage sharedfolder add [virtualMachineId] --name [typeDirectory] --hostpath [typeDirectoryPath] --readonly --automount

   This should be done for **training-datasets-truth, test-datasets, and test-datasets-truth**.


Modifying Virtual Machines
--------------------------

- Login to the machine where the VM exists (:code:`ssh tira@betawebXYZ`).
- Locate the complete :code:`[vmName]` from :code:`tira/model/users/[users].prototext`.
- RAM
    On dockerized tira hosts: enter the docker container. You can do this using:

    .. code:: bash

        docker exec -ti $(docker ps|grep 'tira-io/tira-host'|awk '{print $1}') bash

    Then run:

    .. code:: bash

        tira vm-shutdown [userId]
        VBoxManage modifyvm [vmName] --memory [MBs]
        tira vm-start [userId]

- CPUs
    On dockerized tira hosts: enter the docker container (see above). Then run:

    .. code:: bash

        tira vm-shutdown [userId]
        VBoxManage modifyvm [vmName] --cpus [number]
        tira vm-start [userId]

- HDD space (read/write from VM, is sandboxed along with VM)
    On dockerized tira hosts: enter the docker container (see above). Then run:

    .. code:: bash

        cd /home/tira/VirtualBox\ VMs/[virtualMachineId]
        tira vm-stop $(basename "$PWD")
        VBoxManage createhd --filename data.vmdk --format VMDK --size [MBs]
        # In the following: if "SATA" does not work, try "SATA Controller" or "SATAController"
        VBoxManage storageattach $(basename "$PWD") --storagectl "SATA" --port 1 --type hdd --medium data.vmdk
        tira vm-start $(basename "$PWD")
        tira vm-ssh $(basename "$PWD")

    Use :code:`fdisk -l` to check that the new partition is indeed "/dev/sdb". Adjust below instructions otherwise.

    .. code:: bash

        sudo parted -s -a optimal /dev/sdb mklabel gpt -- mkpart primary ext4 1 -1
        sudo mkfs -t ext4 /dev/sdb1
        sudo mkdir /mnt/data
        sudo nano /etc/fstab   # add: /dev/sdb1 /mnt/data ext4 defaults 0 2
        sudo mount /dev/sdb1

- HDD space (read-only from VM, is not sandboxed)
    Follow `these instructions <https://git.webis.de/code-generic/code-saltstack/blob/master/src/srv/salt/pillars/tira-sftp-users.sls>`__.
    Then run

    .. code:: bash

        tira vm-shutdown [userId]
        VBoxManage sharedfolder add [virtualMachineId] --name data --hostpath /home/[userId]/data --readonly --automount
        tira vm-start [userId]

    .. note::
        This allows connections by SFTP, but not by SSH (as the home directory is not writable).


Troubleshooting
---------------

.. dropdown:: Error on creating a virtual machine: :code:`VBoxNetAdpCtl: Error while adding new interface: failed to open /dev/vboxnetctl: No such file or directory`,
    usually comes with an error on vm start: :code:`Nonexistent host networking interface, name 'vboxnetXX'`.

    - Log in as webis
    - Check if :code:`/dev/vboxnetctl` exists (:code:`ls /dev/vboxnetctl`). If not, proceed. If yes, there is a different
      error.
    - Run :code:`sudo modprobe vboxnetadp`
    - Run :code:`sudo modprobe vboxpci` (needs to be a separate call like here!)
    - To check if VMs are running run :code:`sudo -H -u tira VBoxManage list runningvms`
    - If so, run :code:`tira stop`
    - Wait a few seconds
    - Run :code:`sudo service vboxdrv restart`
    - Run :code:`tira start`

.. dropdown:: A virtual machine does not :code:`tira vm-start` with error :code:`is not a valid username/vmname`.

    The :code:`vbox` file might be lost. Go to :code:`/home/tira/VirtualBox VMs/**vm-name**`. If there is a
    :code:`.vbox-prev` but no :code:`.vbox` file, copy the former to create the latter (effectivley restoring it).

.. dropdown:: Read-only file system in a virtual machine.

    Restart the virtual machine.

.. dropdown:: A virtual machine has :code:`/media/training-datasets/` not mounted.

    On betaweb020:

    .. code:: bash

        sudo salt '**server**' state.apply tira

    Then maybe it is needed to restart the VM.

.. dropdown:: Prometheus says there are errors in :code:`vboxmanage list vms --long`

    Perform maintenance: "Removal of inaccessible VMs".
