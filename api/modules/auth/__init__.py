"""Phone authentication for Measulor (Firebase or legacy OTP)."""

from .firebase_auth import FirebaseAuthService, firebase_enabled, public_config
from .otp import OtpService
from .routes import bp

__all__ = [
    "OtpService",
    "FirebaseAuthService",
    "firebase_enabled",
    "public_config",
    "bp",
]
