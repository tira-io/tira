from django.urls import include, path

from ._admin import endpoints as admin_endpoints
from ._anonymous import endpoints as anonymous_endpoints
from ._datasets import endpoints as dataset_endpoints
from ._systems import endpoints as system_endpoints
from ._tirex import endpoints as tirex_endpoints

endpoints = [
    path("anonymous/", include(anonymous_endpoints)),
    path("datasets/", include(dataset_endpoints)),
    path("systems/", include(system_endpoints)),
    path("tirex/", include(tirex_endpoints)),
    path("admin/", include(admin_endpoints)),
]
