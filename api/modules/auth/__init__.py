"""Open-source phone OTP authentication for Measulor shops."""

from .otp import OtpService
from .routes import bp

__all__ = ["OtpService", "bp"]
