Guidelines
----------

General
^^^^^^^

#.  **REST-APIs MUST follow** `JSON:API <https://jsonapi.org/format/>`_

    for requests, responses and errors. The content type is ``application/vnd.api+json``. The guidelines below only
    describe what JSON:API leaves open or what is easily overlooked.
#.  **The version MUST be part of the URL**, e.g., ``/v1/tasks``.

    The other examples on this page omit ``/v1``.
#.  **REST-APIs MUST be stateless**

    Clients authenticate each request with the header ``Authorization: Bearer <token>``, never with a cookie. Logins and
    API keys use the same kind of token.
#.  **REST-APIs MUST be at least** `maturity level 2 <https://en.wikipedia.org/wiki/Richardson_Maturity_Model#Level_2:_HTTP_verbs>`_,

    i.e., URIs point to resources and proper HTTP verbs are used.
#.  **GET requests MUST NOT change any resource**
#.  `ULID <https://github.com/ulid/spec>`_ **SHOULD be used**
    
    when generating random unique identifiers for resources to combine the advantages of UUIDs with those of
    autoincremented primary keys (especially performance through sortability).
#.  **Resources MUST be plural names except if it is a single resource.**

    For example, ``/users`` for all users and ``/users/1234`` for a single user with ID ``1234`` but the resource
    ``avatar`` is singular in ``/users/1234/avatar`` since a user has exactly one avatar.
#.  **Resources MUST NOT be verbs**
#.  **URIs MUST NOT end with a slash.**

    ``/users`` and ``/users/`` are different URIs, and only the first one exists.
#.  **Collections SHOULD be nested if clients only need them within their parent**

    For example, the registrations for a task are only needed together with that task: ``/tasks/1234/registrations``. If
    clients need a collection across several parents, it is flat and has a filter for the parent, e.g.,
    ``/tasks?filter[organizer]=webis``.
#.  **A collection MAY be available at several levels if clients need it. All its URIs MUST share one implementation.**

    For example, the page of a submission only needs the evaluations of that submission
    (``/tasks/1234/submissions/5678/evaluations``), while the leaderboard needs those of all submissions to the task
    (``/tasks/1234/evaluations``). Both return the same resources with the same fields, filters, and permissions. The URI
    only determines the parent that the collection is limited to.
#.  **Relationships SHOULD point from the child to the parent**

    For example, a task refers to its organization. An organization does not list its tasks, since there can be many and
    the user may not be allowed to see all of them. They are available through a filter.
#.  **URIs MUST be in lower kebab case**
    
    This means especially that underscores MUST NOT be used in URIs to avoid problems when the URI underlined.
#.  **Parameters and fields MUST be in lower camel case**

    following the `Google JSON Style Guide <https://google.github.io/styleguide/jsoncstyleguide.xml?showone=Property_Name_Format#Property_Name_Format>`_
#.  **Boolean fields SHOULD be named without a prefix**, e.g., ``featured`` instead of ``isFeatured``.
#.  **Resources MUST NOT contain what the current user may do with them**

    For example, a task has no field ``canEdit``. Clients compare the organizer of the task with the organizations in
    ``/user``. The server checks the permissions of each request regardless.
#.  **GET requests SHOULD NOT contain payload**

    This is recommended by `Mozilla <https://developer.mozilla.org/en-US/docs/Web/HTTP/Methods/GET>`_.

#.  **The query parameter** ``fields[<type>]`` **MAY be used with GET requests to only retrieve certain fields.**

    For example, the hypothetical GET request ``/users?fields[users]=lastName,age`` returns only the last name and age of
    all users.



Errors
^^^^^^

#.  **404 SHOULD be used instead of 401 or 403**

    if these would disclose to an unauthorized party that the resource exists
#.  **If a URL points at an existing resource, all parent URLs MUST NOT return a 404.**

    For example, if ``/users/1234`` returns a 200, then ``/users`` must exist and cannot return 404. If it cannot be
    accessed by anyone, 403 should be returned or, if the user could access it by logging in, 401.
#.  **Endpoints MUST respond with appropriate HTTP status codes.**
#.  **Errors MUST NOT be conveyed using a 2xx HTTP status codes.**
#.  **Errors MUST be reported as** `JSON:API error objects <https://jsonapi.org/format/#error-objects>`_.

    For example, creating a user without a name returns a 400 with the following body:

    .. code:: json

        {
            "errors": [
                {
                    "status": "400",
                    "code": "required",
                    "detail": "This field is required.",
                    "source": { "pointer": "/data/attributes/name" }
                }
            ]
        }

#.  **Unexpected errors MUST return a 500 with an** ``id`` **and MUST NOT reveal details.**

    The log contains the same ``id`` together with the stack trace. If a user includes the ``id`` in a support ticket,
    we can find out what went wrong. All resources of the v1 API do this automatically.



Filtering and Pagination
^^^^^^^^^^^^^^^^^^^^^^^^

#.  **Big collections MUST be paginated and SHOULD be filterable**
#.  **Filters MUST have the form** ``filter[<field>]=<value>``

    as `recommended by JSON:API <https://jsonapi.org/recommendations/#filtering>`_, e.g.,
    ``/users?filter[lastName]=Doe``. All fields of a resource SHOULD be available as filters. Fields that the user cannot
    see MUST NOT be, since the filter would reveal their value.
#.  **Unknown filters MUST return a 400.**

    Otherwise, a typo returns the entire collection.
#.  **Pagination MUST use** ``page[offset]`` **and** ``page[limit]``

    A collection that is large and changes often MAY use ``page[cursor]`` instead of ``page[offset]``, but MUST NOT
    support both.
#.  **Clients SHOULD follow** ``links.next`` **to read an entire collection**

    instead of building the URLs themselves. This works with offsets and cursors.
#.  **Empty collections MUST return a 200 with an empty list.**

    This also applies if no element matches the filters.



Creating, Updating, and Deleting
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

#.  **If clients choose the ID of a new resource, an ID that is already taken MUST return a 409.**

    The existing resource MUST NOT change.
#.  **The ID of a resource MUST NOT change.**
#.  **Resources that others still depend on MUST NOT be deleted.**

    For example, deleting an organization that still has tasks returns a 409.
#.  **Resources MUST be updated using PATCH**
    (`as defined by JSON:API <https://jsonapi.org/format/#crud-updating>`_). **PUT MUST NOT be used.**

    Only the attributes in the request change; all others keep their value. For example, the following HTTP request
    renames the user with ID ``1234`` to ``newname``:

    .. code:: http

        PATCH /users/1234 HTTP/1.1
        Host: example.org
        Accept: application/vnd.api+json
        Content-Type: application/vnd.api+json
        Authorization: Bearer <token>

        {
            "data": {
                "type": "users",
                "id": "1234",
                "attributes": { "username": "newname" }
            }
        }

    ``type`` and ``id`` are required. `JSON Patch <https://www.rfc-editor.org/rfc/rfc6902>`_ is not supported.
#.  **Files MUST be uploaded as** ``multipart/form-data``

    since JSON cannot contain files. This is the only exception to JSON:API for requests. The response and its errors
    follow JSON:API as usual.
