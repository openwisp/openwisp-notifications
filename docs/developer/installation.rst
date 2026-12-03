Developer Installation Instructions
===================================

.. include:: ../partials/developer-docs.rst

The following diagram illustrates the role of the Notifications module
within the OpenWISP architecture.

.. figure:: ../images/architecture-v2-openwisp-notifications.png
    :target: ../../_images/architecture-v2-openwisp-notifications.png
    :align: center
    :alt: OpenWISP Architecture: Notifications module

    **OpenWISP Architecture: highlighted notifications module**

.. important::

    For an enhanced viewing experience, open the image above in a new
    browser tab.

    Refer to :doc:`/general/architecture` for more information.

.. contents:: **Table of Contents**:
    :depth: 2
    :local:

Installing for Development
--------------------------

The CI test matrix covers Python 3.11 through 3.15 with these Django
versions:

- Python 3.11: Django 5.2.
- Python 3.12, 3.13, and 3.14: Django 5.2, 6.0, and 6.1.
- Python 3.15: Django 6.1.

Install the system dependencies:

.. code-block:: shell

    sudo apt install sqlite3 libsqlite3-dev openssl libssl-dev

Fork the `openwisp-notifications repository
<https://github.com/openwisp/openwisp-notifications>`_ on GitHub, then
clone your fork. Replace ``YOUR_GITHUB_USERNAME`` with your GitHub
username:

.. code-block:: shell

    git clone git@github.com:YOUR_GITHUB_USERNAME/openwisp-notifications.git

Navigate into the cloned repository:

.. code-block:: shell

    cd openwisp-notifications/

Launch Redis:

.. code-block:: shell

    docker compose up -d redis

Setup and activate a virtual-environment (we'll be using `virtualenv
<https://pypi.org/project/virtualenv/>`_):

.. code-block:: shell

    python -m virtualenv env
    source env/bin/activate

Make sure that your base python packages are up to date before moving to
the next step:

.. code-block:: shell

    pip install -U pip wheel setuptools

Install development dependencies:

.. code-block:: shell

    pip install -e .
    pip install -r requirements-test.txt
    sudo npm install -g prettier

Create database:

.. code-block:: shell

    cd tests/
    ./manage.py migrate
    ./manage.py createsuperuser

Launch celery worker (for background jobs):

.. code-block:: shell

    celery -A openwisp2 worker -l info

Launch development server:

.. code-block:: shell

    ./manage.py runserver

You can access the admin interface at ``http://127.0.0.1:8000/admin/``.

From the repository root, run tests with:

.. code-block:: shell

    # Full CI coverage suite, including the sample app and websocket tests
    ./runtests

    # Focus a Django test module
    ./runtests openwisp_notifications.tests.test_notifications

    # Focus a websocket test
    ./runtests openwisp_notifications.tests.test_websockets.TestNotificationSockets.test_new_notification_created

    # Exclude production-incompatible tests
    ./runtests --suite --exclude skip_prod

    # Run the sample app tests
    SAMPLE_APP=1 ./runtests --suite

The full suite also runs the sample app in ``/tests/openwisp2/`` to test
extensibility. For more information, read the following section.

Run quality assurance tests with:

.. code-block:: shell

    ./run-qa-checks

Alternative Sources
-------------------

Pypi
~~~~

To install the latest Pypi:

.. code-block:: shell

    pip install openwisp-notifications

Github
~~~~~~

To install the latest development version tarball via HTTPs:

.. code-block:: shell

    pip install https://github.com/openwisp/openwisp-notifications/tarball/master

Alternatively you can install the latest development version from Git:

.. code-block:: shell

    pip install -e git+https://github.com/openwisp/openwisp-notifications#egg=openwisp_notifications
