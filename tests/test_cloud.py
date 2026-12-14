"""Offline checks for the S3 and SQS contracts. No SDK clients or credentials are created."""
import io
import json
import os
import unittest
from unittest.mock import Mock, patch

from botocore.exceptions import ClientError

from app.storage import Cloud, make_store


def client_error(code, operation="GetObject"):
    return ClientError({"Error": {"Code": code, "Message": "fixture"}}, operation)


class CloudStorageTest(unittest.TestCase):
    bucket = "oto-test"
    queue = "https://queue.invalid/demo"
    rid = "a" * 32

    def setUp(self):
        self.s3 = Mock(spec=["get_object", "list_objects_v2", "get_paginator",
                            "put_object", "delete_object", "generate_presigned_url"])
        self.sqs = Mock(spec=["send_message", "receive_message", "delete_message",
                             "change_message_visibility"])
        env = patch.dict(os.environ, {
            "OTO_BUCKET": self.bucket, "OTO_QUEUE_URL": self.queue,
            "OTO_PREFIX": "/scope/", "AWS_REGION": "ap-northeast-2",
            "AWS_EC2_METADATA_DISABLED": "true",
        })
        env.start()
        self.addCleanup(env.stop)
        # Patch the factory before constructing Cloud, including through make_store().
        factory = patch("boto3.client", side_effect=lambda name, **kw:
                        {"s3": self.s3, "sqs": self.sqs}[name])
        self.factory = factory.start()
        self.addCleanup(factory.stop)
        self.store = make_store()

    def test_region_prefix_and_clients(self):
        self.assertIsInstance(self.store, Cloud)
        self.assertTrue(self.store.remote)
        self.assertEqual(self.store.prefix, "scope/")
        made = {c.args[0]: c.kwargs for c in self.factory.call_args_list}
        self.assertEqual(set(made), {"s3", "sqs"})
        for kwargs in made.values():
            self.assertEqual(kwargs["region_name"], "ap-northeast-2")
        self.assertEqual(made["s3"]["config"].signature_version, "s3v4")
        self.assertGreater(made["sqs"]["config"].read_timeout, 15)

    def test_missing_half_of_cloud_config_is_not_local_mode(self):
        for key in ("OTO_QUEUE_URL", "OTO_BUCKET"):
            with self.subTest(key=key), patch.dict(os.environ, {key: ""}):
                with self.assertRaises(RuntimeError):
                    make_store()
        self.assertEqual(self.factory.call_count, 2)

    def test_scoped_object_io(self):
        self.store.put("audio/a.wav", b"wav", "audio/wav")
        self.s3.put_object.assert_called_once_with(
            Bucket=self.bucket, Key="scope/audio/a.wav", Body=b"wav", ContentType="audio/wav",
            ServerSideEncryption="AES256", CacheControl="no-store")
        self.s3.get_object.return_value = {"Body": io.BytesIO(b"wav")}
        self.assertEqual(self.store.get("audio/a.wav"), b"wav")
        self.s3.get_object.assert_called_once_with(Bucket=self.bucket, Key="scope/audio/a.wav")
        self.store.remove("audio/a.wav")
        self.s3.delete_object.assert_called_once_with(Bucket=self.bucket, Key="scope/audio/a.wav")

    def test_403_distinguishes_missing_exact_key_from_a_longer_key(self):
        self.s3.get_object.side_effect = client_error("403")
        self.s3.list_objects_v2.return_value = {"Contents": [{"Key": "scope/jobs/a.json.backup"}]}
        self.assertIsNone(self.store.get("jobs/a.json"))
        self.s3.list_objects_v2.assert_called_once_with(
            Bucket=self.bucket, Prefix="scope/jobs/a.json", MaxKeys=1)

    def test_403_on_existing_key_propagates(self):
        denied = client_error("AccessDenied")
        self.s3.get_object.side_effect = denied
        self.s3.list_objects_v2.return_value = {"Contents": [{"Key": "scope/jobs/a.json"}]}
        with self.assertRaises(ClientError) as ex:
            self.store.get("jobs/a.json")
        self.assertIs(ex.exception, denied)

    def test_403_when_listing_also_denied_does_not_hide_failed_lookup(self):
        self.s3.get_object.side_effect = client_error("403")
        self.s3.list_objects_v2.side_effect = client_error("AccessDenied", "ListObjectsV2")
        with self.assertRaises(ClientError) as ex:
            self.store.get("jobs/a.json")
        self.assertEqual(ex.exception.operation_name, "ListObjectsV2")

    def test_404_does_not_list_and_unrelated_errors_propagate(self):
        for code in ("404", "NoSuchKey"):
            with self.subTest(code=code):
                self.s3.get_object.side_effect = client_error(code)
                self.assertIsNone(self.store.get("jobs/missing.json"))
        self.s3.get_object.side_effect = client_error("SlowDown")
        with self.assertRaises(ClientError):
            self.store.get("jobs/other.json")
        self.s3.list_objects_v2.assert_not_called()

    def test_all_pages_including_empty_page(self):
        pages = self.s3.get_paginator.return_value
        pages.paginate.return_value = [
            {"Contents": [{"Key": "scope/jobs/a.json"}, {"Key": "scope/jobs/skip.tmp"}]},
            {},
            {"Contents": [{"Key": "scope/jobs/b.json"}]},
        ]
        self.s3.get_object.side_effect = [
            {"Body": io.BytesIO(b'{"id":"a"}')}, {"Body": io.BytesIO(b'{"id":"b"}')}]
        self.assertEqual(list(self.store.all_jobs()), [{"id": "a"}, {"id": "b"}])
        self.s3.get_paginator.assert_called_once_with("list_objects_v2")
        pages.paginate.assert_called_once_with(Bucket=self.bucket, Prefix="scope/jobs/")
        self.assertEqual([c.kwargs["Key"] for c in self.s3.get_object.call_args_list],
                         ["scope/jobs/a.json", "scope/jobs/b.json"])

    def test_default_prefix_and_five_minute_get_link(self):
        with patch.dict(os.environ, {"OTO_PREFIX": ""}):
            store = make_store()
        self.s3.generate_presigned_url.return_value = "fixture"
        self.assertEqual(store.url("audio/a.mp3", self.rid), "fixture")
        self.s3.generate_presigned_url.assert_called_once_with(
            "get_object", Params={"Bucket": self.bucket, "Key": "audio/a.mp3"},
            ExpiresIn=300, HttpMethod="GET")

    def test_dispatch_receive_heartbeat_and_explicit_ack(self):
        self.store.send(self.rid)
        self.sqs.send_message.assert_called_once()
        sent = self.sqs.send_message.call_args.kwargs
        self.assertEqual(sent["QueueUrl"], self.queue)
        self.assertEqual(json.loads(sent["MessageBody"]), {"recording_id": self.rid})
        self.sqs.receive_message.return_value = {
            "Messages": [{"Body": sent["MessageBody"], "ReceiptHandle": "receipt"}]}
        self.assertEqual(self.store.receive(), (self.rid, "receipt"))
        self.sqs.receive_message.assert_called_once_with(
            QueueUrl=self.queue, MaxNumberOfMessages=1, WaitTimeSeconds=15, VisibilityTimeout=120)
        self.store.extend("receipt")
        self.sqs.change_message_visibility.assert_called_once_with(
            QueueUrl=self.queue, ReceiptHandle="receipt", VisibilityTimeout=120)
        self.sqs.delete_message.assert_not_called()
        self.store.ack("receipt")
        self.sqs.delete_message.assert_called_once_with(QueueUrl=self.queue, ReceiptHandle="receipt")

    def test_empty_and_invalid_messages(self):
        self.sqs.receive_message.return_value = {}
        self.assertIsNone(self.store.receive())
        for body in ("broken", "{}", "null"):
            with self.subTest(body=body):
                self.sqs.receive_message.return_value = {
                    "Messages": [{"Body": body, "ReceiptHandle": "invalid"}]}
                self.assertEqual(self.store.receive(), ("", "invalid"))
        self.sqs.delete_message.assert_not_called()


if __name__ == "__main__":
    unittest.main()
