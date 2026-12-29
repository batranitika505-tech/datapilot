from cryptography.fernet import Fernet, InvalidToken

from app.config import settings


class CryptoError(Exception):
    """Base exception for credential encryption/decryption errors."""


class CryptoConfigurationError(CryptoError):
    """Raised when the encryption key is missing or malformed."""


class CredentialDecryptionError(CryptoError):
    """Raised when stored credentials cannot be decrypted."""


def _get_fernet(key: str | None = None) -> Fernet:
    """Construct a Fernet instance from an explicit key or settings.DATAPILOT_ENCRYPTION_KEY."""
    raw_key = key if key is not None else settings.DATAPILOT_ENCRYPTION_KEY
    if not raw_key or not raw_key.strip():
        raise CryptoConfigurationError(
            "Credential encryption key is not configured (DATAPILOT_ENCRYPTION_KEY)."
        )

    try:
        return Fernet(raw_key.strip().encode("utf-8"))
    except (ValueError, TypeError) as exc:
        raise CryptoConfigurationError(
            "Credential encryption key is invalid."
        ) from exc


def encrypt_secret(plaintext: str, key: str | None = None) -> str:
    """Encrypt a plaintext secret using Fernet authenticated encryption."""
    if not isinstance(plaintext, str) or not plaintext:
        raise ValueError("Secret to encrypt must be a non-empty string.")
    fernet = _get_fernet(key)
    token = fernet.encrypt(plaintext.encode("utf-8"))
    return token.decode("utf-8")


def decrypt_secret(token: str, key: str | None = None) -> str:
    """Decrypt a Fernet-encrypted secret token back to plaintext."""
    if not isinstance(token, str) or not token:
        raise CredentialDecryptionError("Stored credential is missing or invalid.")
    fernet = _get_fernet(key)
    try:
        plaintext_bytes = fernet.decrypt(token.encode("utf-8"))
    except InvalidToken as exc:
        raise CredentialDecryptionError(
            "Failed to decrypt stored database credentials."
        ) from exc
    return plaintext_bytes.decode("utf-8")
