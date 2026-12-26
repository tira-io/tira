import hashlib
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.test import TestCase

from tira_app import model as modeldb
from tira_app.data.s3 import S3Database, upload_as_mirrored_resource


@patch.object(S3Database, "upload_mirrored_resource")
class TestUploadAsMirroredResource(TestCase):
    def setUp(self):
        self.file = Path(self.enterContext(tempfile.TemporaryDirectory())) / "run.txt"
        self.file.write_text("x" * 5000)

    def test_uploads_the_file_and_keeps_a_copy_on_disk(self, upload):
        resource = upload_as_mirrored_resource(self.file)

        content = self.file.read_bytes()
        self.assertEqual(hashlib.md5(content).hexdigest(), resource.md5_sum)
        self.assertEqual(hashlib.md5(content[:1024]).hexdigest(), resource.md5_first_kilobyte)
        self.assertEqual(len(content), resource.size)
        self.assertEqual(content, resource.get_path_in_file_system().read_bytes())
        upload.assert_called_once_with(resource)

    def test_keeps_the_mirrors_of_a_known_file(self, upload):
        modeldb.MirroredResource.objects.create(
            md5_sum=hashlib.md5(self.file.read_bytes()).hexdigest(), size=1, mirrors='{"Zenodo": "https://z.example"}'
        )

        self.assertEqual('{"Zenodo": "https://z.example"}', upload_as_mirrored_resource(self.file).mirrors)
