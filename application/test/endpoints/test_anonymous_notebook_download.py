import os
from pathlib import Path
from unittest.mock import Mock, patch

from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory

from tira_app.endpoints.v1._anonymous import render_notebook_of_submission


class TestAnonymousNotebookDownload(SimpleTestCase):
    def _render_notebook(self, notebook_html):
        upload = Mock(has_metadata=True, metadata_has_notebook=True)
        upload.get_path_in_file_system.return_value = Path("/anonymous-upload")
        request = APIRequestFactory().get(
            "/v1/anonymous/view/submission-id/jupyter-notebook.html",
            HTTP_X_DISRAPTOR_APP_SECRET_KEY=os.getenv("DISRAPTOR_APP_SECRET_KEY"),
        )

        with (
            patch("tira_app.endpoints.v1._anonymous.modeldb.AnonymousUploads.objects.get", return_value=upload),
            patch("tira_app.endpoints.v1._anonymous.load_notebook", return_value={"notebook_html": notebook_html}),
        ):
            return render_notebook_of_submission(request, "submission-id")

    def test_active_notebook_html_is_downloaded_instead_of_rendered(self):
        notebook_html = '<script>fetch("/v1/admin/docker-software-review/1")</script><svg onload="alert(1)"></svg>'

        response = self._render_notebook(notebook_html)

        self.assertEqual('attachment; filename="jupyter-notebook.html"', response["Content-Disposition"])
        self.assertEqual("sandbox", response["Content-Security-Policy"])
        self.assertEqual("nosniff", response["X-Content-Type-Options"])

    def test_notebook_download_preserves_rendered_html(self):
        notebook_html = "<!doctype html><html><body><h1>Experiment results</h1></body></html>"

        response = self._render_notebook(notebook_html)

        self.assertEqual(200, response.status_code)
        self.assertEqual("text/html; charset=utf-8", response["Content-Type"])
        self.assertEqual(notebook_html, response.content.decode())
