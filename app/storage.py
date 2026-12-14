"""Durable files + in-process signalling OR S3 + SQS. No cloud calls in local mode."""
import os
import json
from pathlib import Path
from queue import Empty, Queue
import uuid


class Store:
    def read(self, key):
        data = self.get(key)
        return json.loads(data) if data is not None else None

    def write(self, key, item):
        self.put(key, json.dumps(item, ensure_ascii=False, separators=(",", ":"),
                                allow_nan=False).encode(), "application/json")

    def all_jobs(self):
        for key in self.keys("jobs/"):
            if key.endswith(".json"):
                item = self.read(key)
                if item:
                    yield item


class Local(Store):
    remote = False

    def __init__(self, path):
        self.root = Path(path)
        self.pending = Queue()
        for d in ("jobs", "results", "audio"):
            (self.root / d).mkdir(parents=True, exist_ok=True)

    def get(self, key):
        try:
            return (self.root / key).read_bytes()
        except FileNotFoundError:
            return None

    def put(self, key, data, content_type):
        path = self.root / key
        tmp = path.with_suffix("." + uuid.uuid4().hex + ".tmp")
        try:
            with tmp.open("xb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)

    def keys(self, prefix):
        return [prefix + p.name for p in (self.root / prefix).iterdir() if p.is_file()]

    def remove(self, key):
        (self.root / key).unlink(missing_ok=True)

    def url(self, key, rid):
        return "/recordings/" + rid + "/audio"

    def send(self, rid):
        self.pending.put(rid)

    def receive(self):
        try:
            return self.pending.get(timeout=.75), None
        except Empty:
            return None

    def ack(self, handle):
        self.pending.task_done()


class Cloud(Store):
    remote = True

    def __init__(self, bucket, queue):
        import boto3
        from botocore.config import Config
        region = os.getenv("AWS_REGION", "ap-northeast-2")
        self.bucket = bucket
        self.queue = queue
        prefix = os.getenv("OTO_PREFIX", "").strip("/")
        self.prefix = prefix + "/" if prefix else ""
        self.s3 = boto3.client("s3", region_name=region,
                               config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"},
                                             connect_timeout=4, read_timeout=20, retries={"max_attempts": 2}))
        self.sqs = boto3.client("sqs", region_name=region,
                                config=Config(connect_timeout=4, read_timeout=25, retries={"max_attempts": 2}))

    def get(self, key):
        from botocore.exceptions import ClientError
        try:
            return self.s3.get_object(Bucket=self.bucket, Key=self.prefix + key)["Body"].read()
        except ClientError as e:
            code = e.response["Error"]["Code"]
            if code in ("NoSuchKey", "404"):
                return None
            # A prefix-scoped ListBucket permission can turn a missing key into 403.
            if code in ("AccessDenied", "403"):
                items = self.s3.list_objects_v2(Bucket=self.bucket, Prefix=self.prefix + key, MaxKeys=1)
                if not any(x["Key"] == self.prefix + key for x in items.get("Contents", [])):
                    return None
            raise

    def put(self, key, data, content_type):
        self.s3.put_object(Bucket=self.bucket, Key=self.prefix + key, Body=data,
                           ContentType=content_type, ServerSideEncryption="AES256", CacheControl="no-store")

    def keys(self, prefix):
        paginator = self.s3.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket, Prefix=self.prefix + prefix):
            for item in page.get("Contents", []):
                yield item["Key"][len(self.prefix):]

    def remove(self, key):
        self.s3.delete_object(Bucket=self.bucket, Key=self.prefix + key)

    def url(self, key, rid):
        return self.s3.generate_presigned_url("get_object", Params={"Bucket": self.bucket, "Key": self.prefix + key},
                                              ExpiresIn=300, HttpMethod="GET")

    def send(self, rid):
        self.sqs.send_message(QueueUrl=self.queue, MessageBody=json.dumps({"recording_id": rid}))

    def receive(self):
        data = self.sqs.receive_message(QueueUrl=self.queue, MaxNumberOfMessages=1,
                                        WaitTimeSeconds=15, VisibilityTimeout=120)
        for item in data.get("Messages", []):
            try:
                rid = json.loads(item["Body"])["recording_id"]
            except (TypeError, ValueError, KeyError):
                rid = ""
            return rid, item["ReceiptHandle"]
        return None

    def extend(self, handle):
        self.sqs.change_message_visibility(QueueUrl=self.queue, ReceiptHandle=handle, VisibilityTimeout=120)

    def ack(self, handle):
        self.sqs.delete_message(QueueUrl=self.queue, ReceiptHandle=handle)


def make_store():
    bucket, queue = os.getenv("OTO_BUCKET"), os.getenv("OTO_QUEUE_URL")
    if bool(bucket) != bool(queue):
        raise RuntimeError("Provide both OTO_BUCKET and OTO_QUEUE_URL")
    if bucket:
        return Cloud(bucket, queue)
    return Local(os.getenv("OTO_DATA", "var"))
