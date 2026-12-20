"""Student CV storage conventions (docs/schema.md 12.1), shared by auth and applications.

One fixed object per student in the documents bucket: cvs/{userId}/cv.pdf. The key is always built
from an id taken from the JWT or from an already authorized path, never from a request body.
"""
import os

CV_MAX_BYTES = 5 * 1024 * 1024
CV_EXPIRES_IN = 300
CV_CONTENT_TYPE = "application/pdf"


def cv_key(user_id):
    return f"cvs/{user_id}/cv.pdf"


def cv_bucket():
    """The existing documents bucket (BUCKET_CONVENTIONS, set by deploy.py). CV_BUCKET overrides."""
    bucket = os.environ.get("CV_BUCKET") or os.environ.get("BUCKET_CONVENTIONS")
    if not bucket:
        raise RuntimeError("Missing env var BUCKET_CONVENTIONS (or CV_BUCKET)")
    return bucket


def s3_client():
    import boto3
    from botocore.config import Config
    return boto3.client("s3", config=Config(signature_version="s3v4"))


def presigned_cv_url(user_id):
    """Presigned GET (300 s) of the student's current CV, displayed inline."""
    return s3_client().generate_presigned_url(
        "get_object",
        Params={"Bucket": cv_bucket(), "Key": cv_key(user_id),
                "ResponseContentType": CV_CONTENT_TYPE,
                "ResponseContentDisposition": "inline"},
        ExpiresIn=CV_EXPIRES_IN)
