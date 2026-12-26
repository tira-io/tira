import hashlib
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import patch

from django.test import TestCase

from tira_app import model as modeldb
from tira_app.data.s3 import S3Database, upload_as_mirrored_resource, upload_run_as_mirrored_resource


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


@patch.object(S3Database, "upload_mirrored_resource")
class TestUploadRunAsMirroredResource(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(self.settings(TIRA_ROOT=self.root))
        self.dataset = modeldb.Dataset.objects.create(dataset_id="my-dataset")
        upload = modeldb.Upload.objects.create(vm=modeldb.VirtualMachine.objects.create(vm_id="my-team"))
        self.submitted = modeldb.Run.objects.create(run_id="my-run", upload=upload, input_dataset=self.dataset)

    def write_file(self, run_id):
        file = self.root / "data" / "runs" / "my-dataset" / "my-team" / run_id / "output" / "result.txt"
        file.parent.mkdir(parents=True)
        file.write_text("content")

    def files_in(self, resource):
        with zipfile.ZipFile(resource.get_path_in_file_system()) as f:
            return [name for name in f.namelist() if not name.endswith("/")]

    def test_uploads_the_folder_of_the_run(self, _):
        self.write_file("my-run")

        resource = upload_run_as_mirrored_resource(self.submitted)

        self.assertEqual(["my-run/output/result.txt"], self.files_in(resource))
        self.submitted.refresh_from_db()
        self.assertEqual(resource, self.submitted.mirrored_resource)

    def test_finds_an_evaluation_below_the_team_of_the_evaluated_run(self, _):
        self.write_file("my-evaluation")
        evaluation = modeldb.Run.objects.create(
            run_id="my-evaluation", input_run=self.submitted, input_dataset=self.dataset
        )

        self.assertEqual(
            ["my-evaluation/output/result.txt"], self.files_in(upload_run_as_mirrored_resource(evaluation))
        )

    def test_does_not_upload_an_empty_zip_if_the_files_are_missing(self, upload):
        with self.assertRaises(FileNotFoundError):
            upload_run_as_mirrored_resource(self.submitted)

        upload.assert_not_called()
