"""The ONLY module that calls boto3 cognito-idp.

Every function maps boto3 errors to the small domain exceptions below, so no Lambda ever sees a
botocore exception from Cognito. The pool id and the app client id come from the environment
(COGNITO_USER_POOL_ID, COGNITO_CLIENT_ID); the boto3 client is created on first use.

Tests replace the whole backend with a fake that has the same methods as `CognitoAdapter`:

    cognito.use_backend(fake)      # returns the previous backend
    cognito.use_backend(None)      # back to the real adapter
"""
import os

from botocore.exceptions import BotoCoreError, ClientError

from .log import get_logger

_log = get_logger("cognito")


# ------------------------------------------------------------------ domain exceptions
class CognitoError(Exception):
    """Base class: any Cognito failure that has no more specific meaning."""


class UserExists(CognitoError):
    pass


class UserNotFound(CognitoError):
    pass


class UserNotConfirmed(CognitoError):
    pass


class AlreadyConfirmed(CognitoError):
    """ConfirmSignUp on a user that is already CONFIRMED."""


class BadCredentials(CognitoError):
    """Wrong password, disabled user, or a challenge we do not handle (NEW_PASSWORD_REQUIRED...)."""


class InvalidPassword(CognitoError):
    pass


class CodeMismatch(CognitoError):
    pass


class CodeExpired(CognitoError):
    pass


class TooManyRequests(CognitoError):
    """Throttling, e-mail quota, too many failed code attempts."""


class AttemptsExceeded(TooManyRequests):
    """The account is temporarily locked after repeated wrong passwords."""


class Upstream(CognitoError):
    """Network failure, missing configuration or any error without a mapping."""


_THROTTLING = {"TooManyRequestsException", "LimitExceededException", "TooManyFailedAttemptsException"}


def _code(err):
    return err.response.get("Error", {}).get("Code", "")


def _message(err):
    return err.response.get("Error", {}).get("Message", "") or ""


def _attributes(items):
    return {a["Name"]: a["Value"] for a in items or []}


def mask_email(email):
    """j***@gmail.com, the same shape Cognito returns, for fakes and fallbacks."""
    local, _, domain = email.partition("@")
    return f"{local[:1]}***@{domain}"


class CognitoAdapter:
    def __init__(self, client=None):
        self._client = client

    # -------------------------------------------------------------- configuration
    def _cognito(self):
        if self._client is None:
            import boto3
            self._client = boto3.client("cognito-idp")
        return self._client

    @staticmethod
    def _env(name):
        value = os.environ.get(name)
        if not value:
            raise Upstream(f"Missing env var {name}")
        return value

    def _pool(self):
        return self._env("COGNITO_USER_POOL_ID")

    def _app(self):
        return self._env("COGNITO_CLIENT_ID")

    # ------------------------------------------------------------------- public API
    def sign_up(self, email, password):
        """Starts the signup, Cognito e-mails the code. Returns {"destination", "medium"}."""
        try:
            res = self._cognito().sign_up(
                ClientId=self._app(), Username=email, Password=password,
                UserAttributes=[{"Name": "email", "Value": email}])
        except ClientError as err:
            code = _code(err)
            if code == "UsernameExistsException":
                raise UserExists(email) from None
            if code == "InvalidPasswordException":
                raise InvalidPassword(_message(err)) from None
            if code in _THROTTLING:
                raise TooManyRequests(code) from None
            raise self._upstream("sign_up", err)
        except BotoCoreError as err:
            raise self._upstream("sign_up", err)
        details = res.get("CodeDeliveryDetails") or {}
        return {"destination": details.get("Destination") or mask_email(email),
                "medium": details.get("DeliveryMedium") or "EMAIL"}

    def confirm_sign_up(self, email, code):
        try:
            self._cognito().confirm_sign_up(
                ClientId=self._app(), Username=email, ConfirmationCode=code)
        except ClientError as err:
            name = _code(err)
            if name == "CodeMismatchException":
                raise CodeMismatch() from None
            if name == "ExpiredCodeException":
                raise CodeExpired() from None
            if name == "UserNotFoundException":
                raise UserNotFound(email) from None
            if name == "NotAuthorizedException" and "CONFIRMED" in _message(err).upper():
                raise AlreadyConfirmed(email) from None
            if name in _THROTTLING:
                raise TooManyRequests(name) from None
            raise self._upstream("confirm_sign_up", err)
        except BotoCoreError as err:
            raise self._upstream("confirm_sign_up", err)

    def resend_code(self, email):
        try:
            self._cognito().resend_confirmation_code(ClientId=self._app(), Username=email)
        except ClientError as err:
            name = _code(err)
            if name == "UserNotFoundException":
                raise UserNotFound(email) from None
            if name in _THROTTLING:
                raise TooManyRequests(name) from None
            raise self._upstream("resend_code", err)
        except BotoCoreError as err:
            raise self._upstream("resend_code", err)

    def initiate_password_auth(self, email, password):
        """USER_PASSWORD_AUTH. Returns {"id_token", "expires_in"}.

        A challenge (NEW_PASSWORD_REQUIRED, ...) is not a session: it is logged and treated as bad
        credentials.
        """
        try:
            res = self._cognito().initiate_auth(
                ClientId=self._app(), AuthFlow="USER_PASSWORD_AUTH",
                AuthParameters={"USERNAME": email, "PASSWORD": password})
        except ClientError as err:
            name = _code(err)
            if name == "NotAuthorizedException":
                if "attempts exceeded" in _message(err).lower():
                    raise AttemptsExceeded() from None
                raise BadCredentials() from None
            if name == "UserNotFoundException":
                raise UserNotFound(email) from None
            if name == "UserNotConfirmedException":
                raise UserNotConfirmed(email) from None
            if name == "PasswordResetRequiredException":
                raise BadCredentials() from None
            if name in _THROTTLING:
                raise TooManyRequests(name) from None
            raise self._upstream("initiate_auth", err)
        except BotoCoreError as err:
            raise self._upstream("initiate_auth", err)
        result = res.get("AuthenticationResult") or {}
        if not result.get("IdToken"):
            _log.warn("cognito_challenge_refused", challenge=res.get("ChallengeName"))
            raise BadCredentials()
        return {"id_token": result["IdToken"], "expires_in": int(result.get("ExpiresIn") or 3600)}

    def admin_get_user(self, email):
        """{"sub", "status", "email", "email_verified"} or None when the user does not exist."""
        try:
            res = self._cognito().admin_get_user(UserPoolId=self._pool(), Username=email)
        except ClientError as err:
            name = _code(err)
            if name == "UserNotFoundException":
                return None
            if name in _THROTTLING:
                raise TooManyRequests(name) from None
            raise self._upstream("admin_get_user", err)
        except BotoCoreError as err:
            raise self._upstream("admin_get_user", err)
        attrs = _attributes(res.get("UserAttributes"))
        return {"sub": attrs.get("sub"), "status": res.get("UserStatus"),
                "email": attrs.get("email"),
                "email_verified": attrs.get("email_verified") == "true"}

    def admin_delete_user(self, email):
        """Idempotent: a user that is already gone is not an error."""
        try:
            self._cognito().admin_delete_user(UserPoolId=self._pool(), Username=email)
        except ClientError as err:
            name = _code(err)
            if name == "UserNotFoundException":
                return
            if name in _THROTTLING:
                raise TooManyRequests(name) from None
            raise self._upstream("admin_delete_user", err)
        except BotoCoreError as err:
            raise self._upstream("admin_delete_user", err)

    def admin_create_confirmed_user(self, email, password):
        """Confirmed user with a verified e-mail and a permanent password, no e-mail sent.
        Returns the sub. A failure after the user was created deletes it again."""
        client, pool = self._cognito(), self._pool()
        try:
            res = client.admin_create_user(
                UserPoolId=pool, Username=email, MessageAction="SUPPRESS",
                UserAttributes=[{"Name": "email", "Value": email},
                                {"Name": "email_verified", "Value": "true"}])
        except ClientError as err:
            name = _code(err)
            if name == "UsernameExistsException":
                raise UserExists(email) from None
            if name == "InvalidPasswordException":
                raise InvalidPassword(_message(err)) from None
            if name in _THROTTLING:
                raise TooManyRequests(name) from None
            raise self._upstream("admin_create_user", err)
        except BotoCoreError as err:
            raise self._upstream("admin_create_user", err)
        sub = _attributes((res.get("User") or {}).get("Attributes")).get("sub")
        try:
            client.admin_set_user_password(
                UserPoolId=pool, Username=email, Password=password, Permanent=True)
        except (ClientError, BotoCoreError) as err:
            self._best_effort_delete(email)
            if isinstance(err, ClientError):
                if _code(err) == "InvalidPasswordException":
                    raise InvalidPassword(_message(err)) from None
                if _code(err) in _THROTTLING:
                    raise TooManyRequests(_code(err)) from None
            raise self._upstream("admin_set_user_password", err)
        if not sub:
            self._best_effort_delete(email)
            raise Upstream("Cognito returned no sub")
        return sub

    # ---------------------------------------------------------------------- helpers
    def _best_effort_delete(self, email):
        try:
            self.admin_delete_user(email)
        except CognitoError as exc:
            _log.error("cognito_cleanup_failed", error=str(exc))

    @staticmethod
    def _upstream(operation, err):
        detail = _code(err) if isinstance(err, ClientError) else type(err).__name__
        _log.error("cognito_error", operation=operation, error=detail)
        return Upstream(f"{operation}: {detail}")


# ------------------------------------------------------------ module-level backend
_backend = None


def use_backend(backend):
    """Install a fake (same methods as CognitoAdapter) or None for the real adapter.
    Returns the previous backend."""
    global _backend
    previous, _backend = _backend, backend
    return previous


def _current():
    global _backend
    if _backend is None:
        _backend = CognitoAdapter()
    return _backend


def sign_up(email, password):
    return _current().sign_up(email, password)


def confirm_sign_up(email, code):
    return _current().confirm_sign_up(email, code)


def resend_code(email):
    return _current().resend_code(email)


def initiate_password_auth(email, password):
    return _current().initiate_password_auth(email, password)


def admin_get_user(email):
    return _current().admin_get_user(email)


def admin_delete_user(email):
    return _current().admin_delete_user(email)


def admin_create_confirmed_user(email, password):
    return _current().admin_create_confirmed_user(email, password)
